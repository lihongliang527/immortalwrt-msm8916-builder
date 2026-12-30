#!/usr/bin/env bash
# Clone the selected upstream, apply the msm89xx overlay (7.x only), pin the kernel.
# Required env: KERNEL_SOURCE (official|lkiuyu), KERNEL_OVERLAY (0|1),
#               KERNEL_SERIES, KERNEL_VERSION, KERNEL_SHA256, optional UPSTREAM_REF.
set -euo pipefail

WORKSPACE="${WORKSPACE:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
cd "$WORKSPACE"

die() { echo "::error::$*" >&2; exit 1; }
: "${KERNEL_SOURCE:?}" "${KERNEL_OVERLAY:?}" "${KERNEL_SERIES:?}" "${KERNEL_VERSION:?}" "${KERNEL_SHA256:?}"

# shellcheck disable=SC1091
set -a
. "$WORKSPACE/config/upstreams.conf"
set +a

case "$KERNEL_SOURCE" in
  official)
    repo="$OFFICIAL_REPO"
    ref="${UPSTREAM_REF:-$OFFICIAL_REF}"
    ;;
  lkiuyu)
    repo="$LKIUYU_REPO"
    ref="${UPSTREAM_REF:-$LKIUYU_REF}"
    ;;
  *)
    die "未知 KERNEL_SOURCE=$KERNEL_SOURCE"
    ;;
esac

echo "[source] 仓库: $repo"
echo "[source] 目标提交: $ref"
rm -rf openwrt
git clone --depth 1 --branch master "$repo" openwrt
cd openwrt
current="$(git rev-parse HEAD)"
if [ "$current" != "$ref" ]; then
  echo "[source] 拉取指定提交/引用 $ref"
  git fetch --depth 1 origin "$ref"
  git checkout --detach FETCH_HEAD
fi
commit="$(git rev-parse HEAD)"
echo "[source] 实际提交: $commit ($(git log -1 --format='%ci %s'))"

mkdir -p "$WORKSPACE/build/meta"
cat > "$WORKSPACE/build/meta/source.env" <<EOF
UPSTREAM_REPO=$repo
UPSTREAM_REF=$ref
UPSTREAM_COMMIT=$commit
EOF

if [ "$KERNEL_OVERLAY" = "1" ]; then
  echo "[source] 应用 overlay/msm89xx（target / package / toolchain）"
  [ -d "$WORKSPACE/overlay/msm89xx/target/linux/msm89xx" ] || die "overlay/msm89xx 缺少 msm89xx target"
  cp -a "$WORKSPACE/overlay/msm89xx/target/." target/
  cp -a "$WORKSPACE/overlay/msm89xx/package/." package/
  cp -a "$WORKSPACE/overlay/msm89xx/toolchain/." toolchain/
  cp "$WORKSPACE/scripts/filter-kconfig-builtin-y.py" scripts/filter-kconfig-builtin-y.py
  chmod +x scripts/filter-kconfig-builtin-y.py
  # Windows 检出可能带入 CRLF，统一规范为 LF（特别是 preinit 与补丁文件）
  python3 "$WORKSPACE/scripts/normalize-crlf.py" \
    target/linux/msm89xx target/linux/generic \
    package/kernel/linux package/kernel/mac80211 package/base-files \
    toolchain scripts/filter-kconfig-builtin-y.py
  # 即使源码以 zip 方式分发丢失了可执行位，也保证启动/preinit 脚本可执行
  chmod 755 target/linux/msm89xx/base-files/lib/preinit/* \
    target/linux/msm89xx/base-files/lib/upgrade/platform.sh \
    package/base-files/files/etc/rc.button/power 2>/dev/null || true
fi

if [ "$KERNEL_SOURCE" = "lkiuyu" ] && [ -d "$WORKSPACE/overlay/msm89xx-6x/package" ]; then
  # 6.x 的 lkiuyu 源码树早于官方将 libffi 迁入 base 的提交，而当前 packages feed 的
  # glib2 等包仍依赖 libffi；补充官方 libffi 包定义，避免依赖缺失。
  echo "[source] 应用 overlay/msm89xx-6x 兼容包"
  cp -a "$WORKSPACE/overlay/msm89xx-6x/package/." package/
  python3 "$WORKSPACE/scripts/normalize-crlf.py" package/libs/libffi
fi

# Pin KERNEL_PATCHVER and kernel version/hash metadata.
target_mk="target/linux/msm89xx/Makefile"
[ -f "$target_mk" ] || die "找不到 $target_mk"
sed -i -E "s/^KERNEL_PATCHVER:=.*/KERNEL_PATCHVER:=${KERNEL_SERIES}/" "$target_mk"
grep -q "^KERNEL_PATCHVER:=${KERNEL_SERIES}$" "$target_mk" || die "写入 KERNEL_PATCHVER 失败"
[ -d "target/linux/msm89xx/patches-${KERNEL_SERIES}" ] || die "缺少 target/linux/msm89xx/patches-${KERNEL_SERIES}"
[ -f "target/linux/generic/config-${KERNEL_SERIES}" ] || die "缺少 target/linux/generic/config-${KERNEL_SERIES}"
[ -d "target/linux/generic/hack-${KERNEL_SERIES}" ] || die "缺少 target/linux/generic/hack-${KERNEL_SERIES}"
# 7.x overlay 只提供 hack-7.x；generic 的 backport/pending 对 7.x 不是必需目录。
for d in "backport-${KERNEL_SERIES}" "pending-${KERNEL_SERIES}"; do
  [ -d "target/linux/generic/$d" ] || echo "[source] 提示: target/linux/generic/$d 不存在，跳过该组 generic 补丁"
done

kvf="target/linux/generic/kernel-${KERNEL_SERIES}"
if [ "$KERNEL_VERSION" = "$KERNEL_SERIES" ]; then
  printf 'LINUX_VERSION-%s = \nLINUX_KERNEL_HASH-%s = %s\n' \
    "$KERNEL_SERIES" "$KERNEL_VERSION" "$KERNEL_SHA256" > "$kvf"
else
  case "$KERNEL_VERSION" in
    "${KERNEL_SERIES}."*) ;;
    *) die "KERNEL_VERSION=$KERNEL_VERSION 不属于分支 $KERNEL_SERIES" ;;
  esac
  sublevel="${KERNEL_VERSION#"${KERNEL_SERIES}".}"
  printf 'LINUX_VERSION-%s = .%s\nLINUX_KERNEL_HASH-%s = %s\n' \
    "$KERNEL_SERIES" "$sublevel" "$KERNEL_VERSION" "$KERNEL_SHA256" > "$kvf"
fi
echo "[source] 内核锁定: $(grep '^KERNEL_PATCHVER' "$target_mk")"
cat "$kvf"
echo "[source] 准备完成"
