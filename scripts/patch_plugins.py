#!/usr/bin/env python3
"""Apply build compatibility patches to third-party packages installed by install_plugins.py.

Run after plugins are copied into openwrt/package and before `make defconfig`.
Patches are idempotent so repeated builds and reruns do not duplicate edits.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

UT_MINIFY_RE = re.compile(r"^LUCI_MINIFY_UT\s*[:?]?=.*$", re.M)
UT_MINIFY_OFF_RE = re.compile(r"^LUCI_MINIFY_UT\s*[:?]?=\s*0\s*$", re.M)
JS_MINIFY_RE = re.compile(r"^LUCI_MINIFY_JS\s*[:?]?=.*$", re.M)

SEVENDOLLAR_NOTE = (
    "# 新版 LuCI 的 luci.mk 默认预编译 .ut 模板，但 7Dollar 模板在编译期 import 主题自带模块\n"
    "# 'luci.7dollar'，宿主 ucode 无法解析（Unable to resolve path for module 'luci.7dollar'）。\n"
    "# 与 Argon 主题相同，改为随包发布模板源码，由运行时 ucode 加载。\n"
)


def patch_luci_theme_7dollar(pkg: Path) -> list[str]:
    """Force LUCI_MINIFY_UT:=0 in the 7Dollar theme Makefile."""
    mk = pkg / "Makefile"
    if not mk.is_file():
        return []
    text = mk.read_text(encoding="utf-8")
    if UT_MINIFY_OFF_RE.search(text):
        return []
    if UT_MINIFY_RE.search(text):
        text = UT_MINIFY_RE.sub("LUCI_MINIFY_UT:=0", text, count=1)
    elif JS_MINIFY_RE.search(text):
        text = JS_MINIFY_RE.sub(lambda m: m.group(0) + "\n\n" + SEVENDOLLAR_NOTE + "LUCI_MINIFY_UT:=0",
                                text, count=1)
    else:
        idx = text.find("include ")
        block = SEVENDOLLAR_NOTE + "LUCI_MINIFY_UT:=0\n\n"
        text = text[:idx] + block + text[idx:] if idx != -1 else text.rstrip() + "\n\n" + block
    mk.write_text(text, encoding="utf-8")
    return ["luci-theme-7dollar: 设置 LUCI_MINIFY_UT:=0（修复模板预编译无法解析 luci.7dollar）"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dest", required=True, help="已安装插件的 package 目录，例如 openwrt/package")
    args = ap.parse_args()

    dest = Path(args.dest)
    changes: list[str] = []
    theme = dest / "luci-theme-7dollar"
    if theme.is_dir():
        changes.extend(patch_luci_theme_7dollar(theme))
    for line in changes:
        print(f"[plugins] {line}")
    if not changes:
        print("[plugins] 无需应用构建兼容补丁")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
