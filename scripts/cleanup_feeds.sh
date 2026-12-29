#!/usr/bin/env bash
# Remove base-system packages bundled by third-party aggregate feeds (small-package etc.)
# so they do not override the core packages selected by this repository.
set -euo pipefail

WORKSPACE="${WORKSPACE:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
cd "$WORKSPACE/openwrt"

CONFLICTS=(
  base-files dnsmasq firewall4 firewall firewall3 fullconenat libnftnl nftables
  ppp opkg ucl upx vsftpd miniupnpd-iptables wireless-regdb
)

for feed in small smpackage; do
  [ -d "feeds/$feed" ] || continue
  echo "[feeds-cleanup] 清理 feeds/$feed 中与系统冲突的基础包"
  for name in "${CONFLICTS[@]}"; do
    # 支持目录精确匹配与 firewall* / vsftpd* 通配
    for path in feeds/$feed/$name feeds/$feed/${name}*; do
      [ -e "$path" ] || continue
      case "$(basename "$path")" in
        firewall*|vsftpd*|"$name") rm -rf "$path" ;;
      esac
    done
  done
done
echo "[feeds-cleanup] 完成"
