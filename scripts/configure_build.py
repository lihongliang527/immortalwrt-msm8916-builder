#!/usr/bin/env python3
"""Prepare openwrt/.config (target + packages) and verify it after `make defconfig`.

prepare:
  - 7.x: expand config/seed-7x.conf with the selected device.
  - 6.x: start from config/baseline-6x.config and switch device/firmware blocks.
  - merge config/packages.base, packages.<series>, packages.add, packages.remove and
    the one-off workflow inputs extra_packages / remove_packages.

verify:
  - fail if any requested added package is missing after defconfig;
  - fail if any requested removed package is still selected;
  - fail if the target profile is wrong.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

BASE_DEVICE = "jz02v10"
PKG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+_-]*$")
FIRMWARE_SUFFIXES = (
    "modem-openstick-{d}-firmware",
    "openstick-{d}-wcnss-firmware",
    "wcnss-openstick-{d}-nv",
)


class ConfigError(ValueError):
    pass


def parse_package_tokens(text: str, origin: str) -> list[str]:
    packages: list[str] = []
    for token in re.split(r"[\s,]+", text):
        token = token.strip()
        if not token or token.startswith("#"):
            continue
        if token.startswith("CONFIG_PACKAGE_"):
            token = token[len("CONFIG_PACKAGE_"):]
        if not PKG_RE.fullmatch(token):
            raise ConfigError(f"{origin}: 非法软件包名 {token!r}")
        packages.append(token)
    return packages


def read_package_file(path: Path) -> list[str]:
    if not path.is_file():
        return []
    result: list[str] = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        result.extend(parse_package_tokens(line, f"{path}:{lineno}"))
    return result


def dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def replace_or_append(lines: list[str], exact: str, replacement: str) -> list[str]:
    """Replace an existing exact line, else append replacement."""
    for idx, line in enumerate(lines):
        if line == exact:
            lines[idx] = replacement
            return lines
    lines.append(replacement)
    return lines


def set_symbol(lines: list[str], symbol: str, value: str | None) -> list[str]:
    """Set CONFIG_<symbol>=value, or '# CONFIG_<symbol> is not set' when value is None."""
    pattern = re.compile(rf"^(?:# )?CONFIG_{re.escape(symbol)}(?:=.*| is not set)$")
    target = f"# CONFIG_{symbol} is not set" if value is None else f"CONFIG_{symbol}={value}"
    replaced = False
    out: list[str] = []
    for line in lines:
        if pattern.match(line):
            if not replaced:
                out.append(target)
                replaced = True
            # drop duplicate definitions if any
        else:
            out.append(line)
    if not replaced:
        out.append(target)
    return out


def get_symbol(lines: list[str], symbol: str) -> str | None:
    prefix = f"CONFIG_{symbol}="
    for line in lines:
        if line.startswith(prefix):
            return line[len(prefix):]
    return None


def switch_device_baseline(lines: list[str], device: str) -> list[str]:
    """Switch a reference full config from BASE_DEVICE to the requested device."""
    if device == BASE_DEVICE:
        return lines
    base = BASE_DEVICE
    out: list[str] = []
    found_device = False
    for line in lines:
        if line == f"CONFIG_TARGET_msm89xx_msm8916_DEVICE_openstick-{base}=y":
            out.append(f"# CONFIG_TARGET_msm89xx_msm8916_DEVICE_openstick-{base} is not set")
            continue
        if line == f"# CONFIG_TARGET_msm89xx_msm8916_DEVICE_openstick-{device} is not set":
            out.append(f"CONFIG_TARGET_msm89xx_msm8916_DEVICE_openstick-{device}=y")
            found_device = True
            continue
        if line == f'CONFIG_TARGET_PROFILE="DEVICE_openstick-{base}"':
            out.append(f'CONFIG_TARGET_PROFILE="DEVICE_openstick-{device}"')
            continue
        out.append(line)
    if not found_device:
        # Device was not listed in the baseline: insert before the generated summary block.
        insert_at = next((i for i, l in enumerate(out) if l.startswith("CONFIG_HAS_SUBTARGETS=")), len(out))
        out.insert(insert_at, f"CONFIG_TARGET_msm89xx_msm8916_DEVICE_openstick-{device}=y")

    for suffix in FIRMWARE_SUFFIXES:
        for prefix in ("DEFAULT", "PACKAGE"):
            base_pkg = f"qcom-msm8916-{suffix.format(d=base)}"
            target_pkg = f"qcom-msm8916-{suffix.format(d=device)}"
            out = replace_or_append(out, f"CONFIG_{prefix}_{base_pkg}=y", f"# CONFIG_{prefix}_{base_pkg} is not set")
            # Ensure target package is enabled (replace existing not-set/disabled line, else append).
            out = set_symbol(out, f"{prefix}_{target_pkg}", "y")
    return out


def prepare(args: argparse.Namespace) -> int:
    ws = Path(args.workspace).resolve()
    device = args.device
    source = args.source
    series = args.series
    if not PKG_RE.fullmatch(device):
        raise ConfigError(f"非法机型名 {device!r}")

    if source == "official":
        seed_path = ws / "config/seed-7x.conf"
        text = seed_path.read_text(encoding="utf-8")
        if "@DEVICE@" not in text:
            raise ConfigError(f"{seed_path} 缺少 @DEVICE@ 占位符")
        text = text.replace("@DEVICE@", device)
        lines = text.splitlines()
    elif source == "lkiuyu":
        baseline_path = ws / "config/baseline-6x.config"
        lines = baseline_path.read_text(encoding="utf-8").splitlines()
        lines = switch_device_baseline(lines, device)
        # Replace all kernel-version bool symbols with the selected series.
        kernel_symbol = "LINUX_" + series.replace(".", "_")
        lines = [l for l in lines if not re.match(r"^(?:# )?CONFIG_LINUX_[0-9_]+(?:=y| is not set)$", l)]
        lines.append(f"CONFIG_{kernel_symbol}=y")
    else:
        raise ConfigError(f"未知 source={source}")

    pkg_dir = ws / "config"
    # Built-in/recommended packages may be removed by the user; only an explicit
    # packages.add / extra_packages entry that is also removed is a conflict.
    base_add_list: list[str] = []
    base_add_list += read_package_file(pkg_dir / "packages.base")
    base_add_list += read_package_file(pkg_dir / ("packages.7x" if source == "official" else "packages.6x"))

    explicit_add_list: list[str] = []
    explicit_add_list += read_package_file(pkg_dir / "packages.add")
    extra_env = args.extra_packages if args.extra_packages is not None else os.environ.get("EXTRA_PACKAGES", "")
    explicit_add_list += parse_package_tokens(extra_env, "extra_packages")

    remove_list: list[str] = []
    remove_list += read_package_file(pkg_dir / "packages.remove")
    remove_env = args.remove_packages if args.remove_packages is not None else os.environ.get("REMOVE_PACKAGES", "")
    remove_list += parse_package_tokens(remove_env, "remove_packages")

    explicit_adds = dedupe(explicit_add_list)
    removes = dedupe(remove_list)
    conflicts = sorted(set(explicit_adds) & set(removes))
    if conflicts:
        raise ConfigError(f"同一软件包同时出现在新增与移除列表: {', '.join(conflicts)}")
    adds = [pkg for pkg in dedupe(base_add_list + explicit_adds) if pkg not in set(removes)]

    for pkg in adds:
        lines = set_symbol(lines, f"PACKAGE_{pkg}", "y")
    for pkg in removes:
        lines = set_symbol(lines, f"PACKAGE_{pkg}", None)
        lines = set_symbol(lines, f"DEFAULT_{pkg}", None)

    # Ensure target device symbol is present for 7.x seed (it already is via template).
    if source == "official":
        sym = f"TARGET_msm89xx_msm8916_DEVICE_openstick-{device}"
        if get_symbol(lines, sym) != "y":
            lines = set_symbol(lines, sym, "y")

    out_cfg = ws / "openwrt/.config"
    out_cfg.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    meta_dir = ws / "build/meta"
    meta_dir.mkdir(parents=True, exist_ok=True)
    (meta_dir / "requested-packages.json").write_text(
        json.dumps(
            {
                "device": device,
                "source": source,
                "series": series,
                "add": adds,
                "explicit_add": explicit_adds,
                "remove": removes,
            },
            ensure_ascii=False,
            indent=2,
        ) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"[config] 已生成 openwrt/.config: 机型 {device}，新增 {len(adds)} 个包，移除 {len(removes)} 个包")
    if adds:
        print("[config] 新增: " + ", ".join(adds))
    if removes:
        print("[config] 移除: " + ", ".join(removes))
    return 0


def verify(args: argparse.Namespace) -> int:
    ws = Path(args.workspace).resolve()
    meta = json.loads((ws / "build/meta/requested-packages.json").read_text(encoding="utf-8"))
    cfg_path = ws / "openwrt/.config"
    if not cfg_path.is_file():
        raise ConfigError("openwrt/.config 不存在，defconfig 是否成功？")
    lines = cfg_path.read_text(encoding="utf-8", errors="replace").splitlines()

    device = meta["device"]
    target_sym = f"TARGET_msm89xx_msm8916_DEVICE_openstick-{device}"
    if get_symbol(lines, target_sym) != "y":
        raise ConfigError(f"defconfig 后未选中目标机型 {device}（CONFIG_{target_sym} != y）")
    profile = get_symbol(lines, "TARGET_PROFILE")
    if profile != f'"DEVICE_openstick-{device}"':
        raise ConfigError(f"defconfig 后 TARGET_PROFILE 异常: {profile!r}")

    resolved_path = ws / "build/meta/resolved-packages.json"
    resolved = json.loads(resolved_path.read_text(encoding="utf-8")) if resolved_path.is_file() else {}
    builtin_satisfied = set(resolved.get("builtin_satisfied", []))
    roots = set(meta["add"])
    required_deps = [
        p for p in (resolved.get("dependencies", []) + resolved.get("required", []))
        if p not in roots and p not in builtin_satisfied and p not in set(meta["remove"])
    ]
    # keep order, dedupe
    required_deps = list(dict.fromkeys(required_deps))

    missing_adds: list[str] = []
    missing_deps: list[str] = []
    dropped_translations: list[tuple[str, str]] = []
    removed = set(meta["remove"])
    for pkg in meta["add"]:
        if pkg in builtin_satisfied or get_symbol(lines, f"PACKAGE_{pkg}") == "y":
            continue
        # Removing an app (e.g. luci-app-upnp) makes its i18n package unselectable;
        # that is an expected side effect rather than an unknown package.
        m = re.match(r"^luci-i18n-(.+?)-(zh-cn|zh-tw|zh-hans|zh-hant|pt-br|[a-z]{2})$", pkg)
        owner = next((c for c in (f"luci-app-{m.group(1)}", f"luci-{m.group(1)}") if c in removed), None) if m else None
        if owner:
            dropped_translations.append((pkg, owner))
        else:
            missing_adds.append(pkg)
    for pkg in required_deps:
        if get_symbol(lines, f"PACKAGE_{pkg}") != "y":
            missing_deps.append(pkg)
    still_removed: list[str] = []
    for pkg in meta["remove"]:
        if get_symbol(lines, f"PACKAGE_{pkg}") in ("y", "m") or get_symbol(lines, f"DEFAULT_{pkg}") == "y":
            still_removed.append(pkg)

    selected = sum(1 for l in lines if re.match(r"^CONFIG_PACKAGE_[A-Za-z0-9.+_-]+=y$", l))
    print(f"[config] defconfig 后已选软件包: {selected} 个；目标机型: {device}；"
          f"自动依赖 {len(required_deps)} 个")
    for pkg, owner in dropped_translations:
        print(f"::notice::{pkg} 随被移除的 {owner} 一起取消，已跳过")
    if missing_adds:
        print("::error::以下新增软件包未被 defconfig 选中（包名不存在、feed 未启用或依赖不满足）:", file=sys.stderr)
        for pkg in missing_adds:
            print(f"  - {pkg}", file=sys.stderr)
    if missing_deps:
        print("::error::以下自动解析的依赖包未被 defconfig 选中（可能不适用于当前 target 或缺少 feed）:", file=sys.stderr)
        for pkg in missing_deps:
            print(f"  - {pkg}", file=sys.stderr)
    if still_removed:
        print("::error::以下要求移除的软件包仍被选中（可能被其它包强依赖）:", file=sys.stderr)
        for pkg in still_removed:
            print(f"  - {pkg}", file=sys.stderr)
    return 1 if (missing_adds or missing_deps or still_removed) else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    for name in ("prepare", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--workspace", default=".")
        p.add_argument("--device", default="jz02v10")
        p.add_argument("--source", default="official")
        p.add_argument("--series", default="7.3")
        p.add_argument("--extra-packages", default=None)
        p.add_argument("--remove-packages", default=None)
    args = ap.parse_args()
    try:
        return prepare(args) if args.command == "prepare" else verify(args)
    except ConfigError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
