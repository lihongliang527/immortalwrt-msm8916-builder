#!/usr/bin/env bash
# Stage 1: load feed list and install standalone third-party packages (before feeds update).
set -euo pipefail

WORKSPACE="${WORKSPACE:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
cd "$WORKSPACE"
: "${KERNEL_SOURCE:?}"

case "$KERNEL_SOURCE" in
  official) feeds_conf="$WORKSPACE/config/feeds-7x.conf" ;;
  lkiuyu)   feeds_conf="$WORKSPACE/config/feeds-6x.conf" ;;
  *) echo "::error::未知 KERNEL_SOURCE=$KERNEL_SOURCE" >&2; exit 1 ;;
esac

echo "[part1] feeds 配置: $feeds_conf"
cp "$feeds_conf" openwrt/feeds.conf.default
python3 "$WORKSPACE/scripts/normalize-crlf.py" openwrt/feeds.conf.default

# 独立第三方插件（config/plugins.conf）；6.x 额外叠加 config/plugins-6x.conf
plugin_configs=("$WORKSPACE/config/plugins.conf")
if [ "$KERNEL_SOURCE" = "lkiuyu" ] && [ -f "$WORKSPACE/config/plugins-6x.conf" ]; then
  plugin_configs+=("$WORKSPACE/config/plugins-6x.conf")
fi
for plugin_cfg in "${plugin_configs[@]}"; do
  echo "[part1] 独立插件配置: $plugin_cfg"
  python3 "$WORKSPACE/scripts/install_plugins.py" \
    --config "$plugin_cfg" \
    --dest "$WORKSPACE/openwrt/package" \
    --work-dir "$WORKSPACE/build/plugin-src"
done

# 对克隆下来的第三方插件做构建兼容性修补（幂等）
python3 "$WORKSPACE/scripts/patch_plugins.py" --dest "$WORKSPACE/openwrt/package"
