# ImmortalWrt MSM8916 云编译仓库（高通 410 随身 Wi-Fi）

面向高通 410（MSM8916 / msm89xx）随身 Wi-Fi 设备的 ImmortalWrt 固件云编译项目：Fork 到自己的 GitHub 账号后，在 **Actions** 页面点一次 **Run workflow** 即可在线编译，本地不需要安装 Linux、Docker 或编译环境。

项目结构参考了 [`x7780/immortalwrt-Actios`](https://github.com/x7780/immortalwrt-Actios) 的 `config/` + `diy-part*.sh` + `files/` + Actions 组织方式，并吸收了 `jz02v10 + Linux 7.3.11` 实机验收构建中的关键修复（F2FS/USB 内建、wcn36xx Wi-Fi 首启配置、CRLF 规范化等）。

## 主要特性

- **内核可选**：`7.3.11`（默认）、`7.4`（自动跟随最新 7.4.x）、`6.18`、`6.12`，并支持手动指定 `7.3.x / 7.4.x` 精确版本。
- **软件包可增删**：`config/packages.add` / `packages.remove` 持久化配置，或在手动触发时用 `extra_packages` / `remove_packages` 临时覆盖；新增包会自动解析并补齐其全部依赖（含 kmod、虚拟包与条件依赖），`defconfig` 后校验依赖，编译后再校验固件 manifest，未知包名、缺失依赖或被强依赖的移除项都会直接报错。
- **第三方插件入口**：可在 `config/feeds-7x.conf` / `feeds-6x.conf` 启用第三方 feed（如 small-package、iStore），也可用 `config/plugins.conf` 直接克隆独立插件仓库。
- **首启自动初始化**：编译前由 `config/system.conf` 生成首启脚本，自动设置 **Web 管理地址、root 登录密码、Wi-Fi 名称/密码、DNS、时区、UPnP** 等。
- **4G 与短信/VoLTE**：默认包含 ModemManager、QMI 工具、410 模组初始化脚本与 **SimAdmin**（短信收发、VoLTE、通话、通知转发）；7.x 由 openstick 源提供，6.x 由 `config/plugins-6x.conf` 自动引入，并在 LuCI 服务菜单提供“SimAdmin 短信/VoLTE”入口。
- **产物完整且命名规范**：Actions Artifacts 与 GitHub Release 同时提供固件镜像、EDL/9008 镜像包、构建信息与 SHA256 校验；固件按 `immortalwrt-<MM.DD.YYYY>-msm89xx-msm8916-openstick-<device>-linux-<内核版本>-squashfs-<类型>` 命名；同一机型的所有内核版本聚合在**一个 Release**（标签 `msm8916-<device>`）中。
- **上游自动维护**：`maintenance.yml` 每周检查官方 ImmortalWrt、lkiuyu、覆盖层来源与内核更新；验证通过后自动创建 PR，不直接改 `main`。

## 支持的内核与机型

### 内核预设

| workflow 选项 | 实际版本 | 上游源码 | msm89xx 覆盖层 | 说明 |
| --- | --- | --- | --- | --- |
| `7.3.11`（默认） | Linux 7.3.11 | 官方 `immortalwrt/immortalwrt` | `overlay/msm89xx` | 沿用 jz02v10 实机验收的版本与配置，推荐首次使用 |
| `7.4` | 自动取 kernel.org 最新 7.4.x；离线回退 7.4 | 官方 `immortalwrt/immortalwrt` | `overlay/msm89xx` | 已有 jz02v10 实机测试记录；可用 `kernel_override` 固定具体版本 |
| `6.18` | 6.18.35（锁定） | `lkiuyu/immortalwrt` | 无（原生 target） | 参考仓库同源，opkg 体系；已通过 defconfig 校验 |
| `6.12` | 6.12.93（锁定） | `lkiuyu/immortalwrt` | 无（原生 target） | 参考仓库配置基线；已通过 defconfig 校验 |

> 7.3/7.4 的“官方源码 + 覆盖层”路径与 6.12/6.18 的“lkiuyu 原生 target”路径由脚本自动切换，不需要手动改 workflow。

### 机型（workflow 的 `device` 选项）

当前仅保留并默认使用 **`jz02v10`**，对应 target profile 为 `openstick-jz02v10`（target `msm89xx/msm8916`）。

> 上游 target 与构建脚本仍支持其他 `openstick-*` 机型；如需重新开放选择，可在 `.github/workflows/build.yml` 的 `device.options` 中追加对应机型名。

## 快速开始

1. **Fork** 本仓库到你的 GitHub 账号（或把本目录推送到一个启用了 Actions 的仓库）。
2. 打开仓库的 **Actions** → 左侧选择 **Build ImmortalWrt for MSM8916** → 点击 **Run workflow**。
3. 按下表选择参数，点击绿色 **Run workflow** 开始编译：

| 输入项 | 必填 | 说明 |
| --- | --- | --- |
| `device` | 是 | 机型，默认 `jz02v10` |
| `kernel_version` | 是 | `7.3.11` / `7.4` / `6.18` / `6.12` |
| `kernel_override` | 否 | 精确指定 7.3.x / 7.4.x，例如 `7.4.3`、`7.3.12`；留空按预设 |
| `extra_packages` | 否 | 本次额外追加的包，逗号或空格分隔，例如 `luci-app-ttyd,luci-app-wol`；其依赖与 kmod 会自动补齐 |
| `remove_packages` | 否 | 本次额外移除的包，例如 `luci-app-upnp` |
| `upstream_ref` | 否 | 覆盖上游 commit / branch / tag；留空使用 `config/upstreams.conf` 中的锁定提交 |
| `create_release` | 否 | 是否在编译成功后发布到 GitHub Release（同一机型共用一个 Release），默认开启 |

4. 等待编译完成（通常约 1.5–2 小时，包越多越慢；单任务上限 6 小时）。
5. 在 **Actions → 本次运行页面 → Artifacts** 下载 `immortalwrt-<device>-linux-<kernel>`；若开启了 Release，也可在 **Releases → `msm8916-<device>`** 中按 `linux-<内核版本>` 选择对应文件。

> **并行编译**：并发组按“机型 + 内核”拆分，不同 `device` / `kernel_version` 组合可以同时运行；相同组合仍串行。同一机型的不同内核会并行上传到同一个 Release（`msm8916-<device>`）：发布脚本只替换当前内核的旧文件，并按现有附件重新聚合 Release 说明，不会互相覆盖。实际并发数受 GitHub 套餐的并发 job 上限约束，同时运行多个编译会成倍消耗 Actions 分钟数（公开仓库标准 runner 免费）。

也可以用 GitHub CLI 触发：

```bash
gh workflow run build.yml \
  -f device=jz02v10 \
  -f kernel_version=7.3.11 \
  -f extra_packages="luci-app-ttyd" \
  -f remove_packages=""
```

## 配置修改指南

### 1. 系统初始化：`config/system.conf`

这是管理地址、后台密码、Wi-Fi 与 DNS 的唯一配置入口。修改并提交后重新触发编译即可，无需改动其它文件。

| 配置项 | 示例默认值 | 作用 |
| --- | --- | --- |
| `HOSTNAME` | `ImmortalWrt` | 设备主机名 |
| `LAN_IP` | `192.168.10.1` | **Web 后台与 SSH 管理地址**（LAN 静态 IP） |
| `LAN_NETMASK` | `255.255.255.0` | LAN 子网掩码（支持 /24–/30） |
| `ROOT_PASSWORD` | `ChangeMe_Admin_2026` | **root 后台登录密码**（LuCI 与 SSH 共用，至少 8 位） |
| `WIFI_COUNTRY` | `CN` | Wi-Fi 国家/地区代码（决定可用信道） |
| `WIFI_SSID` | `ImmortalWrt` | **Wi-Fi 热点名称**（UTF-8 1–32 字节） |
| `WIFI_PASSWORD` | `ChangeMe_WiFi_2026` | **Wi-Fi 密码**（WPA2-PSK，8–63 位 ASCII） |
| `WIFI_CHANNEL` | `1` | 2.4 GHz 信道（CN 为 1–13） |
| `WIFI_HTMODE` | `HT20` | `HT20` 或 `HT40` |
| `DNS_SERVERS` | `223.5.5.5 119.29.29.29` | **DNS 服务器**，空格分隔，1–8 个 IPv4/IPv6 |
| `ZONENAME` | `Asia/Shanghai` | 时区名称 |
| `TIMEZONE` | `CST-8` | POSIX 时区字符串 |
| `LUCI_LANG` | `zh_cn` | LuCI 语言（`zh_cn` / `en`） |

**密码的隐私处理（推荐）**

- 仓库内只保留 `ChangeMe_*` 占位值。真实密码建议在仓库 **Settings → Secrets and variables → Actions** 新建 Secret：
  - `ROOT_PASSWORD`：覆盖 `config/system.conf` 中的 root 密码；
  - `WIFI_PASSWORD`：覆盖 Wi-Fi 密码。
- Secret 仅在编译时注入 `scripts/render_init.py`，不会写入日志、`<prefix>-BUILD-INFO.txt` 或 Release 说明。
- **重要**：无论来自文件还是 Secret，密码最终都会写入固件首启脚本（root 密码与 Wi-Fi 密码需要设备离线可用），拿到固件的人理论上可以提取。**公开仓库若使用真实密码，请关闭 `create_release` 或保持占位值并在首次登录后修改**。

**首启行为**

- `scripts/render_init.py` 读取 `config/system.conf`，生成：
  - `files/etc/uci-defaults/99-custom-init`：首次启动写入主机名、时区、root 密码、LAN IP、DHCP 地址池（自动避开管理 IP）、dnsmasq DNS（`noresolv=1`）、LuCI 语言/7Dollar 主题、UPnP 外部区域等；
  - `files/etc/hotplug.d/ieee80211/20-custom-wifi`：wcn36xx 的 `radio0` 在开机约 50 秒后才注册，该脚本在 `10-wifi-detect` 之后**一次性**写入 Wi-Fi 国家、信道、HT 模式、SSID、WPA2 密码并重载网络。
- Wi-Fi 默认值只在首次启动应用一次（通过 `/etc/custom-wifi.pending` 标记）；之后在 LuCI 中修改 Wi-Fi 配置不会被开机覆盖。
- 若 DNS 使用 `noresolv=1` 后需要让上游 DNS 参与解析，可在设备上执行 `uci delete dhcp.@dnsmasq[0].noresolv && uci commit dhcp && /etc/init.d/dnsmasq restart`。

### 默认固件包含的软件包与功能

默认配置（不修改任何 `packages.add` / `extra_packages`）的固件包含三层软件包：**显式根包**（`config/packages.base` + 对应分支的 `packages.7x` / `packages.6x`）、**自动补齐的传递依赖**（库、LuCI 组件、kmod 等）以及 **target/内核基础包**。

**7.x（7.3.11 / 7.4）显式根包（30 个）**

| 分类 | 软件包 | 作用 |
| --- | --- | --- |
| Web 管理 | `luci-base`、`luci-mod-admin-full`、`luci-proto-ppp`、`luci-proto-ipv6`、`luci-app-firewall`、`luci-app-package-manager`、`luci-i18n-base-zh-cn`、`luci-i18n-package-manager-zh-cn`、`luci-i18n-firewall-zh-cn`、`uhttpd`、`uhttpd-mod-ubus`、`rpcd-mod-rrdns` | 中文 LuCI、防火墙页面、在线软件包管理、Web 服务（不选 `luci` 元包，避免 `luci-light` 强制拉回 bootstrap 主题） |
| LuCI 主题 | `luci-theme-7dollar` | **默认且唯一的主题**（来自 `itsmaiGe/luci-theme-7dollar`） |
| 4G 模组 | `modemmanager`、`qmi-utils`、`luci-proto-modemmanager`、`qmi-modem-410-init` | 识别与拨号管理 4G 模组，QMI 工具，410 模组启动初始化/APN 激活 |
| 短信/VoLTE | `luci-app-simadmin` | SimAdmin 控制台：短信收发、VoLTE、通话、eSIM、通知转发 |
| 网络 | `luci-app-upnp`、`luci-i18n-upnp-zh-cn`、`miniupnpd-nftables` | UPnP IGD（nftables 版）与页面 |
| USB/调试/存储 | `android-tools-adbd`、`kmod-usb-gadget-eth`、`kmod-usb-gadget-ncm`、`kmod-usb-gadget-functionfs`、`gc`、`rootfs-resizer` | USB 网卡（RNDIS/NCM）、ADB 调试、USB Gadget、分区扩容与存储工具 |
| 网络加速/终端 | `kmod-tcp-bbr`、`kmod-sched`、`luci-app-ttyd` | 默认启用 BBR + fq 队列；LuCI Web 终端（`ttyd`） |

自动解析的依赖约 **119 个**（其中 kmod 43 个），主要包括：USB Gadget/复合设备相关 kmod（`kmod-usb-gadget`、`kmod-usb-lib-composite`、`kmod-usb-gadget-serial`、`kmod-usb-gadget-mass-storage`）、防火墙/UPnP kmod（`kmod-nft-offload`、`kmod-nft-fullcone`、`kmod-nf-*`）、调度器依赖（`kmod-sched-core`、`kmod-lib-textsearch`）、ModemManager/QMI 依赖（`libqmi`、`libmbim`、`libqrtr-glib`、`dbus`、`ppp`）、LuCI 运行依赖（`rpcd`、`ucode`、`ttyd` 等）以及 `curl`、`libopenssl`、`zlib`、`libiwinfo` 等库。当前 7.3.11 默认 `.config` 共选中约 **260 个包**（含内核基础包）。

**6.x（6.12 / 6.18）默认配置**

- 基线来自 `config/baseline-6x.config`，再叠加 `config/packages.6x`：`luci-app-upnp`、`luci-i18n-upnp-zh-cn`、`miniupnpd-nftables`、`luci-i18n-firewall-zh-cn`、`odhcp6c`、`odhcpd-ipv6only`、`luci-app-simadmin`；`config/packages.base` 中的 LuCI 组件、7Dollar 主题、BBR、`kmod-sched`、`luci-app-ttyd` 等所有分支共用包同样生效。当前默认约 **317 个选中包**（含基线、插件与自动依赖）。
- 默认已包含 `modemmanager`、`qmi-utils`、`luci-proto-modemmanager`、`qmi-modem-410-init`、`openstick-tweaks`、`android-tools-adbd`、`adb`、`rootfs-resizer` 等；与 7.x 的主要差异是使用 opkg 源、无 `gc` 等 7.x 专属推荐包，且镜像输出为 ext4 rootfs 的 `*-ext4-boot.img.gz` / `*-ext4-system.img.gz`（gzip 压缩）。
- 6.x 默认不含 7.x apk 体系下的 `luci-app-simadmin` 包，本仓库通过 `config/plugins-6x.conf` 从 `xuxin1955/openstick-feeds` 自动引入同一份 SimAdmin，使 6.x 默认固件同样具备短信收发能力；主题同样只保留 7Dollar。

**可实现的主要功能**

- 中文 Web 后台（LuCI + 7Dollar）管理 LAN/Wi-Fi/防火墙/UPnP/软件包；
- 4G 模组识别、拨号与网络共享（ModemManager + QMI + `qmi-modem-410-init`）；
- Wi-Fi 热点（wcn36xx，首启自动写入 SSID/密码/信道/DNS）；
- USB 网络共享（RNDIS/NCM）、ADB 调试；
- **短信收发、VoLTE、通话记录、通知转发（SimAdmin）**；
- **BBR 拥塞控制 + fq 队列调度**；原生软件流量分载 / FullCone NAT 由 LuCI 防火墙页面管理；
- **Web 终端**（LuCI → 系统 → 终端，`luci-app-ttyd`）；
- 存储自动扩容（`rootfs-resizer`、`gc`、F2FS 内建）。

### 短信收发（SimAdmin）

**默认配置已包含短信收发功能**（7.x 直接包含 `luci-app-simadmin`；6.x 默认配置通过 `config/plugins-6x.conf` + `config/packages.6x` 引入同一份 SimAdmin）。

- **进入方式**：
  - LuCI 顶部菜单 **服务 → SimAdmin 短信/VoLTE**（本仓库新增的 `files/usr/share/luci/menu.d/luci-app-simadmin.json` + `files/www/luci-static/resources/view/simadmin/overview.js`）；
  - 或 LuCI **状态 → 概览** 页面底部的 SimAdmin 内嵌面板（包内 `12_simadmin.js`）；
  - 或直接访问 `http://<管理地址>:3000/`（例如 `http://192.168.10.1:3000/`）。
- **依赖条件**：`modemmanager`、`qmi-utils`、`curl`、`luci-base` 已随默认固件编译；SimAdmin 通过 ModemManager D-Bus/CLI 操作模组，数据保存在 `/opt/simadmin/data`（SQLite）。
- **功能范围**：短信会话列表、查看/发送/删除短信、VoLTE 开关、通话记录与拨号、eSIM 管理（硬件支持时）、短信/来电/DDNS/OTA 通知 Webhook 转发、自动化任务、备份恢复。
- **注意**：
  - 短信收发要求 SIM 卡已注册到运营商网络；VoLTE 需要运营商与模组支持（默认 `volte.sms_enabled=true`，普通短信不依赖 VoLTE）。
  - SimAdmin 默认未开启访问密码（`security.password_protection_enabled=false`），建议首次进入后在设置中开启密码保护；端口 3000 仅建议在 LAN 内访问（防火墙默认拒绝 WAN 入站）。
  - 6.x 引入的 SimAdmin 包源码来自 `xuxin1955/openstick-feeds`，与 7.x 使用的版本一致；若上游更新该目录，下一次编译会自动拉取最新内容。

### 网络加速与 Web 终端

**BBR + fq（默认启用）**

- `config/packages.base` 默认选中 `kmod-tcp-bbr`（BBR 拥塞控制，开机由 `/etc/modules.d` 自动加载 `tcp_bbr`）与 `kmod-sched`（提供 `fq` 等队列调度器，自动加载 `sch_fq`）。
- `files/etc/sysctl.d/99-bbr.conf` 写入以下 sysctl，开机由 `/etc/init.d/sysctl` 应用：
  ```text
  net.core.default_qdisc=fq
  net.ipv4.tcp_congestion_control=bbr
  ```
- `kmod-tcp-bbr` 包自身还会安装 `/etc/sysctl.d/12-tcp-bbr.conf`（仅设置 `tcp_congestion_control=bbr`），`99-bbr.conf` 在其后执行并补充 `fq` 默认队列。
- 可在设备上用 `sysctl net.ipv4.tcp_congestion_control net.core.default_qdisc` 验证，应输出 `bbr` 与 `fq`。

**原生流量分载 / FullCone NAT（由 LuCI 管理）**

- 7.x 与 6.x 默认已选 `kmod-nft-offload`、`kmod-nft-fullcone`，并使用 ImmortalWrt 的 firewall4 默认配置（`flow_offloading=1`、`flow_offloading_hw=1`、`fullcone=1`、`fullcone6=0`）。
- 无需安装 TurboACC；所有开关都在 LuCI **网络 → 防火墙 → 常规设置**：
  - **Routing/NAT Offloading**：`None` / `Software flow offloading` / `Hardware flow offloading`；MSM8916 无硬件 NAT 引擎，建议选择 **Software flow offloading**（若默认硬件分载在实机上出现转发异常，请切到软件分载或 None）。
  - **Enable FullCone NAT / Enable FullCone NAT6**：直接勾选/取消，由 firewall4 的 `fullcone`/`fullcone6` 生效。
- 注意：流量分载会绕过部分 netfilter 规则，使用 SQM/QoS、精细流量统计或某些防火墙规则时建议关闭分载。

**Web 终端（ttyd）**

- 所有内核分支默认包含 `luci-app-ttyd`（自动补齐 `ttyd`、`libwebsockets-full`、`libuv` 等依赖）。
- 入口：LuCI **系统 → 终端**（`luci-app-ttyd` 菜单，页面路径 `ttyd/term`），使用 root 账号与 `config/system.conf` / Secret 设置的 root 密码登录。
- 安全提示：Web 终端等效于 SSH root shell，请务必修改默认 root 密码，不要将管理端口暴露到公网。

### LuCI 主题（仅 7Dollar）

默认配置下固件**只安装并启用 7Dollar 一个主题**（`luci-theme-7dollar`，来自 [`itsmaiGe/luci-theme-7dollar`](https://github.com/itsmaiGe/luci-theme-7dollar)，Apache-2.0，支持 OpenWrt 23.05+ ucode LuCI）。

- **引入方式**：`config/plugins.conf` 中的 `luci-theme-7dollar|https://github.com/itsmaiGe/luci-theme-7dollar.git|df1de12e0a3c0b44f53e90ffb3720aa22a9c3b3e|`，编译前克隆到 `openwrt/package/luci-theme-7dollar`；`config/packages.base` 默认选中 `luci-theme-7dollar`。
- **模板预编译兼容修补**：新版 LuCI 的 `luci.mk` 默认把 `.ut` 模板预编译为 ucode 字节码，而 7Dollar 模板在编译期 `import 'luci.7dollar'`（主题自带模块，位于 `ucode/7dollar.uc`），宿主 ucode 无法解析该模块，会报 `Syntax error: Unable to resolve path for module 'luci.7dollar'`。因此 `scripts/patch_plugins.py` 会在插件克隆后自动向主题 `Makefile` 写入 `LUCI_MINIFY_UT:=0`（与上游 Argon 主题的处理一致），改为随包发布模板源码、运行时加载；该修补是幂等的。
- **版本固定**：`plugins.conf` 中的 7Dollar 已固定到经验证的提交 `df1de12`（1.0.22），避免上游后续改动导致构建漂移；升级时将提交号替换为新版本提交即可，兼容补丁会自动继续生效。
- **为什么不用 `luci` 元包**：`luci` → `luci-light` 强制依赖 `luci-theme-bootstrap`，会导致 bootstrap 主题无法移除；因此 `packages.base` 改为显式选择 `luci-base`、`luci-mod-admin-full`、`luci-proto-ppp`、`luci-proto-ipv6`、`luci-app-firewall`、`luci-app-package-manager`、`uhttpd`、`uhttpd-mod-ubus`、`rpcd-mod-rrdns`。
- **默认移除**：`config/packages.remove` 默认列出 `luci`、`luci-light`、`default-settings`、`default-settings-chn`、`luci-theme-argon`、`luci-theme-bootstrap`、`luci-theme-material`、`luci-theme-openwrt`、`luci-theme-openwrt-2020`、`luci-theme-footstrap`、`luci-app-argon-config`、`luci-i18n-argon-config-zh-cn`，确保最终镜像只保留 7Dollar。
- **默认激活**：
  - 主题包自带 `/etc/uci-defaults/30_luci-theme-7dollar`：注册 `luci.themes.7Dollar=/luci-static/7dollar` 并设置 `luci.main.mediaurlbase=/luci-static/7dollar`；
  - 本仓库 `99-custom-init` 再次校验 `/www/luci-static/7dollar` 存在后写入同一配置，避免首次启动时主题未选中；
  - 主题外观（配色 `clay/qingci/wulan/muzi/graphite`、浅色/深色/跟随系统）可在 LuCI **系统 → 外观**（7Dollar 自带页面）或 `/etc/config/7dollar` 调整。
- **如需换回其它主题**：从 `config/packages.remove` 删除对应主题包，并把目标主题加入 `config/packages.base` / `packages.add`；若要恢复 `luci` 元包，还需从 `packages.remove` 删除 `luci`、`luci-light`、`default-settings` 与 `luci-theme-bootstrap`（或接受 bootstrap 被强制安装）。

### 2. 软件包增删

| 文件 / 输入 | 作用 |
| --- | --- |
| `config/packages.base` | 所有内核分支共用的基础包（LuCI 组件、7Dollar 主题、ModemManager、BBR 等） |
| `config/packages.7x` | 仅 7.3/7.4 启用的推荐包（SimAdmin、UPnP、ADB、USB Gadget 等） |
| `config/packages.6x` | 仅 6.12/6.18 追加的推荐包（UPnP 等） |
| `config/packages.add` | **你新增的包**，每行一个，`#` 注释；每次编译生效 |
| `config/packages.remove` | **你移除的包**，每行一个；会同时取消 `PACKAGE_` 与 `DEFAULT_` 选中 |
| workflow `extra_packages` / `remove_packages` | 仅对本次编译生效，叠加在文件配置之上 |

示例：在 `config/packages.add` 中写入（去掉 `#`）：

```text
luci-app-ttyd
luci-app-wol
```

或在 workflow 的 `extra_packages` 中临时填写：`luci-app-ttyd,luci-app-wol`。

移除示例：把 `luci-app-upnp` 写入 `config/packages.remove`，或在 `remove_packages` 填 `luci-app-upnp`。如果移除某个应用，它的中文翻译包（如 `luci-i18n-upnp-zh-cn`）会被 `defconfig` 自动取消，构建会给出提示而不报错；若移除的包被其它包强依赖，校验步骤会失败并列出包名。

**依赖自动补齐（新增包与其 kmod）**

当通过 `config/packages.add` 或 workflow `extra_packages` 新增软件包时，编译流程会自动完成依赖闭包：

1. `make defconfig` 生成 `openwrt/tmp/.packageinfo` 包元数据；
2. `scripts/resolve_deps.py` 从所有已选包出发，递归解析 `Depends`：普通依赖、`kmod-*` 内核模块、虚拟包（如 `wget-any`、`ip`、`miniupnpd` 自动选择已启用或合适的提供者）、`PACKAGE_xxx:dep` 条件依赖；
3. 缺失的依赖写入 `.config` 并重新 `make defconfig`，循环至闭包稳定；若某个依赖包不存在于已启用 feed，或用户同时把依赖写入 `remove_packages`，任务会直接失败并列出包名；
4. `scripts/configure_build.py verify` 校验所有根包与自动依赖均已被选中；
5. 编译完成后 `scripts/verify_manifest.py` 检查固件 manifest：所有根包与依赖（含 kmod，兼容 apk 的 ABI 版本名如 `libcurl` → `libcurl4`，并识别内建进内核的 kmod）必须真实存在于固件中，否则任务失败。

> 因此只需填写想用的顶层包（例如 `luci-app-openclash`），无需手动罗列 `kmod-*` 与库依赖；解析结果会写入 `build/meta/resolved-packages.json`，并记录在 `BUILD-INFO`、Release 说明与 `*-meta.json` 中。若希望显式固定某个虚拟包提供者，可把它（如 `ip-full`）直接写入 `packages.add`。

### 3. 第三方插件与 feed

**方式 A：启用第三方 feed**

编辑 `config/feeds-7x.conf`（7.3/7.4）或 `config/feeds-6x.conf`（6.12/6.18）：

- `istore` 已在 7.x 默认启用；6.x 默认注释。
- `small-package`（OpenClash / PassWall / SSR Plus 等合集）默认注释，按需取消注释：

```text
src-git small https://github.com/kenzok8/small-package.git
```

然后把包名加入 `config/packages.add` 或 workflow 的 `extra_packages`，例如 `luci-app-openclash`、`luci-app-passwall`。`scripts/cleanup_feeds.sh` 会自动删除 `small` / `smpackage` feed 中与系统冲突的基础包目录（`base-files`、`dnsmasq`、`firewall*`、`nftables`、`ppp`、`opkg` 等）。

> 第三方 feed 的 apk / 新内核兼容性由源维护者决定；在 7.x 上遇到编译失败时，可改用 6.18 分支，或使用方式 B 引入单个插件，或查看该 feed 的 issue。

**方式 B：引入独立插件仓库**

编辑 `config/plugins.conf`，每行格式为 `名称|Git 地址|分支/标签/提交（可空）|仓库内子目录（可空）`：

```text
luci-app-openclash|https://github.com/vernesong/OpenClash.git|master|luci-app-openclash
```

编译前 `scripts/install_plugins.py` 会把它克隆到 `openwrt/package/<名称>`；随后把 `luci-app-openclash` 加入 `config/packages.add` 或 `extra_packages` 即可选中。子目录下必须存在 `Makefile`，否则会报错。

### 4. 内核版本

- **常规切换**：在 workflow 的 `kernel_version` 选择预设。
- **精确版本（仅 7.3.x / 7.4.x）**：在 `kernel_override` 填写 `7.4.3`、`7.3.12` 等；脚本会从 kernel.org 的 `sha256sums.asc` 查询并校验哈希。
- **新增预设**：编辑 `config/kernels.json`，增加一个条目（`source` 为 `official` 或 `lkiuyu`、`series`、`version`、`sha256`、`track`），并在 workflow 的 `kernel_version.options` 中加上同名选项。7.x 新分支还需要 `overlay/msm89xx` 中存在对应的 `patches-<series>`、`config-<series>`、`hack-<series>`。
- **锁定或更换上游提交**：编辑 `config/upstreams.conf` 的 `OFFICIAL_REF` / `LKIUYU_REF`；或在 workflow 填 `upstream_ref` 只覆盖当次。7.4 的 `track: true` 会联网取最新 7.4.x，失败时回退到锁定值。

### 5. 机型与静态文件

- 机型在 workflow 的 `device` 选项中选择；`scripts/configure_build.py` 会自动把 7.x 种子或 6.x 基线切换到目标机型及其三个固件包。
- `files/` 是静态覆盖层，会与生成的初始化脚本合并后放入 `openwrt/files`。目前包含 7.x 的 apk 国内镜像源与 6.x 的 opkg 源；可在此添加其它静态文件（如自定义 `/etc/rc.local`）。
- 其它可调脚本：`scripts/diy-part1.sh`（feeds 前）、`scripts/diy-part2.sh`（feeds 后、补丁/默认值/覆盖层）、`scripts/cleanup_feeds.sh`、`scripts/package_firmware.py`。

## 目录结构与文件作用

```text
.
├── .github/workflows/
│   ├── build.yml                     # 云编译 workflow（手动触发、产物上传、Release）
│   └── maintenance.yml               # 每周检查上游更新、验证后创建 PR
├── config/
│   ├── system.conf                   # ★ 管理地址 / root 密码 / Wi-Fi / DNS / 时区
│   ├── kernels.json                  # 内核预设、来源与 SHA256
│   ├── upstreams.conf                # 上游仓库地址与锁定提交
│   ├── overlay.conf                  # 7.x 覆盖层来源仓库与锁定提交
│   ├── seed-7x.conf                  # 7.x 精简种子配置（@DEVICE@ 占位）
│   ├── baseline-6x.config            # 6.x 参考基线配置（自动切换机型块）
│   ├── packages.base                 # 所有分支共用基础包（LuCI 组件、7Dollar 主题、ModemManager、BBR 等）
│   ├── packages.7x / packages.6x     # 分分支推荐包
│   ├── packages.add                  # ★ 自定义新增包
│   ├── packages.remove               # ★ 自定义移除包（默认移除 luci 元包与其他主题）
│   ├── feeds-7x.conf / feeds-6x.conf # feed 源（含第三方插件源示例）
│   ├── plugins.conf                  # ★ 独立第三方插件仓库（默认引入 7Dollar 主题）
│   └── plugins-6x.conf               # 6.x 专用插件（默认引入 SimAdmin 短信/VoLTE）
├── files/                            # 静态覆盖层（apk/opkg 软件源、SimAdmin 菜单、BBR sysctl 等）
├── overlay/msm89xx/                  # 7.x 社区 msm89xx target/package/toolchain/补丁
├── overlay/msm89xx-6x/               # 6.x 兼容层（libffi 包定义、attr/acl 旧内核头文件补丁、iptables 模块冲突补丁等）
├── scripts/
│   ├── resolve_kernel.py             # 解析内核预设/精确版本与哈希
│   ├── render_init.py                # 从 system.conf 生成首启脚本
│   ├── prepare_source.sh             # 克隆上游、应用 overlay、锁定内核
│   ├── diy-part1.sh                  # feeds 配置 + 独立插件安装
│   ├── cleanup_feeds.sh              # 清理第三方 feed 冲突基础包
│   ├── diy-part2.sh                  # 核心补丁、系统默认值、合并覆盖层
│   ├── configure_build.py            # 生成/校验 .config（机型 + 包增删）
│   ├── resolve_deps.py               # 解析新增包的传递依赖（含 kmod/虚拟包）并回写 .config
│   ├── verify_manifest.py            # 编译后校验固件 manifest 包含全部包与依赖
│   ├── check_upstreams.py            # 维护流程：检查上游/内核/覆盖层更新
│   ├── apply_updates.py              # 维护流程：更新锁定配置并同步覆盖层
│   ├── validate_combo.sh             # 维护流程：单组合 feeds/补丁/defconfig/依赖校验
│   ├── package_firmware.py           # 按规范命名产物、EDL 镜像打包、校验与元数据
│   ├── publish_release.py            # 按机型聚合发布单一 Release（多内核共用）
│   ├── install_plugins.py            # plugins.conf 解析与克隆
│   ├── patch_plugins.py              # 第三方插件构建兼容补丁（7Dollar 关闭 .ut 预编译）
│   ├── normalize-crlf.py             # Windows CRLF -> LF 规范化
│   ├── filter-kconfig-builtin-y.py   # 保持 target 中 =y 的内核选项内建
│   ├── patch-target-builtin-y.patch  # 把上述过滤器接入 kernel-defaults.mk
│   └── apt-deps.txt                  # Ubuntu 编译依赖
├── tests/test_scripts.py             # 离线自测（unittest）
├── README.md
└── LICENSE
```

★ 为最常修改的配置入口。

## 工作流做了什么

1. 释放磁盘空间，安装 Ubuntu 编译依赖（含 `mkbootimg`、`img2simg`、设备树编译器等）。
2. 解析内核预设；如选择 7.4 会联网查询 kernel.org 最新 7.4.x 与哈希。
3. 从 `config/system.conf` 生成首启初始化脚本与 Wi-Fi 热插拔脚本（密码不打印）。
4. 按内核来源克隆上游并锁定提交：7.x 复制 `overlay/msm89xx` 并规范行尾；6.x 直接使用 lkiuyu 原生 target。
5. 写入对应 feeds 配置，安装 `plugins.conf` 中的独立插件并应用构建兼容补丁（`patch_plugins.py`），更新并安装 feeds，清理冲突包。
6. 应用核心补丁（7.x：libnftnl / image.mk / mac80211 / builtin-y 优先级）、基础系统默认值，并合并 `files/` 覆盖层。
7. 生成 `.config`（机型 + 基础包 + 推荐包 + 新增 - 移除），`make defconfig` 后运行 `resolve_deps.py` 补齐全部依赖（含 kmod）并再次 `defconfig`，随后逐项校验。
8. 预下载并校验内核源码包哈希，下载其余软件包源码。
9. 并行编译（失败时自动单线程 `V=s` 重试一次并输出错误摘要）。
10. 校验固件 manifest 是否包含所有新增包与自动依赖（含 kmod）。
11. 按规范重命名产物、生成 EDL 镜像包与校验/元数据文件，上传 Actions Artifact；按开关发布到该机型唯一的 Release（`msm8916-<device>`）。

## 自动维护（maintenance.yml）

仓库内置 `.github/workflows/maintenance.yml`，用于跟踪上游变化并生成可审核的更新 PR：

- **触发方式**：每周一 02:00（北京时间）自动运行；也可在 **Actions → Maintain upstream pins → Run workflow** 手动运行，勾选 `dry_run` 时只输出检查报告，不改仓库。
- **检查范围**：

| 项目 | 来源 | 自动处理 |
| --- | --- | --- |
| 7.x 上游 | `immortalwrt/immortalwrt` master | 更新 `config/upstreams.conf` 的 `OFFICIAL_REF` |
| 6.x 上游 | `lkiuyu/immortalwrt` master | 更新 `LKIUYU_REF`，并读取其 `kernel-6.18` / `kernel-6.12` 更新 `kernels.json` |
| 7.x 覆盖层 | `xuxin1955/Actions` main | 同步 `scripts/msm89xx/{target,package,toolchain,patches}` 到 `overlay/msm89xx/`，更新 `config/overlay.conf` 与 `PROVENANCE.md` |
| Linux 7.4 | kernel.org `sha256sums.asc` | 更新 `kernels.json` 中 7.4 的版本与 SHA256（`track: true` 保持不变） |
| Linux 7.3.11 | 固定实机验收版本 | **不自动升级**，需人工验证后修改 `kernels.json` 与 workflow 选项 |
| feeds 软件包 | packages / luci / openstick 等 | 编译时始终拉取分支最新，不在维护流程中锁 commit |

- **验证与落地流程**：
  1. 在独立分支应用更新并运行全部单元测试；
  2. 校验 `jz02v10 + 7.3.11`（feeds、补丁、`defconfig`、依赖闭包、包校验、内核补丁 `prepare`）；
  3. 校验 `jz02v10 + 7.4`（feeds、补丁、`defconfig`、依赖闭包、包校验）；
  4. 校验 `jz02v10 + 6.18`（feeds、`defconfig`、依赖闭包、包校验）；
  5. 全部通过后推送 `auto/upstream-maintenance-<日期>-<run>` 分支并创建 PR；任一步失败则创建 Issue 并保留 Actions 日志，**不会修改 `main`**。
- **合并前建议**：维护流程只做配置/补丁级验证，**不执行完整固件编译**。合并 PR 前请手动触发一次 **Build ImmortalWrt for MSM8916**（默认 `jz02v10 + 7.3.11`）确认产物；需要更严格门禁时，可在仓库分支保护中要求该构建通过。
- **回滚**：维护 PR 与普通提交一样，可通过 `git revert` 恢复旧锁定值。

## 获取编译产物

- **Actions Artifacts**：运行页面底部 `immortalwrt-<device>-linux-<version>`，保留 14 天。
- **GitHub Releases**：`create_release` 开启时自动发布。**每个机型一个 Release**，标签为 `msm8916-<device>`（例如 `msm8916-jz02v10`）；同一机型的不同内核版本作为不同附件聚合在同一 Release 中，文件名以 `linux-<内核版本>` 区分。重新编译某个内核时只替换该内核的旧附件，其它内核保持不变。
- **固件命名规则**（参考 kwrt 命名，并在文件系统后缀前标明内核版本）：

```text
immortalwrt-<MM.DD.YYYY>-msm89xx-msm8916-openstick-<device>-linux-<内核版本>-squashfs-<类型>
示例：immortalwrt-12.30.2026-msm89xx-msm8916-openstick-jz02v10-linux-7.3.11-squashfs-sysupgrade.bin
```

其中日期为编译当日（北京时间），`<类型>` 对应 7.x 的 `squashfs-sysupgrade.bin` / `squashfs-boot.img` / `squashfs-system.img`，或 6.x 的 `ext4-boot.img.gz` / `ext4-system.img.gz`。

- 产物目录 `dist/` 主要文件（下表以 `<prefix>` 代表 `immortalwrt-<MM.DD.YYYY>-msm89xx-msm8916-openstick-<device>-linux-<内核版本>`）：

| 文件 | 用途 |
| --- | --- |
| `<prefix>-squashfs-sysupgrade.bin` | **系统内升级（仅 7.x）**：已运行 OpenWrt/ImmortalWrt 时使用 `sysupgrade`（不保留配置加 `-n`）；6.x 上游 target 不生成此文件 |
| `<prefix>-squashfs-boot.img` / `<prefix>-squashfs-system.img` | 7.x 原始 boot / system 镜像 |
| `<prefix>-ext4-boot.img.gz` / `<prefix>-ext4-system.img.gz` | 6.x 原始镜像（ext4 rootfs + gzip；`boot` 为 mkbootimg 格式，`system` 解压后为 Android sparse 格式） |
| `<prefix>-flash-edl.zip` | **7.x 首次刷入 / 9008 EDL 镜像包**：512 字节对齐的 raw `boot.img`、`rootfs.img` 与说明 |
| `<prefix>-flash-images.zip` | **6.x 镜像包**：由 `*-ext4-*.img.gz` 解压得到的 `boot.img` 与 `system.img`（`system.img` 为 sparse 格式，不做二次转换）；按 6.x 对应流程刷写 |
| `<prefix>.manifest`、`<prefix>-config.buildinfo`、`<prefix>-feeds.buildinfo`、`<prefix>-profiles.json`、`<prefix>-sha256sums` | 构建元数据与 OpenWrt 原始校验 |
| `<prefix>-BUILD-INFO.txt` | 机型、内核、上游提交、初始化摘要（不含密码）、包增删与自动依赖列表 |
| `<prefix>-release-notes.md` | 该内核版本的详细构建说明 |
| `<prefix>-meta.json` | 供 `publish_release.py` 聚合 Release 说明使用的结构化元数据 |
| `<prefix>-SHA256SUMS.txt` | 该内核版本全部产物的 SHA256 校验清单 |

刷机前请阅读 zip 内 `README.txt`：**首次从原厂 Android 转换前必须完整备份分区，尤其是 `fsc`、`fsg`、`modemst1`、`modemst2` 等基带/射频校准分区**；不同机型的 GPT 与分区偏移不同，请使用与机型匹配的刷机脚本，不要直接套用其它机型的扇区号。

## 首次启动后如何验证初始化是否生效

设备启动约 1–2 分钟（wcn36xx 注册较慢）后：

```sh
# 管理地址
uci get network.lan.ipaddr
# 主机名 / 时区
uci get system.@system[0].hostname
uci get system.@system[0].timezone
# Wi-Fi（SSID、WPA2、密码、国家、信道）
uci show wireless | grep -E 'ssid=|key=|encryption=|country=|channel=|htmode='
# DNS（应看到 server 列表与 noresolv='1'）
uci show dhcp.@dnsmasq[0]
# 用 root 密码登录 http://<LAN_IP>/ 或 ssh root@<LAN_IP>
```

## 注意事项与已知限制

- **社区 target**：`msm89xx` 不是 OpenWrt/ImmortalWrt 官方 target；7.x 依赖 `overlay/msm89xx`，6.x 依赖 `lkiuyu/immortalwrt`。上游或第三方 feed 变动可能导致编译失败；首次建议先编默认的 `jz02v10 + 7.3.11`，再尝试其它组合。
- **6.x 与 7.x 差异**：6.x 使用参考仓库的 opkg 基线与 lkiuyu openstick 源，默认不含 `luci-app-package-manager` / `gc` 等 7.x 专属推荐包，且其上游镜像规则只生成 `*-ext4-boot.img.gz` / `*-ext4-system.img.gz`（无 `sysupgrade.bin`，`system.img` 解压后为 sparse 格式，以 `<prefix>-flash-images.zip` 解压打包，不按 7.x 的 raw rootfs 方式对齐）；短信/VoLTE 通过 `config/plugins-6x.conf` 从 `xuxin1955/openstick-feeds` 引入的 SimAdmin 提供，与 7.x 功能一致。如需其它插件请通过 `packages.add` / `plugins.conf` 引入并确认与 6.x 兼容。
- **内核版本**：7.3/7.4 的补丁集固定来自 `overlay/msm89xx`；选择 `kernel_override` 的更高补丁版本时，内核源码变化可能导致补丁偏移甚至失败，需自行验证。6.x 的版本来自锁定提交与 `kernels.json`。
- **6.12 的 attr / acl 兼容补丁**：Linux 6.13 才引入 `struct xattr_args`，而 musl 已提供 `__NR_getxattrat/__NR_setxattrat`，导致当前 `packages` feed 的 `attr 2.6.0` 与 `acl 2.4.0`（内含同一份 gnulib `libmisc/xattrat.c`）在 6.12 上编译失败。`diy-part2.sh` 会为 lkiuyu 分支自动注入 `overlay/msm89xx-6x/patches/010-attr-xattrat-older-kernel-headers.patch` 与 `030-acl-xattrat-older-kernel-headers.patch`（仅在对应 `PKG_VERSION` 匹配时添加，补丁按 `LINUX_VERSION_CODE >= 6.13` 自动启用，6.18/7.x 行为不变）。
- **6.18 的 iptables 模块冲突补丁**：lkiuyu 的 `netfilter.mk` 中 `kmod-nf-ipt` 依赖 `kmod-iptables`，但两个包都安装 `ip_tables.ko` / `x_tables.ko`，导致 `package/install` 阶段 opkg 报 `check_data_file_clashes`（退出码 255）。`diy-part2.sh` 在非 6.12 的 lkiuyu 构建中应用 `overlay/msm89xx-6x/patches/020-netfilter-drop-duplicate-iptables-files.patch`：`kmod-iptables` 仅保留 legacy KCONFIG 作用，模块由 `kmod-nf-ipt` 统一提供并自动加载。
- **密码与发布**：见上文隐私说明；固件包含首启凭据，公开 Release 前请确认。
- **Wi-Fi 默认值只应用一次**：`20-custom-wifi` 通过 `/etc/custom-wifi.pending` 实现一次性初始化，之后以 LuCI 配置为准。
- **构建时长**：约 1.5–2 小时；GitHub 单 job 上限 6 小时，超时会失败。免费额度有限，请按需编译。
- **Release 权限**：若发布 Release 时报 403 / `Resource not accessible by integration`，请到仓库 **Settings → Actions → General → Workflow permissions** 允许 `Read and write permissions`；Artifacts 在 Release 之前的步骤已上传。
- **旧 Release 说明**：此前版本按 `msm8916-<device>-linux-<version>-<时间>` 为每个内核单独建 Release；升级后新构建统一进入 `msm8916-<device>`，旧的按内核拆分的 Release 可在 GitHub 上手动删除。
- **自动维护 PR 权限**：`maintenance.yml` 需要创建分支、Issue 与 PR。若 PR 步骤报 “GitHub Actions is not permitted to create or approve pull requests”，请在 **Settings → Actions → General → Workflow permissions** 同时勾选 **Allow GitHub Actions to create and approve pull requests**；否则更新分支仍会推送，但需要手动开 PR。
- **刷机风险**：刷机有变砖风险；请先备份原厂全盘与关键分区，刷写过程不要断电。

## 本地自测（可选）

虽然编译全部在 Actions 完成，仓库脚本可离线自测（需要 Python 3.10+ 与 Git）：

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：首启脚本渲染与转义、非法配置拒绝、内核预设/精确版本解析、7.x 与 6.x 配置生成与包校验、依赖闭包解析（kmod/虚拟包/条件依赖/内建 kmod）、固件 manifest 校验（含 apk ABI 名称）、固件命名与 512 字节对齐打包、单机型 Release 聚合与旧附件替换、独立插件安装、上游更新检查与覆盖层同步。

## 致谢与许可

本项目的云编译流程、msm89xx 覆盖层与 6.x 原生 target 均建立在开源社区的工作之上。**特别感谢以下仓库的作者与维护者**（排名不分先后）：

| 仓库 | 本项目引用/参考的内容 |
| --- | --- |
| [`x7780/immortalwrt-Actios`](https://github.com/x7780/immortalwrt-Actios) | 项目结构（`config/`、`diy-part*.sh`、`files/`、Actions 工作流）、13 款机型列表、6.x 参考基线配置与一键刷机包组织方式 |
| [`xuxin1955/Actions`](https://github.com/xuxin1955/Actions)（提交 `88b9e0d`） | `overlay/msm89xx`（target / package / toolchain / 补丁）与 7.3/7.4 内核构建方案 |
| [`xuxin1955/openstick-feeds`](https://github.com/xuxin1955/openstick-feeds) | 7.x 使用的 `openstick` feed（SimAdmin、qmi-modem-410-init、gc、rootfs-resizer 等 4G/USB 相关包） |
| [`lkiuyu/immortalwrt`](https://github.com/lkiuyu/immortalwrt) | 6.12 / 6.18 原生包含 msm89xx target 的 ImmortalWrt 源码 |
| [`lkiuyu/openstick-feeds`](https://github.com/lkiuyu/openstick-feeds) | 6.x 使用的 `openstick` feed 与 4G 模组初始化包 |
| [`xuxin1955/depend_ubuntu2204_openwrt`](https://github.com/xuxin1955/depend_ubuntu2204_openwrt) | Ubuntu 编译依赖清单参考（`scripts/apt-deps.txt`） |
| [`immortalwrt/immortalwrt`](https://github.com/immortalwrt/immortalwrt)、[`immortalwrt/packages`](https://github.com/immortalwrt/packages)、[`immortalwrt/luci`](https://github.com/immortalwrt/luci) | 7.x 上游源码、软件包与 LuCI 源码 |
| [`openwrt/openwrt`](https://github.com/openwrt/openwrt) 及 `routing`、`telephony`、`video` feeds | 通用构建系统与可选软件包来源 |
| [`linkease/istore`](https://github.com/linkease/istore) | 7.x 默认启用的第三方应用商店 feed（可选） |
| [`kenzok8/small-package`](https://github.com/kenzok8/small-package) | 说明中给出的第三方插件合集示例（默认注释，可选启用） |
| [`vernesong/OpenClash`](https://github.com/vernesong/OpenClash) | `config/plugins.conf` 中独立插件引入示例（默认注释，可选启用） |

同时也感谢 OpenWrt / ImmortalWrt 社区中所有提交驱动、设备树、补丁与软件包的贡献者。若本项目的内容或文档有疏漏，欢迎通过 Issue / Pull Request 指正。

本项目脚本与文档采用 MIT 许可（见 `LICENSE`）；`overlay/msm89xx` 及上游源码/补丁遵循其各自原始许可（主要为 GPL-2.0），详见 `overlay/msm89xx/PROVENANCE.md`。
