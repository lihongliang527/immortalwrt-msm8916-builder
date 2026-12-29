#!/usr/bin/env python3
"""Resolve the selected Linux kernel preset into build environment variables.

Presets live in config/kernels.json. 7.3/7.4 use official ImmortalWrt plus the
overlay/msm89xx target overlay; 6.12/6.18 use lkiuyu/immortalwrt directly.

Examples:
  resolve_kernel.py --preset 7.3.11
  resolve_kernel.py --preset 7.4                  # latest 7.4.x on kernel.org
  resolve_kernel.py --preset 7.3.11 --override 7.3.12
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

SUMS_URL = "https://cdn.kernel.org/pub/linux/kernel/v7.x/sha256sums.asc"
VERSION_RE = re.compile(r"^7\.(?:3|4)(?:\.[0-9]+)?$")
TARBALL_RE = re.compile(r"^linux-(7\.[34](?:\.[0-9]+)?)\.tar\.xz$")


def fetch_sums(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "msm8916-firmware-builder/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def parse_sums(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            continue
        m = TARBALL_RE.match(parts[1])
        if m:
            result[m.group(1)] = parts[0]
    return result


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def latest_in_series(sums: dict[str, str], series: str) -> str | None:
    candidates = [v for v in sums if v == series or v.startswith(series + ".")]
    return max(candidates, key=version_key) if candidates else None


def resolve(preset_name: str, presets: dict, override: str = "", sums: dict[str, str] | None = None,
            offline: bool = False) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    if preset_name not in presets:
        raise ValueError(f"未知内核预设 {preset_name}，可选: {', '.join(presets)}")
    preset = dict(presets[preset_name])
    source = preset["source"]
    series = preset["series"]
    version = preset["version"]
    sha256 = preset["sha256"]

    if override:
        if source != "official":
            raise ValueError("--override 仅支持 7.3.x / 7.4.x（官方源码 + overlay 分支）")
        if not VERSION_RE.fullmatch(override):
            raise ValueError(f"非法内核版本 {override}：只支持 7.3.x / 7.4.x，例如 7.3.11 或 7.4.3")
        series = ".".join(override.split(".")[:2])
        version = override
        if sums is None:
            if offline:
                raise ValueError("使用 --override 时需要 kernel.org 校验清单，不能离线解析")
            sums = parse_sums(fetch_sums(SUMS_URL))
        if version not in sums:
            available = sorted((v for v in sums if v.startswith(series + ".")), key=version_key)
            tail = ", ".join(available[-5:]) if available else "无"
            raise ValueError(f"kernel.org 上找不到 linux-{version}.tar.xz；该分支可用版本末尾: {tail}")
        sha256 = sums[version]
    elif preset.get("track") and not offline:
        try:
            if sums is None:
                sums = parse_sums(fetch_sums(SUMS_URL))
            latest = latest_in_series(sums, series)
            if not latest:
                raise ValueError(f"kernel.org 清单中没有 {series}.x 版本")
            if latest != version:
                warnings.append(f"跟随 {series}.x 最新版本: {version} -> {latest}")
            version = latest
            sha256 = sums[latest]
        except Exception as exc:  # network failure -> pinned fallback
            warnings.append(f"无法获取 kernel.org 最新 {series}.x（{exc}），回退到锁定版本 {version}")

    if version == series:
        sublevel = ""
        tar_name = f"linux-{version}.tar.xz"
    else:
        sublevel = "." + version[len(series) + 1:]
        tar_name = f"linux-{version}.tar.xz"

    return {
        "preset": preset_name,
        "source": source,
        "series": series,
        "version": version,
        "sha256": sha256,
        "tarball": tar_name,
        "overlay": "1" if source == "official" else "0",
        "sublevel": sublevel,
    }, warnings


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--preset", default="7.3.11")
    ap.add_argument("--override", default="", help="精确 7.3.x / 7.4.x 版本，覆盖预设")
    ap.add_argument("--presets", default="config/kernels.json")
    ap.add_argument("--sums-file", help="离线校验清单（测试用）")
    ap.add_argument("--offline", action="store_true", help="不访问网络，使用锁定版本")
    ap.add_argument("--out", help="写入 KEY=VALUE 环境文件（供 $GITHUB_ENV 使用）")
    args = ap.parse_args()

    try:
        presets = json.loads(Path(args.presets).read_text(encoding="utf-8"))
        sums = parse_sums(Path(args.sums_file).read_text(encoding="utf-8")) if args.sums_file else None
        info, warnings = resolve(args.preset, presets, args.override.strip(), sums=sums, offline=args.offline)
    except Exception as exc:
        print(f"::error::解析内核版本失败: {exc}", file=sys.stderr)
        return 2

    lines = [
        f"KERNEL_PRESET={info['preset']}",
        f"KERNEL_SOURCE={info['source']}",
        f"KERNEL_OVERLAY={info['overlay']}",
        f"KERNEL_SERIES={info['series']}",
        f"KERNEL_VERSION={info['version']}",
        f"KERNEL_SHA256={info['sha256']}",
        f"KERNEL_TARBALL={info['tarball']}",
    ]
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    print(f"Linux 内核: {info['version']} (分支 {info['series']})")
    print(f"上游来源: {info['source']}，使用 msm89xx 覆盖层: {'是' if info['overlay'] == '1' else '否'}")
    print(f"源码包: {info['tarball']}")
    print(f"SHA256: {info['sha256']}")
    for warning in warnings:
        print(f"::warning::{warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
