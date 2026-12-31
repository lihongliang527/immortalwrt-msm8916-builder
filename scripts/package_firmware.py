#!/usr/bin/env python3
"""Collect firmware outputs, rename them, build EDL images and write metadata/checksums.

Naming follows the kwrt convention with the kernel version inserted before the
filesystem suffix:

  immortalwrt-<MM.DD.YYYY>-msm89xx-msm8916-openstick-<device>-linux-<kernel>-squashfs-sysupgrade.bin

Outputs a flat dist/ directory (all names carry the build prefix so multiple
kernel versions can share one per-device GitHub Release):
  - renamed OpenWrt build outputs (sysupgrade.bin, boot.img, system.img, manifest, ...)
  - <prefix>-flash-edl.zip / <prefix>-flash-images.zip
  - <prefix>-BUILD-INFO.txt, <prefix>-release-notes.md, <prefix>-meta.json
  - <prefix>-SHA256SUMS.txt
No password or secret is written to any output file.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import shutil
import sys
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

BRAND = "immortalwrt"
TARGET = "msm89xx"
SUBTARGET = "msm8916"
BUILD_DATE_RE = re.compile(r"^\d{2}\.\d{2}\.\d{4}$")

EDL_README = """EDL / 9008 镜像包说明
======================

本压缩包包含 512 字节对齐的 boot.img 与 rootfs.img，供已具备 OpenStick GPT /
引导环境（lk2nd 等）的设备通过 9008/EDL 写入 boot 与 rootfs 分区。

重要：
1. 首次从原厂 Android 转换前，必须完整备份原厂分区，尤其是基带/射频校准分区
   fsc、fsg、modemst1、modemst2；丢失可能导致无法注册移动网络。
2. 分区偏移因机型与 GPT 布局而异，请使用与你设备匹配的刷机脚本/分区表，
   不要直接套用其它机型的扇区号。
3. 写入 rootfs 后、首次启动前，通常需要清零 rootfs_data 分区头部若干 MiB，
   让系统重新建立 overlay；具体偏移请参考对应机型的刷机说明。
4. 刷写过程不要断电。刷机有风险，请自行确认已备份。

校验：
  sha256sum -c SHA256SUMS.txt

系统内升级若提供 *-squashfs-sysupgrade.bin，请优先使用该文件；
若为 6.x 分支则上游只生成 ext4-boot.img.gz / ext4-system.img.gz，请使用对应镜像包按该分支流程刷写。
"""

SPARSE_README = """6.x 镜像包说明
===============

本压缩包由 lkiuyu/immortalwrt 原生 msm89xx target 的输出解压得到：
  - boot.img（由 *-ext4-boot.img.gz 解压）
  - system.img（由 *-ext4-system.img.gz 解压；该 target 会经 sparse-img 处理，为 Android sparse 格式）

请使用与该 target 匹配的刷机流程与工具（例如社区 fastboot / EDL 工具链），
不要把它当作 7.x 的 raw rootfs.img 直接按固定偏移写入。

重要：
1. 首次从原厂 Android 转换前，必须完整备份原厂分区，尤其是基带/射频校准分区
   fsc、fsg、modemst1、modemst2；丢失可能导致无法注册移动网络。
2. 分区偏移与刷写方式因机型而异，请使用与你的设备匹配的刷机脚本与分区表。
3. 刷写过程不要断电。刷机有风险，请自行确认已备份。

校验：
  sha256sum -c SHA256SUMS.txt
"""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    return values


def build_prefix(device: str, kernel_version: str, build_date: str) -> str:
    """immortalwrt-<MM.DD.YYYY>-msm89xx-msm8916-openstick-<device>-linux-<kernel>"""
    return (
        f"{BRAND}-{build_date}-{TARGET}-{SUBTARGET}"
        f"-openstick-{device}-linux-{kernel_version}"
    )


def renamed_output_name(name: str, old_prefix: str, new_prefix: str) -> str:
    """Rename an OpenWrt output to the kwrt-style build prefix."""
    if name.startswith(old_prefix + "-") or name.startswith(old_prefix + "."):
        return new_prefix + name[len(old_prefix):]
    if name == "sha256sums":
        return f"{new_prefix}-sha256sums"
    return f"{new_prefix}-{name}"


def read_image_bytes(path: Path) -> bytes:
    """Read an image, decompressing gzip outputs such as *-ext4-boot.img.gz."""
    data = path.read_bytes()
    if data[:2] == b"\x1f\x8b":
        return gzip.decompress(data)
    return data


def find_output(bin_dir: Path, device: str) -> tuple[Path, Path, Path | None]:
    """Find boot/system images (required) and sysupgrade.bin (optional).

    7.x target outputs *-squashfs-boot.img, *-squashfs-system.img and
    *-squashfs-sysupgrade.bin. lkiuyu 6.x target uses ext4 rootfs with gzip
    and outputs *-ext4-boot.img.gz / *-ext4-system.img.gz (no sysupgrade.bin).
    """
    prefix = f"immortalwrt-{TARGET}-{SUBTARGET}-openstick-{device}"

    def first(paths: list[str]) -> Path | None:
        for pattern in paths:
            hits = sorted(bin_dir.glob(pattern))
            if hits:
                return hits[0]
        return None

    boot = first([
        f"{prefix}-squashfs-boot.img",
        f"{prefix}-ext4-boot.img.gz",
        f"{prefix}-ext4-boot.img",
        f"*openstick-{device}-*-boot.img.gz",
        f"*openstick-{device}-*-boot.img",
    ])
    system = first([
        f"{prefix}-squashfs-system.img",
        f"{prefix}-ext4-system.img.gz",
        f"{prefix}-ext4-system.img",
        f"*openstick-{device}-*-system.img.gz",
        f"*openstick-{device}-*-system.img",
    ])
    sysupgrade = first([
        f"{prefix}-squashfs-sysupgrade.bin",
        f"*openstick-{device}-*-sysupgrade.bin",
    ])
    if not boot or not system:
        raise FileNotFoundError(
            f"在 {bin_dir} 中找不到 {device} 的完整产物（boot.img / system.img）；"
            f"实际文件: {', '.join(sorted(p.name for p in bin_dir.iterdir() if p.is_file())) or '空'}"
        )
    return boot, system, sysupgrade


def pad_to_512(data: bytes) -> bytes:
    remainder = len(data) % 512
    return data if remainder == 0 else data + b"\x00" * (512 - remainder)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workspace", default=".")
    ap.add_argument("--bin-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--device", required=True)
    ap.add_argument("--kernel-version", required=True)
    ap.add_argument("--kernel-series", required=True)
    ap.add_argument("--kernel-source", required=True)
    ap.add_argument("--kernel-preset", default="")
    ap.add_argument("--build-date", default="", help="固件名日期，格式 MM.DD.YYYY；默认取当前北京时间")
    args = ap.parse_args()

    ws = Path(args.workspace).resolve()
    bin_dir = Path(args.bin_dir).resolve()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    # 清理旧产物，避免 Release 混入上一次构建文件
    for child in out.iterdir():
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()

    build_date = args.build_date.strip() or datetime.now(
        timezone(timedelta(hours=8))).strftime("%m.%d.%Y")
    if not BUILD_DATE_RE.fullmatch(build_date):
        print(f"::error::非法 --build-date {build_date!r}，格式应为 MM.DD.YYYY", file=sys.stderr)
        return 2

    old_prefix = f"immortalwrt-{TARGET}-{SUBTARGET}-openstick-{args.device}"
    prefix = build_prefix(args.device, args.kernel_version, build_date)

    try:
        boot, system, sysupgrade = find_output(bin_dir, args.device)
    except FileNotFoundError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1

    copied: list[Path] = []
    renamed: dict[str, str] = {}
    for item in sorted(bin_dir.iterdir()):
        if item.is_file():
            new_name = renamed_output_name(item.name, old_prefix, prefix)
            target = out / new_name
            shutil.copy2(item, target)
            copied.append(target)
            renamed[item.name] = new_name

    sysupgrade_new = renamed.get(sysupgrade.name) if sysupgrade else None
    boot_new = renamed.get(boot.name, boot.name)
    system_new = renamed.get(system.name, system.name)

    # 7.x（official + overlay）输出 raw rootfs，生成 512 字节对齐的 EDL 镜像包；
    # 6.x（lkiuyu 原生 target）的 system.img 为 sparse 格式，原样打包，不做 raw 对齐。
    if args.kernel_source == "official":
        boot_padded = pad_to_512(read_image_bytes(boot))
        rootfs_padded = pad_to_512(read_image_bytes(system))
        boot_hash = hashlib.sha256(boot_padded).hexdigest()
        rootfs_hash = hashlib.sha256(rootfs_padded).hexdigest()
        zip_name = f"{prefix}-flash-edl.zip"
        zip_label = "EDL/9008 镜像包（512 字节对齐）"
        zip_path = out / zip_name
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.writestr("boot.img", boot_padded)
            zf.writestr("rootfs.img", rootfs_padded)
            zf.writestr("README.txt", EDL_README)
            zf.writestr("SHA256SUMS.txt", f"{boot_hash}  boot.img\n{rootfs_hash}  rootfs.img\n")
    else:
        boot_bytes = read_image_bytes(boot)
        system_bytes = read_image_bytes(system)
        boot_hash = hashlib.sha256(boot_bytes).hexdigest()
        system_hash = hashlib.sha256(system_bytes).hexdigest()
        zip_name = f"{prefix}-flash-images.zip"
        zip_label = "6.x 镜像包（解压后的 boot.img + system.img）"
        zip_path = out / zip_name
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.writestr("boot.img", boot_bytes)
            zf.writestr("system.img", system_bytes)
            zf.writestr("README.txt", SPARSE_README)
            zf.writestr("SHA256SUMS.txt", f"{boot_hash}  boot.img\n{system_hash}  system.img\n")

    source = read_env_file(ws / "build/meta/source.env")
    summary = ""
    summary_path = ws / "build/init-summary.txt"
    if summary_path.is_file():
        summary = summary_path.read_text(encoding="utf-8").strip()
    requested = read_json(ws / "build/meta/requested-packages.json")
    resolved = read_json(ws / "build/meta/resolved-packages.json")
    deps = resolved.get("dependencies", [])
    kmods = resolved.get("kmods", [])
    builtin_satisfied = resolved.get("builtin_satisfied", [])
    explicit_add = requested.get("explicit_add", requested.get("add", []))

    build_time = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S %z")
    naming_example = (
        f"{BRAND}-{build_date}-{TARGET}-{SUBTARGET}-openstick-{args.device}"
        f"-linux-{args.kernel_version}-squashfs-sysupgrade.bin"
        if sysupgrade_new
        else boot_new
    )
    info_lines = [
        "ImmortalWrt MSM8916 固件构建信息",
        "==================================",
        f"设备: {args.device} (target {TARGET}/{SUBTARGET}, profile openstick-{args.device})",
        f"Linux 内核: {args.kernel_version} (分支 {args.kernel_series})",
        f"内核预设: {args.kernel_preset or args.kernel_version}",
        f"上游来源: {args.kernel_source}",
        f"上游仓库: {source.get('UPSTREAM_REPO', 'unknown')}",
        f"上游提交: {source.get('UPSTREAM_COMMIT', 'unknown')}",
        f"构建时间: {build_time}",
        f"固件命名: {naming_example}",
        f"构建前缀: {prefix}",
        "",
        "初始化配置（不含密码）:",
        summary or "(未找到 init-summary.txt)",
        "",
        "软件包定制:",
        f"  显式新增 ({len(explicit_add)}): {', '.join(explicit_add) or '无'}",
        f"  自动解析依赖 ({len(deps)}，其中 kmod {len(kmods)}): {', '.join(deps) or '无'}",
        f"  内建内核已满足 ({len(builtin_satisfied)}): {', '.join(builtin_satisfied) or '无'}",
        f"  移除 ({len(requested.get('remove', []))}): {', '.join(requested.get('remove', [])) or '无'}",
        "",
        "主要文件:",
        f"  系统内升级: {sysupgrade_new or '未生成（该上游 target 仅输出 boot/system（ext4 *.img.gz），请使用 6.x 镜像包）'}",
        f"  {zip_label}: {zip_name}",
        f"  OpenWrt 原始产物: {boot_new}, {system_new}",
    ]
    info_name = f"{prefix}-BUILD-INFO.txt"
    (out / info_name).write_text("\n".join(info_lines) + "\n", encoding="utf-8", newline="\n")

    notes = [
        f"## ImmortalWrt MSM8916 · {args.device} · Linux {args.kernel_version}",
        "",
        "| 项目 | 内容 |",
        "| --- | --- |",
        f"| 机型 | `{args.device}` (`openstick-{args.device}`) |",
        f"| 内核 | Linux `{args.kernel_version}`（分支 `{args.kernel_series}`，来源 `{args.kernel_source}`） |",
        f"| 上游提交 | `{source.get('UPSTREAM_COMMIT', 'unknown')}` |",
        f"| 构建时间 | {build_time} |",
        f"| 固件命名 | `{naming_example}` |",
        (
            f"| 系统内升级包 | `{sysupgrade_new}` |"
            if sysupgrade_new
            else "| 系统内升级包 | 该分支仅输出 `-ext4-boot.img.gz` / `-ext4-system.img.gz`（无 `sysupgrade.bin`），请使用 6.x 镜像包 |"
        ),
        f"| {zip_label} | `{zip_name}` |",
        "",
        "### 初始化配置（编译时写入，首次启动生效）",
        "",
        "```text",
        summary or "(未找到初始化配置摘要)",
        "```",
        "",
        "> 密码不会写入日志或本说明；请查看你修改后的 `config/system.conf` 或仓库 Secrets。",
        "",
        "### 软件包定制与依赖",
        "",
        f"- 显式新增：{', '.join(f'`{p}`' for p in explicit_add) or '无'}",
        f"- 自动补齐依赖（{len(deps)} 个，其中 kmod {len(kmods)} 个）：{', '.join(f'`{p}`' for p in deps) or '无'}",
        f"- 由内建内核满足（无需单独打包）：{', '.join(f'`{p}`' for p in builtin_satisfied) or '无'}",
        f"- 移除：{', '.join(f'`{p}`' for p in requested.get('remove', [])) or '无'}",
        "",
        "### 使用方式",
        "",
        (
            "1. 已运行 ImmortalWrt/OpenWrt 的设备：下载 `*-squashfs-sysupgrade.bin` 后在设备上执行 `sysupgrade`（不保留配置加 `-n`）。"
            if sysupgrade_new
            else "1. 本分支（6.x，ext4 rootfs）上游输出为 `-ext4-boot.img.gz` / `-ext4-system.img.gz`，没有 `sysupgrade.bin`；请使用下方镜像包（内含解压后的 `boot.img` 与 `system.img`），或按设备当前系统的升级方式处理。"
        ),
        (
            f"2. 首次刷入或需要 EDL/9008：下载 `{zip_name}`，内含 512 字节对齐的 `boot.img`、`rootfs.img` 与说明；刷前务必先备份原厂分区，尤其是基带校准分区。"
            if args.kernel_source == "official"
            else f"2. 6.x 分支请下载 `{zip_name}`，内含解压后的 `boot.img` 与 `system.img`（`system.img` 为 Android sparse 格式）；请按 lkiuyu/openstick target 的刷机流程使用，刷前务必先备份原厂分区，尤其是基带校准分区。"
        ),
        f"3. 完整校验值见 `{prefix}-SHA256SUMS.txt`；原始产物与元数据见 Actions Artifacts。",
        "",
        "> 本固件基于社区 `msm89xx` target 与第三方 feed，非 ImmortalWrt 官方支持机型；刷机有风险，请自行确认备份与分区布局。",
    ]
    notes_name = f"{prefix}-release-notes.md"
    (out / notes_name).write_text("\n".join(notes) + "\n", encoding="utf-8", newline="\n")

    meta = {
        "device": args.device,
        "profile": f"openstick-{args.device}",
        "kernel_version": args.kernel_version,
        "kernel_series": args.kernel_series,
        "kernel_source": args.kernel_source,
        "kernel_preset": args.kernel_preset or args.kernel_version,
        "upstream_commit": source.get("UPSTREAM_COMMIT", "unknown"),
        "upstream_repo": source.get("UPSTREAM_REPO", "unknown"),
        "build_date": build_date,
        "build_time": build_time,
        "prefix": prefix,
        "naming_example": naming_example,
        "sysupgrade": sysupgrade_new,
        "flash_zip": zip_name,
        "flash_zip_label": zip_label,
        "boot_image": boot_new,
        "system_image": system_new,
        "init_summary": summary,
        "packages": {
            "explicit_add": explicit_add,
            "add": requested.get("add", []),
            "remove": requested.get("remove", []),
            "dependencies": deps,
            "kmods": kmods,
            "builtin_satisfied": builtin_satisfied,
        },
    }
    meta_name = f"{prefix}-meta.json"
    (out / meta_name).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    sums_name = f"{prefix}-SHA256SUMS.txt"
    sums_lines: list[str] = []
    for path in sorted(out.iterdir()):
        if path.is_file() and path.name != sums_name:
            sums_lines.append(f"{sha256_file(path)}  {path.name}")
    (out / sums_name).write_text("\n".join(sums_lines) + "\n", encoding="utf-8", newline="\n")

    print(f"[package] 输出目录: {out}")
    print(f"[package] 固件前缀: {prefix}")
    for path in sorted(out.iterdir()):
        if path.is_file():
            print(f"  {path.stat().st_size:>12}  {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
