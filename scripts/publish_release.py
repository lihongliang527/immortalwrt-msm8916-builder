#!/usr/bin/env python3
"""Publish firmware assets into one GitHub Release per device.

All Linux kernel versions of a device share the release tag `msm8916-<device>`.
Each build replaces only its own kernel's assets (matched by
`-openstick-<device>-linux-<version>`) and then recomposes the release notes from
the meta JSON assets currently present, so parallel builds of different kernels
converge to a complete release body.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

USER_AGENT = "immortalwrt-msm8916-builder"
DEFAULT_API_URL = "https://api.github.com"
DEFAULT_UPLOAD_URL = "https://uploads.github.com"


class GitHubError(RuntimeError):
    def __init__(self, status: int, message: str, method: str = "", url: str = ""):
        super().__init__(f"GitHub API {status} {method} {url}: {message}")
        self.status = status
        self.message = message


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def kernel_sort_key(version: str) -> tuple:
    parts = []
    for part in re.split(r"[^0-9]+", version):
        if part.isdigit():
            parts.append(int(part))
        elif part:
            parts.append(part)
    return tuple(parts)


def compose_release_body(device: str, metas: list[dict], assets: list[dict]) -> str:
    """Compose a deterministic release body from per-kernel meta + current assets."""
    metas = sorted(
        [m for m in metas if isinstance(m, dict) and m.get("kernel_version")],
        key=lambda m: kernel_sort_key(str(m.get("kernel_version", ""))),
    )
    asset_names = {a.get("name", "") for a in assets}
    lines: list[str] = [
        f"# ImmortalWrt MSM8916 · `{device}` 固件",
        "",
        "本 Release 按**机型**聚合：同一机型的不同 Linux 内核版本共用本 Release，"
        "固件文件名以 `linux-<内核版本>` 区分。",
        "",
        "> 命名规则：`immortalwrt-<MM.DD.YYYY>-msm89xx-msm8916-openstick-"
        f"{device}-linux-<内核版本>-squashfs-<类型>`",
        "",
    ]
    if not metas:
        lines += ["当前尚无构建元数据。", ""]
    else:
        lines += [
            "## 内核版本一览",
            "",
            "| Linux 内核 | 分支 | 上游来源 | 上游提交 | 构建时间 | 系统内升级包 | 镜像包 |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for meta in metas:
            sysup = meta.get("sysupgrade") or "无（6.x 仅 boot/system）"
            lines.append(
                f"| `{meta.get('kernel_version')}` | `{meta.get('kernel_series', '')}` | "
                f"`{meta.get('kernel_source', '')}` | `{str(meta.get('upstream_commit', 'unknown'))[:12]}` | "
                f"{meta.get('build_time', '')} | `{sysup}` | `{meta.get('flash_zip', '')}` |"
            )
        lines.append("")

        latest = max(metas, key=lambda m: str(m.get("build_time", "")))
        summary = str(latest.get("init_summary", "")).strip()
        lines += [
            "## 初始化配置（编译时写入，首次启动生效，所有内核共用）",
            "",
            "```text",
            summary or "(未提供初始化配置摘要)",
            "```",
            "",
            "> 密码不会写入日志或 Release 说明；请查看你修改后的 `config/system.conf` 或仓库 Secrets。",
            "",
        ]

        for meta in metas:
            prefix = meta.get("prefix", "")
            kernel = meta.get("kernel_version", "")
            pkgs = meta.get("packages", {})
            kernel_assets = sorted(
                (a for a in assets if prefix and str(a.get("name", "")).startswith(prefix)),
                key=lambda a: str(a.get("name", "")),
            )
            lines += [
                f"## Linux {kernel}",
                "",
                f"- 机型：`{device}`（`openstick-{device}`）",
                f"- 内核来源：`{meta.get('kernel_source', '')}`，分支 `{meta.get('kernel_series', '')}`",
                f"- 上游提交：`{meta.get('upstream_commit', 'unknown')}`",
                f"- 构建时间：{meta.get('build_time', '')}",
                "",
                "### 文件",
                "",
                "| 文件 | 大小 |",
                "| --- | --- |",
            ]
            if kernel_assets:
                for asset in kernel_assets:
                    lines.append(
                        f"| `{asset.get('name', '')}` | {human_size(int(asset.get('size') or 0))} |"
                    )
            else:
                lines.append("| (暂无文件) | - |")
            lines += [
                "",
                "### 软件包定制与依赖",
                "",
                f"- 显式新增：{', '.join(f'`{p}`' for p in pkgs.get('explicit_add', [])) or '无'}",
                f"- 自动补齐依赖（{len(pkgs.get('dependencies', []))} 个，其中 kmod {len(pkgs.get('kmods', []))} 个）："
                f"{', '.join(f'`{p}`' for p in pkgs.get('dependencies', [])) or '无'}",
                f"- 内建内核满足：{', '.join(f'`{p}`' for p in pkgs.get('builtin_satisfied', [])) or '无'}",
                f"- 移除：{', '.join(f'`{p}`' for p in pkgs.get('remove', [])) or '无'}",
                "",
            ]

    lines += [
        "## 刷机说明",
        "",
        "1. 已运行 ImmortalWrt/OpenWrt 的设备：下载 `*-squashfs-sysupgrade.bin` 后在设备上执行 `sysupgrade`（不保留配置加 `-n`）。",
        "2. 7.x 首次刷入或需要 EDL/9008：下载 `*-flash-edl.zip`，内含 512 字节对齐的 `boot.img`、`rootfs.img` 与说明。",
        "3. 6.x 分支：下载 `*-flash-images.zip`，内含原始 `boot.img` 与 `system.img`（sparse 格式），按对应 target 的刷机流程使用。",
        "4. 每个内核版本均提供 `*-SHA256SUMS.txt` 校验清单；`*-BUILD-INFO.txt` 记录构建信息与初始化摘要（不含密码）。",
        "",
        "> **刷机前务必先完整备份原厂分区**，尤其是 `fsc`、`fsg`、`modemst1`、`modemst2` 等基带/射频校准分区；不同机型的 GPT 与分区偏移不同，请勿套用其它机型扇区号。",
        "> 本固件基于社区 `msm89xx` target 与第三方 feed，非 ImmortalWrt 官方支持机型；刷机有风险，请自行确认备份与分区布局。",
        "",
    ]
    return "\n".join(lines)


class GitHubClient:
    def __init__(
        self,
        repo: str,
        token: str,
        api_url: str = DEFAULT_API_URL,
        upload_url: str = DEFAULT_UPLOAD_URL,
        timeout: int = 120,
        max_retries: int = 4,
        retry_delay: float = 2.0,
    ):
        self.repo = repo
        self.token = token
        self.api_url = api_url.rstrip("/")
        self.upload_url = upload_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_delay = retry_delay

    def _request(self, method: str, url: str, data: bytes | None = None,
                 headers: dict[str, str] | None = None, expect_json: bool = True):
        base_headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT,
        }
        if headers:
            base_headers.update(headers)
        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            req = urllib.request.Request(url, data=data, method=method, headers=base_headers)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    body = resp.read()
                    if expect_json and body:
                        return json.loads(body.decode("utf-8"))
                    return body
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")
                if exc.code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                    time.sleep(self.retry_delay * attempt)
                    last_exc = GitHubError(exc.code, body[:500], method, url)
                    continue
                raise GitHubError(exc.code, body[:500], method, url) from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                if attempt < self.max_retries:
                    time.sleep(self.retry_delay * attempt)
                    last_exc = exc
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    def get_release_by_tag(self, tag: str) -> dict | None:
        url = f"{self.api_url}/repos/{self.repo}/releases/tags/{urllib.parse.quote(tag)}"
        try:
            return self._request("GET", url)
        except GitHubError as exc:
            if exc.status == 404:
                return None
            raise

    def create_release(self, tag: str, name: str, body: str, target_commitish: str = "") -> dict:
        payload: dict = {"tag_name": tag, "name": name, "body": body, "draft": False, "prerelease": False}
        if target_commitish:
            payload["target_commitish"] = target_commitish
        url = f"{self.api_url}/repos/{self.repo}/releases"
        return self._request("POST", url, data=json.dumps(payload).encode("utf-8"),
                             headers={"Content-Type": "application/json"})

    def update_release(self, release_id: int, body: str | None = None, name: str | None = None) -> dict:
        payload: dict = {}
        if body is not None:
            payload["body"] = body
        if name is not None:
            payload["name"] = name
        url = f"{self.api_url}/repos/{self.repo}/releases/{release_id}"
        return self._request("PATCH", url, data=json.dumps(payload).encode("utf-8"),
                             headers={"Content-Type": "application/json"})

    def list_assets(self, release_id: int) -> list[dict]:
        assets: list[dict] = []
        page = 1
        while True:
            url = (f"{self.api_url}/repos/{self.repo}/releases/{release_id}/assets"
                   f"?per_page=100&page={page}")
            batch = self._request("GET", url)
            if not isinstance(batch, list) or not batch:
                break
            assets.extend(batch)
            if len(batch) < 100:
                break
            page += 1
        return assets

    def delete_asset(self, asset_id: int) -> None:
        url = f"{self.api_url}/repos/{self.repo}/releases/assets/{asset_id}"
        try:
            self._request("DELETE", url, expect_json=False)
        except GitHubError as exc:
            if exc.status != 404:
                raise

    def upload_asset(self, release_id: int, name: str, data: bytes) -> dict:
        query = urllib.parse.urlencode({"name": name})
        url = f"{self.upload_url}/repos/{self.repo}/releases/{release_id}/assets?{query}"
        headers = {"Content-Type": "application/octet-stream", "Content-Length": str(len(data))}
        try:
            return self._request("POST", url, data=data, headers=headers)
        except GitHubError as exc:
            if exc.status != 422:
                raise
            # Asset name raced with another upload: delete the existing one and retry once.
            for asset in self.list_assets(release_id):
                if asset.get("name") == name:
                    self.delete_asset(int(asset["id"]))
            return self._request("POST", url, data=data, headers=headers)

    def download_asset(self, asset_id: int) -> bytes:
        url = f"{self.api_url}/repos/{self.repo}/releases/assets/{asset_id}"
        return self._request("GET", url, headers={"Accept": "application/octet-stream"}, expect_json=False)


def publish(
    client: GitHubClient,
    dist: Path,
    device: str,
    kernel_version: str,
    tag: str,
    name: str,
    target_commitish: str = "",
    log=print,
) -> dict:
    files = sorted(p for p in dist.iterdir() if p.is_file())
    if not files:
        raise RuntimeError(f"{dist} 中没有可发布的文件")

    release = client.get_release_by_tag(tag)
    if release is None:
        try:
            release = client.create_release(tag, name, f"# ImmortalWrt MSM8916 · `{device}` 固件\n", target_commitish)
            log(f"[release] 已创建 Release {tag}")
        except GitHubError as exc:
            if exc.status != 422:
                raise
            release = client.get_release_by_tag(tag)
            if release is None:
                raise
            log(f"[release] Release {tag} 已由其它任务创建，复用")
    release_id = int(release["id"])

    # Replace only this kernel's previous assets (old date / old build), keep other kernels intact.
    marker = f"-openstick-{device}-linux-{kernel_version}"
    for asset in client.list_assets(release_id):
        if marker in str(asset.get("name", "")):
            client.delete_asset(int(asset["id"]))
            log(f"[release] 移除旧文件 {asset.get('name')}")

    for path in files:
        client.upload_asset(release_id, path.name, path.read_bytes())
        log(f"[release] 已上传 {path.name}")

    body_written = ""
    body = ""
    for _ in range(4):
        assets = client.list_assets(release_id)
        metas: list[dict] = []
        for asset in assets:
            if str(asset.get("name", "")).endswith("-meta.json"):
                try:
                    metas.append(json.loads(client.download_asset(int(asset["id"])).decode("utf-8")))
                except Exception as exc:  # noqa: BLE001
                    log(f"::warning::读取元数据 {asset.get('name')} 失败: {exc}")
        body = compose_release_body(device, metas, assets)
        if body == body_written:
            break
        client.update_release(release_id, body=body, name=name)
        body_written = body
    log(f"[release] Release {tag} 已更新，包含内核: {', '.join(sorted({m.get('kernel_version', '') for m in metas}))}")
    return {"id": release_id, "tag": tag, "body": body, "assets": [a.get("name") for a in assets]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dist", required=True)
    ap.add_argument("--device", required=True)
    ap.add_argument("--kernel-version", required=True)
    ap.add_argument("--tag", default="", help="默认 msm8916-<device>")
    ap.add_argument("--name", default="", help="默认 ImmortalWrt MSM8916 · <device>")
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    ap.add_argument("--token", default=os.environ.get("GITHUB_TOKEN", ""))
    ap.add_argument("--api-url", default=os.environ.get("GITHUB_API_URL", DEFAULT_API_URL))
    ap.add_argument("--upload-url", default=os.environ.get("GITHUB_UPLOAD_URL", DEFAULT_UPLOAD_URL))
    ap.add_argument("--target-commitish", default=os.environ.get("GITHUB_SHA", ""))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--body-out", default="", help="dry-run 时把 Release 说明写入该文件")
    args = ap.parse_args()

    dist = Path(args.dist).resolve()
    if not dist.is_dir():
        print(f"::error::dist 目录不存在: {dist}", file=sys.stderr)
        return 2
    tag = args.tag or f"msm8916-{args.device}"
    name = args.name or f"ImmortalWrt MSM8916 · {args.device}"

    if args.dry_run:
        files = sorted(p for p in dist.iterdir() if p.is_file())
        metas = []
        for path in files:
            if path.name.endswith("-meta.json"):
                metas.append(json.loads(path.read_text(encoding="utf-8")))
        assets = [{"name": p.name, "size": p.stat().st_size} for p in files]
        body = compose_release_body(args.device, metas, assets)
        print(f"[release][dry-run] tag={tag} name={name} files={len(files)}")
        print(body)
        if args.body_out:
            Path(args.body_out).write_text(body, encoding="utf-8", newline="\n")
        return 0

    if not args.repo or not args.token:
        print("::error::缺少 GITHUB_REPOSITORY 或 GITHUB_TOKEN", file=sys.stderr)
        return 2
    client = GitHubClient(args.repo, args.token, args.api_url, args.upload_url)
    try:
        result = publish(
            client, dist, args.device, args.kernel_version, tag, name,
            target_commitish=args.target_commitish,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"::error::发布 Release 失败: {exc}", file=sys.stderr)
        return 1
    print(f"[release] 完成: {tag} ({len(result['assets'])} 个附件)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
