#!/usr/bin/env python3
"""Resolve transitive dependencies (including kmods) for selected packages.

Runs after `make defconfig` (which generates openwrt/tmp/.packageinfo). For every
root package configured in config/packages.* / packages.add / extra_packages, it
walks the package metadata, collects all required dependencies (including kmods,
virtual package providers and conditional dependencies), writes missing ones
into openwrt/.config and re-runs `make defconfig` until the closure is stable.

Output: build/meta/resolved-packages.json, consumed by configure_build.py verify,
package_firmware.py and verify_manifest.py.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from configure_build import get_symbol, set_symbol

KCONFIG_RE = re.compile(r"^(CONFIG_[A-Za-z0-9_]+)(?:=([ymn]))?$")
KERNEL_CONFIG_RE = re.compile(r"^(CONFIG_[A-Za-z0-9_]+)=y\s*$")


@dataclass
class Pkg:
    name: str
    depends: list[str] = field(default_factory=list)
    provides: list[str] = field(default_factory=list)
    kernel_config: list[str] = field(default_factory=list)
    section: str = ""
    repository: str = ""


@dataclass
class Closure:
    closure: list[str]
    to_select: list[str]
    missing: list[str]
    blocked_removes: list[str]
    virtual_providers: dict[str, str]
    builtin_satisfied: list[str]
    conditional_skipped: list[dict[str, str]]


def parse_packageinfo(path: Path) -> dict[str, Pkg]:
    pkgs: dict[str, Pkg] = {}
    text = path.read_text(encoding="utf-8", errors="replace")
    for block in text.split("\n\n"):
        fields: dict[str, str] = {}
        for line in block.splitlines():
            if line.startswith("@@"):
                break
            if ":" in line:
                key, value = line.split(":", 1)
                if key in ("Package", "Depends", "Provides", "Kernel-Config", "Section", "Repository"):
                    fields[key] = value.strip()
        name = fields.get("Package")
        if not name:
            continue
        pkgs[name] = Pkg(
            name=name,
            depends=fields.get("Depends", "").split(),
            # "Provides: @foo" marks a virtual/ABI package; both forms satisfy dependencies.
            provides=[t[1:] if t.startswith("@") else t for t in fields.get("Provides", "").split() if t],
            kernel_config=fields.get("Kernel-Config", "").split(),
            section=fields.get("Section", ""),
            repository=fields.get("Repository", ""),
        )
    return pkgs


def build_providers(pkgs: dict[str, Pkg]) -> dict[str, list[str]]:
    providers: dict[str, list[str]] = {}
    for pkg in pkgs.values():
        for virtual in pkg.provides:
            providers.setdefault(virtual, []).append(pkg.name)
    for names in providers.values():
        names.sort()
    return providers


def load_builtin_kernel_symbols(openwrt: Path, series: str) -> set[str]:
    """Kernel options explicitly built-in (=y) in target/generic config."""
    builtin: set[str] = set()
    for rel in (
        f"target/linux/generic/config-{series}",
        f"target/linux/msm89xx/config-{series}",
    ):
        path = openwrt / rel
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            m = KERNEL_CONFIG_RE.match(line)
            if m:
                builtin.add(m.group(1))
    return builtin


def kconfig_symbols(tokens: list[str]) -> list[tuple[str, str | None]]:
    symbols: list[tuple[str, str | None]] = []
    for token in tokens:
        m = KCONFIG_RE.match(token)
        if m:
            symbols.append((m.group(1), m.group(2)))
    return symbols


def compute_builtin_kmods(pkgs: dict[str, Pkg], builtin_symbols: set[str]) -> set[str]:
    """kmod packages whose required kernel options are already built-in (=y)."""
    result: set[str] = set()
    if not builtin_symbols:
        return result
    for name, pkg in pkgs.items():
        if not name.startswith("kmod-"):
            continue
        required = [sym for sym, val in kconfig_symbols(pkg.kernel_config) if val != "n"]
        if required and all(sym in builtin_symbols for sym in required):
            result.add(name)
    return result


def parse_dep_token(token: str) -> tuple[str | None, str] | None:
    """Return (condition, package) or None for pure config conditions."""
    t = token.strip()
    if t.startswith("+"):
        t = t[1:]
    if not t or t.startswith("@"):
        return None
    if ":" in t:
        cond, dep = t.split(":", 1)
    else:
        cond, dep = None, t
    dep = dep.strip().split("(", 1)[0].strip()
    if not dep or dep.startswith(("@", "!")):
        return None
    return (cond or None, dep)


def eval_condition(cond: str | None, selected: set[str]) -> bool | None:
    """Evaluate PACKAGE_* conditions; None means unknown Kconfig symbol."""
    if cond is None:
        return True
    c = cond.strip()
    neg = False
    if c.startswith("!"):
        neg = True
        c = c[1:]
    c = c.lstrip("@")
    if c.startswith("PACKAGE_"):
        value = c[len("PACKAGE_"):] in selected
        return (not value) if neg else value
    return None


def selected_packages(lines: list[str]) -> set[str]:
    selected: set[str] = set()
    for line in lines:
        m = re.match(r"^CONFIG_PACKAGE_([A-Za-z0-9.+_-]+)=[ym]$", line)
        if m:
            selected.add(m.group(1))
    return selected


def pick_provider(
    dep: str,
    providers: list[str],
    pkgs: dict[str, Pkg],
    selected: set[str],
    removes: set[str],
) -> str | None:
    candidates = [p for p in providers if p in pkgs and p not in removes]
    if not candidates:
        return None
    for group in (
        [p for p in candidates if p in selected],
        [p for p in candidates if p.endswith("-nftables") or p.endswith("-full") or p == "firewall4"],
        candidates,
    ):
        if group:
            return sorted(group)[0]
    return None


def compute_closure(
    pkgs: dict[str, Pkg],
    providers: dict[str, list[str]],
    roots: list[str],
    selected: set[str],
    removes: set[str],
    builtin_kmods: set[str],
) -> Closure:
    seen: set[str] = set()
    order: list[str] = []
    queue: deque[str] = deque()
    to_select: list[str] = []
    missing: list[str] = []
    blocked_removes: list[str] = []
    virtual_providers: dict[str, str] = {}
    builtin_satisfied: list[str] = []
    conditional_skipped: list[dict[str, str]] = []

    def add_package(name: str, origin: str) -> None:
        if name in removes:
            blocked_removes.append(f"{name} (被 {origin} 依赖)")
            return
        if name in builtin_kmods and name not in selected:
            if name not in builtin_satisfied:
                builtin_satisfied.append(name)
            return
        if name not in seen:
            seen.add(name)
            order.append(name)
            queue.append(name)
            if name not in selected:
                to_select.append(name)

    def resolve_virtual(dep: str, origin: str) -> None:
        chosen = pick_provider(dep, providers[dep], pkgs, selected, removes)
        if chosen is None:
            missing.append(f"{dep} (虚拟包，被 {origin} 依赖，无可用提供者)")
            return
        virtual_providers[dep] = chosen
        add_package(chosen, origin)

    for root in roots:
        if root in pkgs:
            add_package(root, "roots")
        elif root in providers:
            resolve_virtual(root, "roots")
        else:
            missing.append(f"{root} (根软件包不存在于 packageinfo)")

    while queue:
        name = queue.popleft()
        pkg = pkgs[name]
        for token in pkg.depends:
            parsed = parse_dep_token(token)
            if parsed is None:
                continue
            cond, dep = parsed
            truth = eval_condition(cond, selected)
            if truth is False:
                continue
            if truth is None and dep not in selected and dep not in seen:
                conditional_skipped.append({"package": name, "condition": cond or "", "dependency": dep})
                continue
            if dep in pkgs:
                add_package(dep, name)
            elif dep in providers:
                resolve_virtual(dep, name)
            else:
                missing.append(f"{dep} (被 {name} 依赖)")

    return Closure(
        closure=order,
        to_select=to_select,
        missing=missing,
        blocked_removes=blocked_removes,
        virtual_providers=virtual_providers,
        builtin_satisfied=builtin_satisfied,
        conditional_skipped=conditional_skipped,
    )


def write_result(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workspace", default=".")
    ap.add_argument("--series", required=True, help="内核分支，如 7.3 / 7.4 / 6.18 / 6.12")
    ap.add_argument("--openwrt-dir", default="", help="默认 <workspace>/openwrt")
    ap.add_argument("--meta", default="", help="默认 <workspace>/build/meta/requested-packages.json")
    ap.add_argument("--out", default="", help="默认 <workspace>/build/meta/resolved-packages.json")
    ap.add_argument("--run-defconfig", action="store_true", help="每轮应用后执行 make defconfig")
    ap.add_argument("--max-iterations", type=int, default=5)
    args = ap.parse_args()

    ws = Path(args.workspace).resolve()
    openwrt = Path(args.openwrt_dir).resolve() if args.openwrt_dir else ws / "openwrt"
    meta_path = Path(args.meta).resolve() if args.meta else ws / "build/meta/requested-packages.json"
    out_path = Path(args.out).resolve() if args.out else ws / "build/meta/resolved-packages.json"
    packageinfo = openwrt / "tmp/.packageinfo"
    cfg_path = openwrt / ".config"

    if not cfg_path.is_file():
        print(f"::error::{cfg_path} 不存在，请先运行 make defconfig", file=sys.stderr)
        return 2
    if not packageinfo.is_file():
        print(f"::error::{packageinfo} 不存在，请先运行 make defconfig 生成包元数据", file=sys.stderr)
        return 2

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    roots = list(meta.get("add", []))
    explicit_roots = list(meta.get("explicit_add", []))
    removes = set(meta.get("remove", []))

    builtin_symbols = load_builtin_kernel_symbols(openwrt, args.series)
    pkgs = parse_packageinfo(packageinfo)
    providers = build_providers(pkgs)
    builtin_kmods = compute_builtin_kmods(pkgs, builtin_symbols)

    result: Closure | None = None
    iterations = 0
    for iterations in range(1, max(args.max_iterations, 1) + 1):
        lines = cfg_path.read_text(encoding="utf-8", errors="replace").splitlines()
        selected = selected_packages(lines)
        result = compute_closure(pkgs, providers, roots, selected, removes, builtin_kmods)
        if result.missing or result.blocked_removes:
            break
        if not result.to_select:
            break
        for pkg in result.to_select:
            lines = set_symbol(lines, f"PACKAGE_{pkg}", "y")
        cfg_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        print(f"[deps] 第 {iterations} 轮补齐 {len(result.to_select)} 个依赖: {', '.join(result.to_select[:12])}"
              + (" ..." if len(result.to_select) > 12 else ""))
        if args.run_defconfig:
            proc = subprocess.run(
                ["make", "defconfig"], cwd=str(openwrt), text=True,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            )
            (ws / "build/deps-defconfig.log").write_text(proc.stdout, encoding="utf-8", newline="\n")
            if proc.returncode != 0:
                print("::error::make defconfig 在依赖补齐阶段失败，日志: build/deps-defconfig.log", file=sys.stderr)
                print(proc.stdout[-2000:], file=sys.stderr)
                return 1
    else:
        # Loop exhausted with pending dependencies.
        result = result or compute_closure(pkgs, providers, roots, set(), removes, builtin_kmods)

    assert result is not None
    closure = result.closure
    root_set = set(roots)
    deps = [p for p in closure if p not in root_set]
    kmods = [p for p in closure if p.startswith("kmod-")]
    required = []
    for p in closure:
        if p not in removes and p not in required:
            required.append(p)
    kmod_kconfig = {
        name: [sym for sym, _ in kconfig_symbols(pkgs[name].kernel_config)]
        for name in kmods if name in pkgs
    }

    payload = {
        "device": meta.get("device", ""),
        "source": meta.get("source", ""),
        "series": meta.get("series", args.series),
        "roots": roots,
        "explicit_roots": explicit_roots,
        "dependencies": deps,
        "kmods": kmods,
        "required": required,
        "builtin_satisfied": sorted(set(result.builtin_satisfied)),
        "virtual_providers": result.virtual_providers,
        "conditional_skipped": result.conditional_skipped,
        "kmod_kconfig": kmod_kconfig,
        "missing": result.missing,
        "blocked_removes": result.blocked_removes,
        "pending": result.to_select,
        "iterations": iterations,
    }
    write_result(out_path, payload)

    if result.missing:
        print("::error::以下依赖无法解析（包名不存在、feed 未启用或虚拟包无提供者）:", file=sys.stderr)
        for item in result.missing:
            print(f"  - {item}", file=sys.stderr)
        return 1
    if result.blocked_removes:
        print("::error::移除列表中的软件包是新增软件包的依赖，无法同时移除:", file=sys.stderr)
        for item in result.blocked_removes:
            print(f"  - {item}", file=sys.stderr)
        return 1
    if result.to_select:
        print("::error::依赖闭包在最大迭代次数内未收敛，仍缺少: " + ", ".join(result.to_select), file=sys.stderr)
        return 1

    print(
        f"[deps] 依赖闭包完成（{iterations} 轮）：根包 {len(roots)} 个，"
        f"自动依赖 {len(deps)} 个（其中 kmod {len(kmods)} 个），"
        f"内建内核满足 {len(payload['builtin_satisfied'])} 个"
    )
    if deps:
        print("[deps] 依赖: " + ", ".join(deps))
    if payload["builtin_satisfied"]:
        print("[deps] 内建内核已满足: " + ", ".join(payload["builtin_satisfied"]))
    if result.conditional_skipped:
        print(f"[deps] 未选中的条件依赖（按当前配置跳过）: {len(result.conditional_skipped)} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
