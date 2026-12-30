#!/usr/bin/env bash
# Lightweight validation for the maintenance workflow:
# clone upstream, load feeds, apply patches/overlay, run defconfig + package verify.
# Usage: validate_combo.sh [device] [kernel_preset] [kernel_override]
# Env: VALIDATE_KERNEL=1 also downloads the kernel tarball and runs target/linux/prepare.
set -euo pipefail

WORKSPACE="${WORKSPACE:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
export WORKSPACE
device="${1:-jz02v10}"
preset="${2:-7.3.11}"
override="${3:-}"
log_dir="$WORKSPACE/build/validation/${preset//./_}-${device}"
mkdir -p "$log_dir"

on_exit() {
  local rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "::error::validate_combo 失败: device=$device preset=$preset rc=$rc"
    for f in "$log_dir"/*.log; do
      [ -f "$f" ] || continue
      echo "----- tail: $f -----"
      tail -n 25 "$f" || true
    done
  fi
}
trap on_exit EXIT

echo "[validate] device=$device preset=$preset override=${override:-<none>}"

rm -rf "$WORKSPACE/build/generated-files" "$WORKSPACE/openwrt"
python3 "$WORKSPACE/scripts/resolve_kernel.py" --preset "$preset" --override "$override" \
  --presets "$WORKSPACE/config/kernels.json" --out "$log_dir/kernel.env" > "$log_dir/resolve.log"
set -a
# shellcheck disable=SC1091
. "$log_dir/kernel.env"
set +a

python3 "$WORKSPACE/scripts/render_init.py" --config "$WORKSPACE/config/system.conf" \
  --out "$WORKSPACE/build/generated-files" --env-file "$log_dir/init.env" \
  --summary-file "$log_dir/init-summary.txt" > "$log_dir/render.log"
INIT_LAN_IP="$(sed -n 's/^INIT_LAN_IP=//p' "$log_dir/init.env" | head -1)"
export INIT_LAN_IP

bash "$WORKSPACE/scripts/prepare_source.sh" > "$log_dir/source.log" 2>&1
bash "$WORKSPACE/scripts/diy-part1.sh" > "$log_dir/part1.log" 2>&1
( cd "$WORKSPACE/openwrt" && ./scripts/feeds update -a ) > "$log_dir/feeds-update.log" 2>&1
bash "$WORKSPACE/scripts/cleanup_feeds.sh" > "$log_dir/feeds-cleanup.log" 2>&1
( cd "$WORKSPACE/openwrt" && ./scripts/feeds install -a -f ) > "$log_dir/feeds-install.log" 2>&1
bash "$WORKSPACE/scripts/diy-part2.sh" > "$log_dir/part2.log" 2>&1

python3 "$WORKSPACE/scripts/configure_build.py" prepare --workspace "$WORKSPACE" \
  --device "$device" --source "$KERNEL_SOURCE" --series "$KERNEL_SERIES" > "$log_dir/configure.log" 2>&1
( cd "$WORKSPACE/openwrt" && make defconfig ) > "$log_dir/defconfig.log" 2>&1
python3 "$WORKSPACE/scripts/resolve_deps.py" --workspace "$WORKSPACE" \
  --series "$KERNEL_SERIES" --run-defconfig > "$log_dir/deps.log" 2>&1
python3 "$WORKSPACE/scripts/configure_build.py" verify --workspace "$WORKSPACE" > "$log_dir/verify.log" 2>&1

if [ "${VALIDATE_KERNEL:-0}" = "1" ]; then
  mkdir -p "$WORKSPACE/openwrt/dl"
  major="${KERNEL_SERIES%%.*}"
  url="https://cdn.kernel.org/pub/linux/kernel/v${major}.x/${KERNEL_TARBALL}"
  if [ ! -s "$WORKSPACE/openwrt/dl/${KERNEL_TARBALL}" ]; then
    curl -fL --retry 3 --retry-delay 3 --connect-timeout 20 --max-time 600 \
      -o "$WORKSPACE/openwrt/dl/${KERNEL_TARBALL}" "$url" > "$log_dir/kernel-download.log" 2>&1
  fi
  echo "${KERNEL_SHA256}  $WORKSPACE/openwrt/dl/${KERNEL_TARBALL}" | sha256sum -c - >> "$log_dir/kernel-download.log" 2>&1
  ( cd "$WORKSPACE/openwrt" && make target/linux/prepare -j"$(nproc)" ) > "$log_dir/kernel-prepare.log" 2>&1
fi

echo "[validate] OK: $device + $preset ${override:+($override)}"
