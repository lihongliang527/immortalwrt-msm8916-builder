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

if [ "$KERNEL_SOURCE" = "lkiuyu" ]; then
  # 6.12 内核头文件缺少 struct xattr_args，而 musl 已提供 __NR_getxattrat/__NR_setxattrat，
  # 当前 packages feed 的 attr 2.6.0 会因此编译失败；补丁按内核版本自动生效（6.13+ 保持原逻辑）。
  attr_pkg="feeds/packages/utils/attr"
  attr_patch="$WORKSPACE/overlay/msm89xx-6x/patches/010-attr-xattrat-older-kernel-headers.patch"
  if [ -f "$attr_pkg/Makefile" ] && grep -q '^PKG_VERSION:=2\.6\.0$' "$attr_pkg/Makefile" && [ -f "$attr_patch" ]; then
    mkdir -p "$attr_pkg/patches"
    if [ ! -f "$attr_pkg/patches/010-attr-xattrat-older-kernel-headers.patch" ]; then
      cp "$attr_patch" "$attr_pkg/patches/"
      echo "[part2] attr 2.6.0: 已添加旧内核头文件 xattrat 兼容补丁"
    fi
  fi

  # acl 2.4.0 内含与 attr 相同的 gnulib xattrat.c，在 6.12 上同样缺少 struct xattr_args。
  acl_pkg="feeds/packages/utils/acl"
  acl_patch="$WORKSPACE/overlay/msm89xx-6x/patches/030-acl-xattrat-older-kernel-headers.patch"
  if [ -f "$acl_pkg/Makefile" ] && grep -q '^PKG_VERSION:=2\.4\.0$' "$acl_pkg/Makefile" && [ -f "$acl_patch" ]; then
    mkdir -p "$acl_pkg/patches"
    if [ ! -f "$acl_pkg/patches/030-acl-xattrat-older-kernel-headers.patch" ]; then
      cp "$acl_patch" "$acl_pkg/patches/"
      echo "[part2] acl 2.4.0: 已添加旧内核头文件 xattrat 兼容补丁"
    fi
  fi

  # 6.18：kmod-nf-ipt 与 kmod-iptables 重复安装 ip_tables.ko / x_tables.ko，opkg 安装阶段会报文件冲突；
  # 让 kmod-iptables 仅保留 KCONFIG 作用，模块仍由 kmod-nf-ipt 提供（6.12 不涉及该分支）。
  if [ "$KERNEL_SERIES" != "6.12" ] && grep -q 'LINUX_DIR)/net/ipv4/netfilter/ip_tables.ko' package/kernel/linux/modules/netfilter.mk; then
    apply_patch "$WORKSPACE/overlay/msm89xx-6x/patches/020-netfilter-drop-duplicate-iptables-files.patch"
  fi
fi

# ---- 基础系统默认值（运行时仍由 99-custom-init 再次写入，双保险）----
LAN_IP="${INIT_LAN_IP:-192.168.10.1}"
if [ -f package/base-files/files/bin/config_generate ]; then
  sed -i "s/192\.168\.1\.1/${LAN_IP}/g" package/base-files/files/bin/config_generate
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
