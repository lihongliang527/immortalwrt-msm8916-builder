#!/usr/bin/env python3
"""Apply an update plan produced by check_upstreams.py to the working tree.

Updates config/upstreams.conf, config/overlay.conf, config/kernels.json and,
when the overlay source changed, replaces overlay/msm89xx/{target,package,
toolchain,patches} from the new upstream archive and updates PROVENANCE.md.
"""
from __future__ import annotations

import argparse
import io
import json
import re
import shutil
import sys
import tarfile
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from importlib import import_module

_kv = import_module("check_upstreams")  # filename has no dash, safe to import
read_kv = _kv.read_kv
update_kv = _kv.update_kv

OVERLAY_DIRS = ("target", "package", "toolchain", "patches")
EXEC_PATHS = (
    "package/base-files/files/etc/rc.button/power",
    "target/linux/msm89xx/base-files/lib/preinit/79-format-rootfs-data",
    "target/linux/msm89xx/base-files/lib/preinit/80_mount_root",
    "target/linux/msm89xx/base-files/lib/upgrade/platform.sh",
)
SKIP_EXT = (".png", ".jpg", ".jpeg", ".gif", ".gz", ".xz", ".zst", ".bin", ".ko", ".o", ".a", ".so", ".elf")


def fetch_bytes(url: str, timeout: int = 120) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "msm8916-firmware-builder/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def archive_url(repo: str, sha: str) -> str:
    base = repo[:-4] if repo.endswith(".git") else repo
    if base.startswith("https://github.com/"):
        base = base[len("https://github.com/"):]
    return f"https://github.com/{base}/archive/{sha}.tar.gz"


def normalize_file(path: Path) -> bool:
    if path.suffix.lower() in SKIP_EXT or not path.is_file():
        return False
    data = path.read_bytes()
    if b"\x00" in data or b"\r\n" not in data:
        return False
    path.write_bytes(data.replace(b"\r\n", b"\n").replace(b"\r", b"\n"))
    return True


def sync_overlay(workspace: Path, repo: str, sha: str, archive_path: Path | None = None) -> int:
    data = archive_path.read_bytes() if archive_path else fetch_bytes(archive_url(repo, sha))
    overlay = workspace / "overlay/msm89xx"
    files: dict[str, bytes] = {}
    prefix = None
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
        for member in tf.getmembers():
            parts = member.name.split("/")
            if len(parts) >= 3 and parts[1:3] == ["scripts", "msm89xx"]:
                prefix = "/".join(parts[:3]) + "/"
                break
        if not prefix:
            raise RuntimeError("上游归档中找不到 scripts/msm89xx")
        for member in tf.getmembers():
            if not member.isfile() or not member.name.startswith(prefix):
                continue
            rel = member.name[len(prefix):]
            if not rel or rel.startswith("/") or ".." in Path(rel).parts:
                continue
            if rel.split("/", 1)[0] not in OVERLAY_DIRS:
                continue
            fh = tf.extractfile(member)
            if fh is not None:
                files[rel] = fh.read()
    if not any(rel.startswith("target/linux/msm89xx/") for rel in files):
        raise RuntimeError("上游覆盖层中缺少 target/linux/msm89xx，拒绝同步")
    for name in OVERLAY_DIRS:
        target = overlay / name
        if target.exists():
            shutil.rmtree(target)
    for rel, content in sorted(files.items()):
        dest = overlay / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
    converted = 0
    for rel in files:
        if normalize_file(overlay / rel):
            converted += 1
    for rel in EXEC_PATHS:
        p = overlay / rel
        if p.is_file():
            try:
                p.chmod(p.stat().st_mode | 0o111)
            except OSError:
                pass
    prov = overlay / "PROVENANCE.md"
    if prov.is_file():
        text = prov.read_text(encoding="utf-8")
        date = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
        new_text, n = re.subn(
            r"(- 来源提交：`)[0-9a-f]{40}(`（)[^）]*(）)",
            rf"\g<1>{sha}\g<2>{date}\g<3>",
            text,
        )
        if n:
            prov.write_text(new_text, encoding="utf-8", newline="\n")
        else:
            print("::warning::PROVENANCE.md 中未找到来源提交行，未更新说明", file=sys.stderr)
    print(f"[apply] 已同步 overlay/msm89xx: {len(files)} 个文件（CRLF 转换 {converted} 个）")
    return len(files)


def update_kernels(path: Path, plan: dict) -> None:
    kernels = json.loads(path.read_text(encoding="utf-8"))
    changed = False
    for series in ("7.4", "6.18", "6.12"):
        info = plan.get("kernels", {}).get(series)
        if not info or not info.get("changed"):
            continue
        entry = kernels.setdefault(series, {})
        entry["version"] = info["latest"]
        entry["sha256"] = info["sha256"]
        changed = True
    if changed:
        path.write_text(json.dumps(kernels, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def apply_plan(workspace: Path, plan: dict, archive_path: Path | None = None) -> None:
    upstreams = workspace / "config/upstreams.conf"
    updates: dict[str, str] = {}
    if plan["official"]["changed"]:
        updates["OFFICIAL_REF"] = plan["official"]["latest"]
    if plan["lkiuyu"]["changed"]:
        updates["LKIUYU_REF"] = plan["lkiuyu"]["latest"]
    if updates:
        update_kv(upstreams, updates)
        print("[apply] 更新 config/upstreams.conf:", ", ".join(f"{k}={v[:12]}" for k, v in updates.items()))

    if plan["overlay"]["changed"]:
        update_kv(workspace / "config/overlay.conf", {"OVERLAY_REF": plan["overlay"]["latest"]})
        sync_overlay(workspace, plan["overlay"]["repo"], plan["overlay"]["latest"], archive_path=archive_path)
        print("[apply] 更新 config/overlay.conf: OVERLAY_REF=" + plan["overlay"]["latest"][:12])

    update_kernels(workspace / "config/kernels.json", plan)
    changed_kernels = [s for s in ("7.4", "6.18", "6.12") if plan.get("kernels", {}).get(s, {}).get("changed")]
    if changed_kernels:
        print("[apply] 更新 config/kernels.json:", ", ".join(changed_kernels))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workspace", default=".")
    ap.add_argument("--plan", default="build/updates/plan.json")
    ap.add_argument("--archive", help="测试用：本地覆盖层归档 tar.gz（不联网下载）")
    args = ap.parse_args()
    ws = Path(args.workspace).resolve()
    plan = json.loads((ws / args.plan).read_text(encoding="utf-8"))
    if not plan.get("has_updates"):
        print("[apply] 没有需要应用的更新")
        return 0
    try:
        apply_plan(ws, plan, archive_path=Path(args.archive) if args.archive else None)
    except Exception as exc:
        print(f"::error::应用更新失败: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
