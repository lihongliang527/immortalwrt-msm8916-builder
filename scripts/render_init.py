#!/usr/bin/env python3
"""Render first-boot init scripts from config/system.conf.

Outputs:
  <out>/etc/uci-defaults/99-custom-init
  <out>/etc/hotplug.d/ieee80211/20-custom-wifi

The generated scripts are POSIX sh and run on the device, not on the build host.
No secret is printed to stdout; only non-secret summary fields are shown.
"""
from __future__ import annotations

import argparse
import ipaddress
import os
import re
import shlex
import sys
from pathlib import Path

REQUIRED_KEYS = (
    "HOSTNAME",
    "LAN_IP",
    "LAN_NETMASK",
    "ROOT_PASSWORD",
    "WIFI_COUNTRY",
    "WIFI_SSID",
    "WIFI_PASSWORD",
    "WIFI_CHANNEL",
    "WIFI_HTMODE",
    "DNS_SERVERS",
    "ZONENAME",
    "TIMEZONE",
    "LUCI_LANG",
)


class ConfigError(ValueError):
    pass


def shq(value: str) -> str:
    """Single-quote a value for POSIX sh."""
    return "'" + value.replace("'", "'\\''") + "'"


def parse_system_conf(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            tokens = shlex.split(stripped, comments=True, posix=True)
        except ValueError as exc:
            raise ConfigError(f"{path}:{lineno}: 无法解析: {exc}") from exc
        if len(tokens) != 1 or "=" not in tokens[0]:
            raise ConfigError(f"{path}:{lineno}: 需要 KEY=\"value\" 格式")
        key, value = tokens[0].split("=", 1)
        key = key.strip()
        if key not in REQUIRED_KEYS:
            raise ConfigError(f"{path}:{lineno}: 未知配置项 {key}")
        if key in values:
            raise ConfigError(f"{path}:{lineno}: 重复配置项 {key}")
        values[key] = value
    missing = [k for k in REQUIRED_KEYS if k not in values]
    if missing:
        raise ConfigError(f"{path}: 缺少配置项: {', '.join(missing)}")
    return values


def _apply_password_overrides(cfg: dict[str, str]) -> list[str]:
    notes: list[str] = []
    for key, env_name in (
        ("ROOT_PASSWORD", "INIT_ROOT_PASSWORD"),
        ("WIFI_PASSWORD", "INIT_WIFI_PASSWORD"),
    ):
        override = os.environ.get(env_name, "")
        if override:
            cfg[key] = override
            notes.append(f"{key} 来自环境变量 {env_name}")
    return notes


def _dhcp_pool(lan_ip: str, netmask: str) -> tuple[int, int]:
    """Pick a DHCP pool inside the LAN subnet that does not contain the router IP."""
    net = ipaddress.IPv4Network(f"{lan_ip}/{netmask}", strict=False)
    ip_int = int(ipaddress.IPv4Address(lan_ip))
    offset = ip_int - int(net.network_address)
    size = net.num_addresses
    for start, limit in ((100, 150), (10, 90), (2, 50)):
        if start + limit - 1 > size - 2:
            continue
        if start <= offset <= start + limit - 1:
            continue
        return start, limit
    # Very small subnet fallback: single-address pool if any is free.
    for candidate in range(2, size - 1):
        if candidate != offset:
            return candidate, 1
    raise ConfigError(f"LAN 子网 {net} 没有可用的 DHCP 地址池")


def validate(cfg: dict[str, str]) -> tuple[dict[str, str], list[str], tuple[int, int]]:
    warnings: list[str] = []
    hostname = cfg["HOSTNAME"]
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", hostname):
        raise ConfigError("HOSTNAME 只能包含字母、数字和连字符，长度 1-63")

    try:
        lan = ipaddress.ip_address(cfg["LAN_IP"])
    except ValueError as exc:
        raise ConfigError(f"LAN_IP 不是合法 IP: {cfg['LAN_IP']}") from exc
    if lan.version != 4 or lan.is_loopback or lan.is_link_local or lan.is_multicast or lan.is_unspecified:
        raise ConfigError(f"LAN_IP 必须是可用的 IPv4 内网地址: {cfg['LAN_IP']}")
    try:
        mask = ipaddress.ip_address(cfg["LAN_NETMASK"])
    except ValueError as exc:
        raise ConfigError(f"LAN_NETMASK 不是合法掩码: {cfg['LAN_NETMASK']}") from exc
    if mask.version != 4:
        raise ConfigError("LAN_NETMASK 必须是 IPv4 掩码")
    try:
        net = ipaddress.IPv4Network(f"{lan}/{mask}", strict=False)
    except ValueError as exc:
        raise ConfigError(f"LAN_IP / LAN_NETMASK 组合非法: {exc}") from exc
    if net.prefixlen > 30:
        raise ConfigError("LAN 子网至少需要 /30")
    if net.prefixlen < 24:
        raise ConfigError("LAN 子网请使用 /24 或更长前缀（/25-/30），避免 DHCP 池过大")
    if lan in (net.network_address, net.broadcast_address):
        raise ConfigError("LAN_IP 不能是网络地址或广播地址")
    dhcp_pool = _dhcp_pool(str(lan), str(mask))

    root_pw = cfg["ROOT_PASSWORD"]
    if not (8 <= len(root_pw) <= 128):
        raise ConfigError("ROOT_PASSWORD 长度需为 8-128 个字符")
    if any(ord(c) < 32 for c in root_pw):
        raise ConfigError("ROOT_PASSWORD 不能包含控制字符或换行")
    if root_pw.startswith("ChangeMe"):
        warnings.append("ROOT_PASSWORD 仍为演示占位值，请修改 config/system.conf 或设置 Secret ROOT_PASSWORD")

    ssid = cfg["WIFI_SSID"]
    if not (1 <= len(ssid.encode("utf-8")) <= 32):
        raise ConfigError("WIFI_SSID 的 UTF-8 字节长度需为 1-32")
    if any(ord(c) < 32 for c in ssid):
        raise ConfigError("WIFI_SSID 不能包含控制字符或换行")

    wifi_pw = cfg["WIFI_PASSWORD"]
    if not (8 <= len(wifi_pw) <= 63):
        raise ConfigError("WIFI_PASSWORD 长度需为 8-63（WPA2-PSK）")
    if any(not (32 <= ord(c) <= 126) for c in wifi_pw):
        raise ConfigError("WIFI_PASSWORD 只能使用可打印 ASCII 字符（不含换行）")
    if wifi_pw.startswith("ChangeMe"):
        warnings.append("WIFI_PASSWORD 仍为演示占位值，请修改 config/system.conf 或设置 Secret WIFI_PASSWORD")

    country = cfg["WIFI_COUNTRY"]
    if not re.fullmatch(r"[A-Z]{2}", country):
        raise ConfigError("WIFI_COUNTRY 需为两位大写国家/地区代码，例如 CN")
    try:
        channel = int(cfg["WIFI_CHANNEL"])
    except ValueError as exc:
        raise ConfigError("WIFI_CHANNEL 必须是整数") from exc
    max_channel = 13 if country == "CN" else 14
    if not (1 <= channel <= max_channel):
        raise ConfigError(f"WIFI_CHANNEL 需在 1-{max_channel} 之间（2.4 GHz，国家/地区 {country}）")
    htmode = cfg["WIFI_HTMODE"].upper()
    if htmode not in ("HT20", "HT40"):
        raise ConfigError("WIFI_HTMODE 只能是 HT20 或 HT40")
    if htmode == "HT40" and channel < 5:
        warnings.append("HT40 在 2.4 GHz 低信道（1-4）通常无法稳定工作，建议使用信道 5-13 或 HT20")
    cfg["WIFI_HTMODE"] = htmode

    servers: list[str] = []
    for token in re.split(r"[\s,]+", cfg["DNS_SERVERS"].strip()):
        if not token:
            continue
        try:
            addr = ipaddress.ip_address(token)
        except ValueError as exc:
            raise ConfigError(f"DNS_SERVERS 包含非法地址: {token}") from exc
        if str(addr) not in servers:
            servers.append(str(addr))
    if not (1 <= len(servers) <= 8):
        raise ConfigError("DNS_SERVERS 需要 1-8 个合法 IPv4/IPv6 地址")
    cfg["DNS_SERVERS"] = " ".join(servers)

    if not re.fullmatch(r"[A-Za-z_]+(?:/[A-Za-z0-9_+-]+)*", cfg["ZONENAME"]):
        raise ConfigError("ZONENAME 格式非法，例如 Asia/Shanghai")
    if not re.fullmatch(r"[A-Za-z]{2,5}-?[0-9]{1,2}(?::[0-9]{2})?", cfg["TIMEZONE"]):
        raise ConfigError("TIMEZONE 格式非法，例如 CST-8")
    if cfg["LUCI_LANG"] not in ("zh_cn", "en"):
        raise ConfigError("LUCI_LANG 只能是 zh_cn 或 en")

    return cfg, warnings, dhcp_pool


def render_init_script(cfg: dict[str, str], dhcp_pool: tuple[int, int]) -> str:
    q = shq
    pw = q(cfg["ROOT_PASSWORD"])
    dns_lines = "\n".join(
        f"uci add_list dhcp.@dnsmasq[0].server={q(server)}" for server in cfg["DNS_SERVERS"].split()
    )
    return f"""#!/bin/sh
# Generated by scripts/render_init.py from config/system.conf -- do not edit on device.
# Executed once by /etc/init.d/boot via uci-defaults, then removed automatically.

# 系统标识与时区
uci set system.@system[0].hostname={q(cfg['HOSTNAME'])}
uci set system.@system[0].zonename={q(cfg['ZONENAME'])}
uci set system.@system[0].timezone={q(cfg['TIMEZONE'])}

# 后台登录密码（root，同时用于 LuCI 与 SSH）
printf '%s\\n%s\\n' {pw} {pw} | passwd root >/dev/null 2>&1 || true

# LuCI 语言与 7Dollar 主题
uci set luci.main.lang={q(cfg['LUCI_LANG'])}
if [ -d /www/luci-static/7dollar ]; then
  uci set luci.main.mediaurlbase='/luci-static/7dollar'
  uci -q set luci.themes.7Dollar='/luci-static/7dollar'
fi

# Web 后台管理地址（LAN）与 DHCP 地址池
uci set network.lan.proto='static'
uci set network.lan.ipaddr={q(cfg['LAN_IP'])}
uci set network.lan.netmask={q(cfg['LAN_NETMASK'])}
uci set dhcp.lan.ignore='0'
uci set dhcp.lan.start={q(str(dhcp_pool[0]))}
uci set dhcp.lan.limit={q(str(dhcp_pool[1]))}

# DNS：禁用上游自动 DNS，只使用 config/system.conf 指定的服务器
uci -q delete dhcp.@dnsmasq[0].server
{dns_lines}
uci set dhcp.@dnsmasq[0].noresolv='1'

# UPnP（仅当固件包含 upnpd 配置时）
if uci -q get upnpd.config >/dev/null 2>&1; then
  uci set upnpd.config.enabled='1'
  uci set upnpd.config.internal_iface='lan'
  uci -q delete upnpd.config.external_iface
  uci set upnpd.config.external_zone='wan'
fi

# wcn36xx 的 radio0 在开机后约 50 秒才注册，Wi-Fi 默认值交给热插拔脚本一次性应用
touch /etc/custom-wifi.pending

uci commit
sync
exit 0
"""


def render_wifi_script(cfg: dict[str, str]) -> str:
    q = shq
    return f"""#!/bin/sh
# Generated by scripts/render_init.py from config/system.conf -- do not edit on device.
# Applies Wi-Fi AP defaults once after wcn36xx/mac80211 registers radio0.
# 10-wifi-detect creates wireless.radio0/default_radio0 first; this script runs after it.

[ "$ACTION" = "add" ] || exit 0
[ -f /etc/custom-wifi.pending ] || exit 0
[ -f /etc/config/wireless ] || exit 0

i=0
while [ "$i" -lt 30 ]; do
  uci -q get wireless.radio0 >/dev/null 2>&1 && break
  sleep 1
  i=$((i + 1))
done
uci -q get wireless.radio0 >/dev/null 2>&1 || exit 0

i=0
while [ "$i" -lt 15 ]; do
  uci -q show wireless | grep -q '=wifi-iface$' && break
  sleep 1
  i=$((i + 1))
done

uci set wireless.radio0.country={q(cfg['WIFI_COUNTRY'])}
uci set wireless.radio0.channel={q(cfg['WIFI_CHANNEL'])}
uci set wireless.radio0.htmode={q(cfg['WIFI_HTMODE'])}
uci set wireless.radio0.disabled='0'

found=0
for sec in $(uci -q show wireless | sed -n 's/^wireless\\.\\([^.]*\\)=wifi-iface$/\\1/p'); do
  [ "$(uci -q get "wireless.$sec.mode")" = "ap" ] || continue
  uci set wireless.$sec.ssid={q(cfg['WIFI_SSID'])}
  uci set wireless.$sec.encryption='psk2'
  uci set wireless.$sec.key={q(cfg['WIFI_PASSWORD'])}
  uci set wireless.$sec.network='lan'
  uci set wireless.$sec.disabled='0'
  found=1
done

if [ "$found" = "0" ]; then
  uci set wireless.default_radio0=wifi-iface
  uci set wireless.default_radio0.device='radio0'
  uci set wireless.default_radio0.mode='ap'
  uci set wireless.default_radio0.ssid={q(cfg['WIFI_SSID'])}
  uci set wireless.default_radio0.encryption='psk2'
  uci set wireless.default_radio0.key={q(cfg['WIFI_PASSWORD'])}
  uci set wireless.default_radio0.network='lan'
  uci set wireless.default_radio0.disabled='0'
fi

uci commit wireless
rm -f /etc/custom-wifi.pending
sync
ubus call network reload >/dev/null 2>&1 || wifi reload >/dev/null 2>&1 || true
exit 0
"""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", default="config/system.conf")
    ap.add_argument("--out", required=True, help="output directory for generated overlay files")
    ap.add_argument("--env-file", help="write non-secret build env vars to this file")
    ap.add_argument("--summary-file", help="write a non-secret init summary to this file")
    args = ap.parse_args()

    try:
        cfg = parse_system_conf(Path(args.config))
        notes = _apply_password_overrides(cfg)
        cfg, warnings, dhcp_pool = validate(cfg)
    except ConfigError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 2

    out = Path(args.out)
    init_path = out / "etc/uci-defaults/99-custom-init"
    wifi_path = out / "etc/hotplug.d/ieee80211/20-custom-wifi"
    init_path.parent.mkdir(parents=True, exist_ok=True)
    wifi_path.parent.mkdir(parents=True, exist_ok=True)
    init_path.write_text(render_init_script(cfg, dhcp_pool), encoding="utf-8", newline="\n")
    wifi_path.write_text(render_wifi_script(cfg), encoding="utf-8", newline="\n")
    init_path.chmod(0o755)
    wifi_path.chmod(0o755)

    # Written for $GITHUB_ENV, so values must be raw (not shell-quoted).
    env_lines = [
        f"INIT_HOSTNAME={cfg['HOSTNAME']}",
        f"INIT_LAN_IP={cfg['LAN_IP']}",
        f"INIT_LAN_NETMASK={cfg['LAN_NETMASK']}",
        f"INIT_WIFI_SSID={cfg['WIFI_SSID']}",
        f"INIT_WIFI_COUNTRY={cfg['WIFI_COUNTRY']}",
        f"INIT_WIFI_CHANNEL={cfg['WIFI_CHANNEL']}",
        f"INIT_WIFI_HTMODE={cfg['WIFI_HTMODE']}",
        f"INIT_DNS_SERVERS={cfg['DNS_SERVERS']}",
    ]
    if args.env_file:
        Path(args.env_file).parent.mkdir(parents=True, exist_ok=True)
        Path(args.env_file).write_text("\n".join(env_lines) + "\n", encoding="utf-8", newline="\n")

    summary = "\n".join(
        [
            f"管理地址: http://{cfg['LAN_IP']}/ (netmask {cfg['LAN_NETMASK']})",
            f"主机名: {cfg['HOSTNAME']}",
            f"Wi-Fi: SSID={cfg['WIFI_SSID']} / {cfg['WIFI_COUNTRY']} / 信道 {cfg['WIFI_CHANNEL']} / {cfg['WIFI_HTMODE']} / WPA2-PSK (密码已设置，{len(cfg['WIFI_PASSWORD'])} 位)",
            f"DNS: {cfg['DNS_SERVERS']} (dnsmasq noresolv=1)",
            f"root 密码: 已设置 ({len(cfg['ROOT_PASSWORD'])} 位)",
            f"时区: {cfg['ZONENAME']} / {cfg['TIMEZONE']}",
        ]
    )
    if args.summary_file:
        Path(args.summary_file).parent.mkdir(parents=True, exist_ok=True)
        Path(args.summary_file).write_text(summary + "\n", encoding="utf-8", newline="\n")

    print("初始化配置已生成：")
    print(summary)
    for note in notes:
        print(f"  - {note}")
    for warning in warnings:
        print(f"::warning::{warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
