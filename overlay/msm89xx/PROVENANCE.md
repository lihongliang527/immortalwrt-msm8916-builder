# overlay/msm89xx 来源与许可说明

本目录用于让**官方 ImmortalWrt master** 在 7.3 / 7.4 内核上获得高通 MSM8916（msm89xx target）支持。

- 来源仓库：<https://github.com/xuxin1955/Actions>
- 来源提交：`88b9e0dc83d01a6410456f2a72f8d9aa596191e3`（2026-12-26）
- 复制范围：`scripts/msm89xx/` 下的 `target/`、`package/`、`toolchain/`、`patches/`
- 处理：仅将行尾统一为 LF，未修改代码逻辑。

其中 `target/linux/msm89xx`、`package/`、`toolchain/` 及补丁文件来自 OpenWrt / ImmortalWrt 社区，遵循 GPL-2.0 等原始许可；`patches/` 内各补丁版权归原作者所有。本项目仅做汇总与固定版本引用，以便云编译可复现。

`scripts/diy-part2.sh` 只应用其中经过 `jz02v10 + Linux 7.3.11` 构建验证的 4 个核心补丁（001 / 002 / 008 / 009），其余补丁保留供高级用户按需启用。

升级该覆盖层时，请同步更新来源提交，并重新验证 7.3 / 7.4 的 `make defconfig` 与实机启动。

## overlay/msm89xx-6x

- 用途：为 6.12 / 6.18（`lkiuyu/immortalwrt` 原生 target）补充上游缺失的基础包定义。
- 当前内容：`package/libs/libffi/Makefile`，取自 [`immortalwrt/immortalwrt`](https://github.com/immortalwrt/immortalwrt) 提交 `b84931d5b1951dbbf320bb0f5d0c0e8dfbba4948`（libffi 3.8.3，Makefile 遵循 GPL-2.0，库本身为 MIT）。
- 原因：lkiuyu 源码树（2026-06）尚未包含 `package/libs/libffi`，而当前 `packages` feed 的 `glib2` 等包声明依赖 `libffi`；缺少该定义会导致 6.x 依赖闭包不完整。
