#!/usr/bin/env python3
"""Collect firmware outputs, build EDL images and write release metadata/checksums.

Outputs a flat dist/ directory:
  - OpenWrt build outputs (sysupgrade.bin, boot.img, system.img, manifest, buildinfo, ...)
  - flash-edl-<device>-linux-<version>.zip  (512-byte padded boot.img + rootfs.img)
  - BUILD-INFO.txt, release-notes.md, SHA256SUMS.txt
No password or secret is written to any output file.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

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
若为 6.x 分支则只有 boot.img / system.img，请使用对应镜像包按该分支流程刷写。
"""

SPARSE_README = """6.x 镜像包说明
===============

本压缩包为 lkiuyu/immortalwrt 原生 msm89xx target 的原始输出：
  - boot.img
  - system.img（该 target 会经 sparse-img 处理，为 Android sparse 格式）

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


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    return values


def find_output(bin_dir: Path, device: str) -> tuple[Path, Path, Path | None]:
    """Find boot/system images (required) and sysupgrade.bin (optional).

    7.x target outputs boot.img + system.img + sysupgrade.bin; lkiuyu 6.x target
    only outputs boot.img + system.img, so sysupgrade is optional.
    """
    prefix = f"immortalwrt-msm89xx-msm8916-openstick-{device}"
    boot = bin_dir / f"{prefix}-squashfs-boot.img"
    system = bin_dir / f"{prefix}-squashfs-system.img"
    sysupgrade = bin_dir / f"{prefix}-squashfs-sysupgrade.bin"
    if not boot.is_file() or not system.is_file():
        boots = sorted(bin_dir.glob(f"*openstick-{device}-*squashfs-boot.img"))
        systems = sorted(bin_dir.glob(f"*openstick-{device}-*squashfs-system.img"))
        if boots and systems:
            boot, system = boots[0], systems[0]
    if not boot.is_file() or not system.is_file():
        raise FileNotFoundError(
            f"在 {bin_dir} 中找不到 {device} 的完整产物（boot.img / system.img）；"
            f"实际文件: {', '.join(sorted(p.name for p in bin_dir.iterdir() if p.is_file())) or '空'}"
        )
    if not sysupgrade.is_file():
        upgrades = sorted(bin_dir.glob(f"*openstick-{device}-*squashfs-sysupgrade.bin"))
        sysupgrade = upgrades[0] if upgrades else None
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

    try:
        boot, system, sysupgrade = find_output(bin_dir, args.device)
    except FileNotFoundError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1

    copied: list[Path] = []
    for item in sorted(bin_dir.iterdir()):
        if item.is_file():
            target = out / item.name
            shutil.copy2(item, target)
            copied.append(target)

    # 7.x（official + overlay）输出 raw rootfs，生成 512 字节对齐的 EDL 镜像包；
    # 6.x（lkiuyu 原生 target）的 system.img 为 sparse 格式，原样打包，不做 raw 对齐。
    if args.kernel_source == "official":
        boot_padded = pad_to_512(boot.read_bytes())
        rootfs_padded = pad_to_512(system.read_bytes())
        boot_hash = hashlib.sha256(boot_padded).hexdigest()
        rootfs_hash = hashlib.sha256(rootfs_padded).hexdigest()
        zip_name = f"flash-edl-{args.device}-linux-{args.kernel_version}.zip"
        zip_label = "EDL/9008 镜像包（512 字节对齐）"
        zip_path = out / zip_name
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.writestr("boot.img", boot_padded)
            zf.writestr("rootfs.img", rootfs_padded)
            zf.writestr("README.txt", EDL_README)
            zf.writestr("SHA256SUMS.txt", f"{boot_hash}  boot.img\n{rootfs_hash}  rootfs.img\n")
    else:
        boot_bytes = boot.read_bytes()
        system_bytes = system.read_bytes()
        boot_hash = hashlib.sha256(boot_bytes).hexdigest()
        system_hash = hashlib.sha256(system_bytes).hexdigest()
        zip_name = f"flash-images-{args.device}-linux-{args.kernel_version}.zip"
        zip_label = "6.x 镜像包（原始 boot.img + system.img）"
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
    req_path = ws / "build/meta/requested-packages.json"
    requested = json.loads(req_path.read_text(encoding="utf-8")) if req_path.is_file() else {}

    build_time = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S %z")
    info_lines = [
        "ImmortalWrt MSM8916 固件构建信息",
        "==================================",
        f"设备: {args.device} (target msm89xx/msm8916, profile openstick-{args.device})",
        f"Linux 内核: {args.kernel_version} (分支 {args.kernel_series})",
        f"内核预设: {args.kernel_preset or args.kernel_version}",
        f"上游来源: {args.kernel_source}",
        f"上游仓库: {source.get('UPSTREAM_REPO', 'unknown')}",
        f"上游提交: {source.get('UPSTREAM_COMMIT', 'unknown')}",
        f"构建时间: {build_time}",
        "",
        "初始化配置（不含密码）:",
        summary or "(未找到 init-summary.txt)",
        "",
        "软件包定制:",
        f"  新增 ({len(requested.get('add', []))}): {', '.join(requested.get('add', [])) or '无'}",
        f"  移除 ({len(requested.get('remove', []))}): {', '.join(requested.get('remove', [])) or '无'}",
        "",
        "主要文件:",
        f"  系统内升级: {sysupgrade.name if sysupgrade else '未生成（该上游 target 仅输出 boot/system，请使用 6.x 镜像包）'}",
        f"  {zip_label}: {zip_name}",
        f"  OpenWrt 原始产物: {boot.name}, {system.name}",
    ]
    info_path = out / "BUILD-INFO.txt"
    info_path.write_text("\n".join(info_lines) + "\n", encoding="utf-8", newline="\n")

    notes = [
        f"## ImmortalWrt MSM8916 · {args.device} · Linux {args.kernel_version}",
        "",
        "| 项目 | 内容 |",
        "| --- | --- |",
        f"| 机型 | `{args.device}` (`openstick-{args.device}`) |",
        f"| 内核 | Linux `{args.kernel_version}`（分支 `{args.kernel_series}`，来源 `{args.kernel_source}`） |",
        f"| 上游提交 | `{source.get('UPSTREAM_COMMIT', 'unknown')}` |",
        f"| 构建时间 | {build_time} |",
        f"| 系统内升级包 | `{sysupgrade.name}` |" if sysupgrade else "| 系统内升级包 | 该分支仅输出 boot.img / system.img，请使用 6.x 镜像包 |",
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
        "### 软件包定制",
        "",
        f"- 新增：{', '.join(f'`{p}`' for p in requested.get('add', [])) or '无'}",
        f"- 移除：{', '.join(f'`{p}`' for p in requested.get('remove', [])) or '无'}",
        "",
        "### 使用方式",
        "",
        (
            "1. 已运行 ImmortalWrt/OpenWrt 的设备：下载 `*-squashfs-sysupgrade.bin` 后在设备上执行 `sysupgrade`（不保留配置加 `-n`）。"
            if sysupgrade
            else "1. 本分支（6.x）仅生成 `boot.img` / `system.img`，没有 `sysupgrade.bin`；请使用下方 EDL 镜像包，或按设备当前系统的升级方式处理。"
        ),
        (
            "2. 首次刷入或需要 EDL/9008：下载 `flash-edl-*.zip`，内含 512 字节对齐的 `boot.img`、`rootfs.img` 与说明；刷前务必先备份原厂分区，尤其是基带校准分区。"
            if args.kernel_source == "official"
            else "2. 6.x 分支请下载 `flash-images-*.zip`，内含原始 `boot.img` 与 `system.img`（sparse 格式）；请按 lkiuyu/openstick target 的刷机流程使用，刷前务必先备份原厂分区，尤其是基带校准分区。"
        ),
        "3. 完整校验值见 Release 附件 `SHA256SUMS.txt`；原始产物与元数据见 Actions Artifacts。",
        "",
        "> 本固件基于社区 `msm89xx` target 与第三方 feed，非 ImmortalWrt 官方支持机型；刷机有风险，请自行确认备份与分区布局。",
    ]
    notes_path = out / "release-notes.md"
    notes_path.write_text("\n".join(notes) + "\n", encoding="utf-8", newline="\n")

    sums_lines: list[str] = []
    for path in sorted(out.iterdir()):
        if path.is_file() and path.name != "SHA256SUMS.txt":
            sums_lines.append(f"{sha256_file(path)}  {path.name}")
    (out / "SHA256SUMS.txt").write_text("\n".join(sums_lines) + "\n", encoding="utf-8", newline="\n")

    print(f"[package] 输出目录: {out}")
    for path in sorted(out.iterdir()):
        if path.is_file():
            print(f"  {path.stat().st_size:>12}  {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
