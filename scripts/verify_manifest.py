#!/usr/bin/env python3
"""Verify that every requested package and resolved dependency made it into the image.

Reads build/meta/resolved-packages.json and the firmware manifest produced by
OpenWrt (bin/targets/msm89xx/msm8916/*.manifest). Fails if any required package
(including auto-resolved kmods) is missing from the built firmware.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

KERNEL_BUILTIN_RE = re.compile(r"^(CONFIG_[A-Za-z0-9_]+)=y\s*$")


def abi_match(pkg: str, manifest_names: set[str]) -> str | None:
    """apk manifests use ABI-versioned names, e.g. libcurl -> libcurl4, libubus20261123."""
    pattern = re.compile(r"^" + re.escape(pkg) + r"-?[0-9][A-Za-z0-9._+-]*$")
    matches = sorted(n for n in manifest_names if pattern.match(n))
    return matches[0] if matches else None


def parse_manifest(path: Path) -> set[str]:
    names: set[str] = set()
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        # apk: "name - version"; opkg: "name - version" / "name version"
        name = line.split()[0]
        if name:
            names.add(name)
    return names


def find_kernel_config(openwrt: Path, kernel_version: str) -> set[str]:
    build_dir = openwrt / "build_dir"
    if not build_dir.is_dir():
        return set()
    candidates = sorted(build_dir.glob(f"target-*/linux-msm89xx_msm8916/linux-{kernel_version}/.config"))
    if not candidates:
        candidates = sorted(build_dir.glob("target-*/linux-msm89xx_msm8916/linux-*/.config"))
    if not candidates:
        return set()
    builtin: set[str] = set()
    for line in candidates[0].read_text(encoding="utf-8", errors="replace").splitlines():
        m = KERNEL_BUILTIN_RE.match(line)
        if m:
            builtin.add(m.group(1))
    return builtin


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workspace", default=".")
    ap.add_argument("--bin-dir", required=True)
    ap.add_argument("--kernel-version", required=True)
    ap.add_argument("--manifest", default="")
    ap.add_argument("--out", default="", help="校验结果 JSON，默认 build/meta/manifest-check.json")
    args = ap.parse_args()

    ws = Path(args.workspace).resolve()
    bin_dir = Path(args.bin_dir).resolve()
    openwrt = ws / "openwrt"

    manifest_path = Path(args.manifest).resolve() if args.manifest else None
    if manifest_path is None:
        candidates = sorted(bin_dir.glob("*.manifest"))
        if not candidates:
            print(f"::error::在 {bin_dir} 中找不到固件 manifest 文件", file=sys.stderr)
            return 1
        manifest_path = candidates[0]
        if len(candidates) > 1:
            print(f"::notice::发现多个 manifest，使用 {manifest_path.name}")

    resolved_path = ws / "build/meta/resolved-packages.json"
    requested_path = ws / "build/meta/requested-packages.json"
    resolved = json.loads(resolved_path.read_text(encoding="utf-8")) if resolved_path.is_file() else {}
    requested = json.loads(requested_path.read_text(encoding="utf-8")) if requested_path.is_file() else {}

    removes = set(resolved.get("remove", requested.get("remove", [])))
    builtin_satisfied = set(resolved.get("builtin_satisfied", []))
    required: list[str] = []
    for pkg in resolved.get("required") or resolved.get("roots") or requested.get("add", []):
        if pkg not in removes and pkg not in builtin_satisfied and pkg not in required:
            required.append(pkg)
    if not required:
        print("::notice::没有需要校验的软件包")
        return 0

    manifest_names = parse_manifest(manifest_path)
    kmod_kconfig: dict[str, list[str]] = resolved.get("kmod_kconfig", {})
    kernel_builtin: set[str] | None = None
    missing: list[str] = []
    builtin_in_kernel: list[str] = []
    abi_matched: dict[str, str] = {}

    for pkg in required:
        if pkg in manifest_names:
            continue
        hit = abi_match(pkg, manifest_names)
        if hit:
            abi_matched[pkg] = hit
            continue
        if pkg.startswith("kmod-"):
            symbols = kmod_kconfig.get(pkg, [])
            if symbols:
                if kernel_builtin is None:
                    kernel_builtin = find_kernel_config(openwrt, args.kernel_version)
                if kernel_builtin and all(sym in kernel_builtin for sym in symbols):
                    builtin_in_kernel.append(pkg)
                    continue
        missing.append(pkg)

    kmods = [p for p in required if p.startswith("kmod-")]
    result = {
        "manifest": manifest_path.name,
        "required": len(required),
        "kmods": len(kmods),
        "manifest_packages": len(manifest_names),
        "abi_matched": abi_matched,
        "builtin_in_kernel": builtin_in_kernel,
        "missing": missing,
    }
    out_path = Path(args.out).resolve() if args.out else ws / "build/meta/manifest-check.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    if missing:
        print("::error::以下已选软件包/依赖未包含在编译出的固件中:", file=sys.stderr)
        for pkg in missing:
            print(f"  - {pkg}", file=sys.stderr)
        print(f"manifest: {manifest_path}", file=sys.stderr)
        return 1

    print(
        f"[manifest] 校验通过：{len(required)} 个必需软件包（其中 kmod {len(kmods)} 个）"
        f"均已在 {manifest_path.name} 中"
        + (f"；{len(abi_matched)} 个按 ABI 版本名匹配" if abi_matched else "")
        + (f"；{len(builtin_in_kernel)} 个 kmod 由内建内核满足" if builtin_in_kernel else "")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
