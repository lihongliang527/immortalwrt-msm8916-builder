#!/usr/bin/env bash
# Stage 2: apply kernel/package patches, base-system tweaks and the first-boot overlay.
set -euo pipefail

WORKSPACE="${WORKSPACE:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
cd "$WORKSPACE/openwrt"
: "${KERNEL_SOURCE:?}"

apply_patch() {
  local file="$1"
  [ -f "$file" ] || { echo "::error::补丁不存在: $file" >&2; exit 1; }
  echo "[part2] patch $(basename "$file")"
  patch -p1 --forward --batch --no-backup-if-mismatch < "$file"
}

if [ "$KERNEL_SOURCE" = "official" ]; then
  # 7.3 / 7.4：来自 overlay 的核心兼容补丁（已在 jz02v10 + 7.3.11 上验证）
  apply_patch "$WORKSPACE/overlay/msm89xx/patches/001-libnftnl-no-error-incompatible-pointer-types.patch"
  apply_patch "$WORKSPACE/overlay/msm89xx/patches/002-image-mk-remove-graph-child-address.patch"
  apply_patch "$WORKSPACE/overlay/msm89xx/patches/008-mac80211-ath-add-wcn36xx-support.patch"
  apply_patch "$WORKSPACE/overlay/msm89xx/patches/009-mac80211-add-crypto-arc4-dependency.patch"
  # 目标配置中显式 =y 的内核选项保持内建（USB / gadget / F2FS，无 initramfs 场景必需）
  apply_patch "$WORKSPACE/scripts/patch-target-builtin-y.patch"
  [ -x scripts/filter-kconfig-builtin-y.py ] || chmod +x scripts/filter-kconfig-builtin-y.py
fi

# ---- 基础系统默认值（运行时仍由 99-custom-init 再次写入，双保险）----
LAN_IP="${INIT_LAN_IP:-192.168.10.1}"
if [ -f package/base-files/files/bin/config_generate ]; then
  sed -i "s/192\.168\.1\.1/${LAN_IP}/g" package/base-files/files/bin/config_generate
fi

if [ -f feeds/luci/themes/luci-theme-argon/root/etc/config/argon ]; then
  sed -i "s/option online_wallpaper 'none'/option online_wallpaper 'bing'/" \
    feeds/luci/themes/luci-theme-argon/root/etc/config/argon
fi

if [ -f package/network/services/dropbear/files/dropbear.config ]; then
  sed -i '/option DirectInterface/d' package/network/services/dropbear/files/dropbear.config || true
fi

if [ -f package/base-files/files/etc/board.d/99-default_network ]; then
  sed -i "s/ucidef_set_interface_lan 'eth0'/ucidef_set_interface_lan 'br-lan'/" \
    package/base-files/files/etc/board.d/99-default_network || true
fi

if [ -f package/network/services/uhttpd/files/uhttpd.config ]; then
  sed -i 's/^\(\s*option script_timeout\s*\)[0-9]*/\1300/' package/network/services/uhttpd/files/uhttpd.config || true
  sed -i 's/^\(\s*option network_timeout\s*\)[0-9]*/\1120/' package/network/services/uhttpd/files/uhttpd.config || true
fi

# ---- 文件覆盖层：静态 files/ + 由 config/system.conf 生成的初始化脚本 ----
[ -d "$WORKSPACE/build/generated-files/etc/uci-defaults" ] || {
  echo "::error::缺少 build/generated-files，请先运行 scripts/render_init.py" >&2
  exit 1
}
rm -rf files
mkdir -p files
cp -a "$WORKSPACE/files/." files/
cp -a "$WORKSPACE/build/generated-files/." files/
find files -type f \( -path '*/etc/uci-defaults/*' -o -path '*/etc/hotplug.d/*' -o -path '*/etc/init.d/*' \) -exec chmod 755 {} +
python3 "$WORKSPACE/scripts/normalize-crlf.py" files

echo "[part2] 完成：补丁、基础系统调整与 files 覆盖层已就绪"
