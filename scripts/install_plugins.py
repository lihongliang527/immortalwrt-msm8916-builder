#!/usr/bin/env python3
"""Clone standalone third-party OpenWrt packages listed in config/plugins.conf.

Line format:  name|git-url|ref-or-branch(optional)|subdir(optional)
Destination:  <dest>/<name>   (normally openwrt/package/<name>)
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
URL_RE = re.compile(r"^(https?://|ssh://|git@|file://)")
HEX_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")


def parse_plugins(path: Path) -> list[dict[str, str]]:
    plugins: list[dict[str, str]] = []
    seen: set[str] = set()
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 2 or len(parts) > 4:
            raise ValueError(f"{path}:{lineno}: 格式应为 名称|URL|分支(可空)|子目录(可空)")
        name, url = parts[0], parts[1]
        ref = parts[2] if len(parts) > 2 else ""
        subdir = parts[3] if len(parts) > 3 else ""
        if not NAME_RE.fullmatch(name):
            raise ValueError(f"{path}:{lineno}: 非法插件名 {name!r}")
        if name in seen:
            raise ValueError(f"{path}:{lineno}: 插件名重复 {name}")
        if not URL_RE.match(url):
            raise ValueError(f"{path}:{lineno}: 仅支持 https/ssh/git@/file 地址，得到 {url!r}")
        if subdir and (subdir.startswith("/") or ".." in Path(subdir).parts):
            raise ValueError(f"{path}:{lineno}: 子目录必须是仓库内相对路径")
        seen.add(name)
        plugins.append({"name": name, "url": url, "ref": ref, "subdir": subdir})
    return plugins


def run(cmd: list[str], cwd: Path | None = None) -> None:
    print("[plugins] $ " + " ".join(cmd))
    subprocess.run(cmd, cwd=cwd, check=True)


def clone_plugin(plugin: dict[str, str], tmp: Path) -> None:
    url, ref = plugin["url"], plugin["ref"]
    if ref and not HEX_RE.fullmatch(ref):
        try:
            run(["git", "clone", "--depth", "1", "--branch", ref, url, str(tmp)])
            return
        except subprocess.CalledProcessError:
            shutil.rmtree(tmp, ignore_errors=True)
            print(f"[plugins] 分支/标签 {ref} 浅克隆失败，尝试按提交拉取")
    run(["git", "clone", "--depth", "1", url, str(tmp)])
    if ref:
        run(["git", "fetch", "--depth", "1", "origin", ref], cwd=tmp)
        run(["git", "checkout", "--detach", "FETCH_HEAD"], cwd=tmp)


def install_plugin(plugin: dict[str, str], dest_root: Path, work_root: Path) -> None:
    dest = dest_root / plugin["name"]
    work_root.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=plugin["name"] + "-", dir=work_root))
    try:
        clone_plugin(plugin, tmp / "repo")
        repo = tmp / "repo"
        src = repo / plugin["subdir"] if plugin["subdir"] else repo
        if not src.is_dir():
            raise RuntimeError(f"仓库中找不到子目录 {plugin['subdir']}")
        if not (src / "Makefile").is_file():
            raise RuntimeError(f"{plugin['name']} 的 {plugin['subdir'] or '仓库根目录'} 下没有 Makefile，不是 OpenWrt 软件包")
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(src, dest, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        print(f"[plugins] 已安装 {plugin['name']} -> {dest}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", default="config/plugins.conf")
    ap.add_argument("--dest", required=True, help="package 目录，例如 openwrt/package")
    ap.add_argument("--work-dir", default="build/plugin-src")
    args = ap.parse_args()

    try:
        plugins = parse_plugins(Path(args.config))
    except ValueError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 2
    if not plugins:
        print("[plugins] 没有启用的独立第三方插件")
        return 0
    for plugin in plugins:
        try:
            install_plugin(plugin, Path(args.dest), Path(args.work_dir))
        except Exception as exc:
            print(f"::error::安装插件 {plugin['name']} 失败: {exc}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
