#!/usr/bin/env python3
"""Check upstream repositories, kernel.org and overlay source for updates.

Writes a JSON plan and a Markdown summary. Read-only: never modifies the repo.
Exit code 0 even when updates exist; use the generated env file (HAS_UPDATES).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

SUMS_URL = "https://cdn.kernel.org/pub/linux/kernel/v7.x/sha256sums.asc"
TARBALL_RE = re.compile(r"^linux-(7\.[34](?:\.[0-9]+)?)\.tar\.xz$")


def read_kv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("\"'")
    return values


def update_kv(path: Path, updates: dict[str, str]) -> None:
    """Replace KEY=value lines in place, preserving comments and order."""
    lines = path.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    for line in lines:
        m = re.match(r"^(\s*)([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
        if m and m.group(2) in updates:
            out.append(f"{m.group(1)}{m.group(2)}={updates[m.group(2)]}")
        else:
            out.append(line)
    path.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")


def fetch_text(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "msm8916-firmware-builder/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def git_ls_remote(repo: str, ref: str) -> str:
    res = subprocess.run(
        ["git", "ls-remote", repo, ref],
        capture_output=True, text=True, timeout=60,
    )
    if res.returncode != 0:
        raise RuntimeError(f"git ls-remote {repo} {ref} 失败: {res.stderr.strip()}")
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == ref:
            return parts[0]
    raise RuntimeError(f"{repo} 中找不到引用 {ref}")


def parse_sums(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            m = TARBALL_RE.match(parts[1])
            if m:
                result[m.group(1)] = parts[0]
    return result


def latest_74(sums: dict[str, str]) -> tuple[str, str] | None:
    candidates = [v for v in sums if v == "7.4" or v.startswith("7.4.")]
    if not candidates:
        return None
    best = max(candidates, key=lambda v: tuple(int(x) for x in v.split(".")))
    return best, sums[best]


def parse_kernel_meta(text: str, series: str) -> tuple[str, str]:
    """Parse LINUX_VERSION-x.y / LINUX_KERNEL_HASH-x.y.z from target/linux/generic/kernel-*."""
    version = None
    for line in text.splitlines():
        m = re.match(rf"^LINUX_VERSION-{re.escape(series)}\s*=\s*(.*)$", line)
        if m:
            sub = m.group(1).strip()
            version = series + (sub if sub.startswith(".") else (("." + sub) if sub else ""))
            break
    if not version:
        raise ValueError(f"kernel-{series} 中找不到 LINUX_VERSION-{series}")
    sha = None
    for line in text.splitlines():
        m = re.match(rf"^LINUX_KERNEL_HASH-{re.escape(version)}\s*=\s*([0-9a-f]{{64}})\s*$", line)
        if m:
            sha = m.group(1)
            break
    if not sha:
        raise ValueError(f"kernel-{series} 中找不到 {version} 的 LINUX_KERNEL_HASH")
    return version, sha


def build_plan(current: dict, official_latest: str, lkiuyu_latest: str, overlay_latest: str,
               k74: tuple[str, str], k618: tuple[str, str], k612: tuple[str, str]) -> dict:
    official = {
        "repo": current["OFFICIAL_REPO"], "ref": "refs/heads/master",
        "current": current["OFFICIAL_REF"], "latest": official_latest,
        "changed": official_latest != current["OFFICIAL_REF"],
    }
    lkiuyu = {
        "repo": current["LKIUYU_REPO"], "ref": "refs/heads/master",
        "current": current["LKIUYU_REF"], "latest": lkiuyu_latest,
        "changed": lkiuyu_latest != current["LKIUYU_REF"],
    }
    overlay = {
        "repo": current["OVERLAY_REPO"], "ref": f"refs/heads/{current.get('OVERLAY_BRANCH', 'main')}",
        "current": current["OVERLAY_REF"], "latest": overlay_latest,
        "changed": overlay_latest != current["OVERLAY_REF"],
    }
    kernels = {}
    for series, (latest_version, latest_sha) in (("7.4", k74), ("6.18", k618), ("6.12", k612)):
        cur = current["KERNELS"].get(series, {})
        kernels[series] = {
            "current": cur.get("version", ""),
            "current_sha256": cur.get("sha256", ""),
            "latest": latest_version,
            "sha256": latest_sha,
            "changed": latest_version != cur.get("version") or latest_sha != cur.get("sha256"),
        }
    has_updates = any(x["changed"] for x in (official, lkiuyu, overlay)) or any(x["changed"] for x in kernels.values())
    return {
        "generated_at": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
        "official": official,
        "lkiuyu": lkiuyu,
        "overlay": overlay,
        "kernels": kernels,
        "has_updates": has_updates,
    }


def render_summary(plan: dict) -> str:
    def mark(changed: bool) -> str:
        return "🔄 有更新" if changed else "✅ 无变化"

    lines = [
        "## 上游更新检查",
        "",
        "| 项目 | 当前 | 最新 | 状态 |",
        "| --- | --- | --- | --- |",
        f"| ImmortalWrt 官方（7.x） | `{plan['official']['current'][:12]}` | `{plan['official']['latest'][:12]}` | {mark(plan['official']['changed'])} |",
        f"| lkiuyu/immortalwrt（6.x） | `{plan['lkiuyu']['current'][:12]}` | `{plan['lkiuyu']['latest'][:12]}` | {mark(plan['lkiuyu']['changed'])} |",
        f"| overlay 来源 xuxin1955/Actions | `{plan['overlay']['current'][:12]}` | `{plan['overlay']['latest'][:12]}` | {mark(plan['overlay']['changed'])} |",
    ]
    for series in ("7.4", "6.18", "6.12"):
        k = plan["kernels"][series]
        lines.append(f"| Linux {series} | `{k['current']}` | `{k['latest']}` | {mark(k['changed'])} |")
    lines += [
        "",
        f"- 检查时间：{plan['generated_at']}",
        "- `7.3.11` 为实机验收锁定版本，不自动升级；如需升级请在验证后手动修改 `config/kernels.json` 与 workflow 选项。",
        "- feeds（packages / luci / openstick 等）在编译时拉取分支最新，不在此锁定；维护验证会实际拉取并做 defconfig 校验。",
    ]
    if not plan["has_updates"]:
        lines += ["", "**本次没有需要更新的锁定项。**"]
    return "\n".join(lines) + "\n"


def run_check(workspace: Path, sums_url: str = SUMS_URL, fetch_text_fn=fetch_text, ls_remote_fn=git_ls_remote) -> dict:
    current = read_kv(workspace / "config/upstreams.conf")
    overlay_conf = read_kv(workspace / "config/overlay.conf")
    current.update(overlay_conf)
    kernels = json.loads((workspace / "config/kernels.json").read_text(encoding="utf-8"))
    current["KERNELS"] = kernels

    official_latest = ls_remote_fn(current["OFFICIAL_REPO"], "refs/heads/master")
    lkiuyu_latest = ls_remote_fn(current["LKIUYU_REPO"], "refs/heads/master")
    overlay_latest = ls_remote_fn(current["OVERLAY_REPO"], f"refs/heads/{current.get('OVERLAY_BRANCH', 'main')}")

    sums = parse_sums(fetch_text_fn(sums_url))
    k74 = latest_74(sums)
    if not k74:
        raise RuntimeError("kernel.org 清单中没有 7.4.x 版本")

    raw_base = current["LKIUYU_REPO"].replace(".git", "")
    if not raw_base.startswith("http"):
        raise RuntimeError("LKIUYU_REPO 不是 HTTP(S) 地址，无法读取内核元数据")
    k618 = parse_kernel_meta(fetch_text_fn(f"{raw_base}/raw/{lkiuyu_latest}/target/linux/generic/kernel-6.18"), "6.18")
    k612 = parse_kernel_meta(fetch_text_fn(f"{raw_base}/raw/{lkiuyu_latest}/target/linux/generic/kernel-6.12"), "6.12")
    return build_plan(current, official_latest, lkiuyu_latest, overlay_latest, k74, k618, k612)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workspace", default=".")
    ap.add_argument("--plan", default="build/updates/plan.json")
    ap.add_argument("--summary", default="build/updates/summary.md")
    ap.add_argument("--env-out", default="build/updates/updates.env")
    args = ap.parse_args()
    ws = Path(args.workspace).resolve()
    try:
        plan = run_check(ws)
    except Exception as exc:
        print(f"::error::检查上游更新失败: {exc}", file=sys.stderr)
        return 1
    plan_path = ws / args.plan
    summary_path = ws / args.summary
    env_path = ws / args.env_out
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    summary = render_summary(plan)
    summary_path.write_text(summary, encoding="utf-8", newline="\n")
    count = sum(1 for k in ("official", "lkiuyu", "overlay") if plan[k]["changed"]) + sum(
        1 for k in plan["kernels"].values() if k["changed"]
    )
    env_path.write_text(
        f"HAS_UPDATES={'true' if plan['has_updates'] else 'false'}\nUPDATE_COUNT={count}\n",
        encoding="utf-8", newline="\n",
    )
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
