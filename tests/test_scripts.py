#!/usr/bin/env python3
"""Offline self-tests for the repository helper scripts (stdlib only)."""
from __future__ import annotations

import hashlib
import gzip
import http.server
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
import urllib.parse
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"


def run_py(script: str, *args: str, cwd: Path = REPO, env: dict | None = None) -> subprocess.CompletedProcess:
    full_env = os.environ.copy()
    full_env.pop("INIT_ROOT_PASSWORD", None)
    full_env.pop("INIT_WIFI_PASSWORD", None)
    if env:
        full_env.update(env)
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script), *args],
        cwd=str(cwd), env=full_env, text=True, capture_output=True,
    )


class RenderInitTests(unittest.TestCase):
    def test_default_config_renders_all_required_fields(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "gen"
            env_file = Path(td) / "init.env"
            summary = Path(td) / "summary.txt"
            res = run_py("render_init.py", "--config", str(REPO / "config/system.conf"), "--out", str(out),
                         "--env-file", str(env_file), "--summary-file", str(summary))
            self.assertEqual(res.returncode, 0, res.stderr)
            init = (out / "etc/uci-defaults/99-custom-init").read_text(encoding="utf-8")
            wifi = (out / "etc/hotplug.d/ieee80211/20-custom-wifi").read_text(encoding="utf-8")
            self.assertIn("uci set network.lan.ipaddr='192.168.10.1'", init)
            self.assertIn("passwd root", init)
            self.assertIn("uci add_list dhcp.@dnsmasq[0].server='223.5.5.5'", init)
            self.assertIn("uci add_list dhcp.@dnsmasq[0].server='119.29.29.29'", init)
            self.assertIn("uci set dhcp.@dnsmasq[0].noresolv='1'", init)
            self.assertIn("uci set luci.main.mediaurlbase='/luci-static/7dollar'", init)
            self.assertIn("uci -q set luci.themes.7Dollar='/luci-static/7dollar'", init)
            self.assertNotIn("luci-static/argon", init)
            self.assertIn("touch /etc/custom-wifi.pending", init)
            self.assertIn("uci set wireless.$sec.ssid='ImmortalWrt'", wifi)
            self.assertIn("uci set wireless.$sec.key='ChangeMe_WiFi_2026'", wifi)
            self.assertIn("rm -f /etc/custom-wifi.pending", wifi)
            if os.name != "nt":
                self.assertEqual((out / "etc/uci-defaults/99-custom-init").stat().st_mode & 0o111, 0o111)
            self.assertIn("INIT_DNS_SERVERS=223.5.5.5 119.29.29.29", env_file.read_text(encoding="utf-8"))
            self.assertNotIn("ChangeMe_Admin_2026", summary.read_text(encoding="utf-8"))
            self.assertNotIn("ChangeMe_WiFi_2026", res.stdout + res.stderr)

    def test_single_quotes_are_escaped_and_secret_overrides_work(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "system.conf"
            text = (REPO / "config/system.conf").read_text(encoding="utf-8")
            text = text.replace('WIFI_SSID="ImmortalWrt"', "WIFI_SSID=\"Bob's WiFi\"")
            text = text.replace('ROOT_PASSWORD="ChangeMe_Admin_2026"', 'ROOT_PASSWORD="old-password-1"')
            cfg.write_text(text, encoding="utf-8")
            out = Path(td) / "gen"
            res = run_py("render_init.py", "--config", str(cfg), "--out", str(out),
                         env={"INIT_ROOT_PASSWORD": "New'Admin-Pass-9", "INIT_WIFI_PASSWORD": "Wifi'Pass-123"})
            self.assertEqual(res.returncode, 0, res.stderr)
            init = (out / "etc/uci-defaults/99-custom-init").read_text(encoding="utf-8")
            wifi = (out / "etc/hotplug.d/ieee80211/20-custom-wifi").read_text(encoding="utf-8")
            self.assertIn("'New'\\''Admin-Pass-9'", init)
            self.assertNotIn("old-password-1", init)
            self.assertIn("ssid='Bob'\\''s WiFi'", wifi)
            self.assertIn("key='Wifi'\\''Pass-123'", wifi)

    def test_invalid_values_are_rejected(self) -> None:
        cases = [
            ("LAN_IP", "999.1.1.1"),
            ("LAN_IP", "192.168.10.0"),
            ("DNS_SERVERS", "not-an-ip"),
            ("WIFI_PASSWORD", "short"),
            ("WIFI_CHANNEL", "14"),
            ("WIFI_HTMODE", "VHT80"),
            ("ROOT_PASSWORD", "1234567"),
        ]
        base = (REPO / "config/system.conf").read_text(encoding="utf-8")
        for key, value in cases:
            with self.subTest(key=key, value=value), tempfile.TemporaryDirectory() as td:
                cfg = Path(td) / "system.conf"
                lines = []
                for line in base.splitlines():
                    if line.startswith(key + "="):
                        lines.append(f'{key}="{value}"')
                    else:
                        lines.append(line)
                cfg.write_text("\n".join(lines) + "\n", encoding="utf-8")
                res = run_py("render_init.py", "--config", str(cfg), "--out", str(Path(td) / "gen"))
                self.assertNotEqual(res.returncode, 0, f"{key}={value} should fail")

    def test_dhcp_pool_avoids_router_ip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "system.conf"
            text = (REPO / "config/system.conf").read_text(encoding="utf-8").replace(
                'LAN_IP="192.168.10.1"', 'LAN_IP="192.168.10.120"')
            cfg.write_text(text, encoding="utf-8")
            out = Path(td) / "gen"
            res = run_py("render_init.py", "--config", str(cfg), "--out", str(out))
            self.assertEqual(res.returncode, 0, res.stderr)
            init = (out / "etc/uci-defaults/99-custom-init").read_text(encoding="utf-8")
            self.assertIn("uci set dhcp.lan.start='10'", init)
            self.assertIn("uci set dhcp.lan.limit='90'", init)


class ResolveKernelTests(unittest.TestCase):
    def test_offline_presets(self) -> None:
        expected = {
            "7.3.11": ("official", "1", "7.3", "7.3.11"),
            "7.4": ("official", "1", "7.4", "7.4"),
            "6.18": ("lkiuyu", "0", "6.18", "6.18.35"),
            "6.12": ("lkiuyu", "0", "6.12", "6.12.93"),
        }
        for preset, values in expected.items():
            with self.subTest(preset=preset), tempfile.TemporaryDirectory() as td:
                env_file = Path(td) / "kernel.env"
                res = run_py("resolve_kernel.py", "--preset", preset, "--offline", "--out", str(env_file))
                self.assertEqual(res.returncode, 0, res.stderr)
                env = dict(line.split("=", 1) for line in env_file.read_text(encoding="utf-8").splitlines())
                self.assertEqual((env["KERNEL_SOURCE"], env["KERNEL_OVERLAY"], env["KERNEL_SERIES"], env["KERNEL_VERSION"]), values)

    def test_override_uses_sums_file(self) -> None:
        sums = (
            "8113b22d40f3b971283e134e5c666b3ad7f3874d9c1e9bbc0356ca3ff6cfc65e  linux-7.3.11.tar.xz\n"
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa  linux-7.4.3.tar.xz\n"
        )
        with tempfile.TemporaryDirectory() as td:
            sums_file = Path(td) / "sums"
            sums_file.write_text(sums, encoding="utf-8")
            env_file = Path(td) / "kernel.env"
            res = run_py("resolve_kernel.py", "--preset", "7.4", "--override", "7.4.3", "--sums-file", str(sums_file), "--out", str(env_file))
            self.assertEqual(res.returncode, 0, res.stderr)
            env = dict(line.split("=", 1) for line in env_file.read_text(encoding="utf-8").splitlines())
            self.assertEqual(env["KERNEL_VERSION"], "7.4.3")
            self.assertEqual(env["KERNEL_SHA256"], "a" * 64)
            self.assertEqual(env["KERNEL_TARBALL"], "linux-7.4.3.tar.xz")

    def test_override_rejects_unsupported(self) -> None:
        for value in ("6.18.1", "8.0.1", "7.5.1", "7.4.x"):
            with self.subTest(value=value):
                res = run_py("resolve_kernel.py", "--preset", "7.3.11", "--override", value, "--offline")
                self.assertNotEqual(res.returncode, 0)


class ConfigureBuildTests(unittest.TestCase):
    def _workspace(self, td: str) -> Path:
        ws = Path(td) / "ws"
        shutil.copytree(REPO / "config", ws / "config")
        (ws / "openwrt").mkdir(parents=True)
        return ws

    def test_7x_prepare_and_verify(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = self._workspace(td)
            res = run_py("configure_build.py", "prepare", "--workspace", str(ws), "--device", "ufi003",
                         "--source", "official", "--series", "7.3",
                         "--extra-packages", "luci-app-ttyd, luci-app-wol",
                         "--remove-packages", "luci-app-upnp")
            self.assertEqual(res.returncode, 0, res.stderr)
            cfg = (ws / "openwrt/.config").read_text(encoding="utf-8")
            self.assertIn("CONFIG_TARGET_msm89xx_msm8916_DEVICE_openstick-ufi003=y", cfg)
            self.assertNotIn("@DEVICE@", cfg)
            self.assertIn("CONFIG_PACKAGE_luci-app-ttyd=y", cfg)
            self.assertIn("CONFIG_PACKAGE_luci-theme-7dollar=y", cfg)
            self.assertIn("# CONFIG_PACKAGE_luci-theme-argon is not set", cfg)
            self.assertIn("CONFIG_PACKAGE_luci-app-simadmin=y", cfg)
            self.assertIn("# CONFIG_PACKAGE_luci-app-upnp is not set", cfg)
            self.assertIn("# CONFIG_DEFAULT_luci-app-upnp is not set", cfg)
            self.assertIn("# CONFIG_PACKAGE_kmod-fs-f2fs is not set", cfg)
            requested = json.loads((ws / "build/meta/requested-packages.json").read_text(encoding="utf-8"))
            self.assertEqual(requested["explicit_add"], ["luci-app-ttyd", "luci-app-wol"])
            self.assertIn("luci-app-upnp", requested["remove"])
            # make defconfig writes the resolved profile back into .config.
            cfg_path = ws / "openwrt/.config"
            cfg_path.write_text(cfg + 'CONFIG_TARGET_PROFILE="DEVICE_openstick-ufi003"\n', encoding="utf-8")
            res = run_py("configure_build.py", "verify", "--workspace", str(ws))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            # Simulate defconfig dropping an unknown package.
            cfg_path.write_text(cfg_path.read_text(encoding="utf-8").replace("CONFIG_PACKAGE_luci-app-ttyd=y\n", ""), encoding="utf-8")
            res = run_py("configure_build.py", "verify", "--workspace", str(ws))
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("luci-app-ttyd", res.stderr)

    def test_6x_device_switch_and_kernel(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = self._workspace(td)
            res = run_py("configure_build.py", "prepare", "--workspace", str(ws), "--device", "mf32",
                         "--source", "lkiuyu", "--series", "6.18", "--extra-packages", "luci-app-ttyd")
            self.assertEqual(res.returncode, 0, res.stderr)
            cfg = (ws / "openwrt/.config").read_text(encoding="utf-8")
            self.assertIn("CONFIG_TARGET_msm89xx_msm8916_DEVICE_openstick-mf32=y", cfg)
            self.assertIn('# CONFIG_TARGET_msm89xx_msm8916_DEVICE_openstick-jz02v10 is not set', cfg)
            self.assertIn('CONFIG_TARGET_PROFILE="DEVICE_openstick-mf32"', cfg)
            self.assertIn("CONFIG_PACKAGE_qcom-msm8916-modem-openstick-mf32-firmware=y", cfg)
            self.assertIn("# CONFIG_PACKAGE_qcom-msm8916-modem-openstick-jz02v10-firmware is not set", cfg)
            self.assertIn("CONFIG_LINUX_6_18=y", cfg)
            self.assertNotIn("CONFIG_LINUX_6_12=y", cfg)
            self.assertIn("CONFIG_PACKAGE_luci-app-ttyd=y", cfg)
            self.assertIn("CONFIG_PACKAGE_luci-theme-7dollar=y", cfg)
            self.assertIn("# CONFIG_PACKAGE_luci-theme-argon is not set", cfg)
            self.assertIn("# CONFIG_PACKAGE_luci-theme-bootstrap is not set", cfg)
            self.assertIn("# CONFIG_PACKAGE_luci is not set", cfg)
            self.assertIn("# CONFIG_PACKAGE_luci-light is not set", cfg)
            res = run_py("configure_build.py", "verify", "--workspace", str(ws))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_conflicting_add_remove_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = self._workspace(td)
            res = run_py("configure_build.py", "prepare", "--workspace", str(ws), "--device", "jz02v10",
                         "--source", "official", "--series", "7.3",
                         "--extra-packages", "luci-app-ttyd", "--remove-packages", "luci-app-ttyd")
            self.assertNotEqual(res.returncode, 0)

    def test_verify_checks_resolved_dependencies(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = self._workspace(td)
            res = run_py("configure_build.py", "prepare", "--workspace", str(ws), "--device", "jz02v10",
                         "--source", "official", "--series", "7.3",
                         "--extra-packages", "luci-app-ttyd")
            self.assertEqual(res.returncode, 0, res.stderr)
            cfg_path = ws / "openwrt/.config"
            cfg = cfg_path.read_text(encoding="utf-8")
            cfg_path.write_text(cfg + 'CONFIG_TARGET_PROFILE="DEVICE_openstick-jz02v10"\n', encoding="utf-8")
            (ws / "build/meta/resolved-packages.json").write_text(
                json.dumps({"dependencies": ["kmod-tun"], "required": ["luci-app-ttyd", "kmod-tun"]}),
                encoding="utf-8")
            res = run_py("configure_build.py", "verify", "--workspace", str(ws))
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("kmod-tun", res.stderr)
            # Built-in kmod is satisfied by the kernel image and does not need PACKAGE_=y.
            (ws / "build/meta/resolved-packages.json").write_text(
                json.dumps({"dependencies": ["kmod-tun"], "required": ["luci-app-ttyd", "kmod-tun"],
                            "builtin_satisfied": ["kmod-tun"]}), encoding="utf-8")
            res = run_py("configure_build.py", "verify", "--workspace", str(ws))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class PackageFirmwareTests(unittest.TestCase):
    PREFIX = "immortalwrt-12.30.2026-msm89xx-msm8916-openstick-jz02v10-linux-7.3.11"

    def _ws(self, td: str) -> Path:
        ws = Path(td) / "ws"
        (ws / "build/meta").mkdir(parents=True)
        (ws / "build/meta/source.env").write_text(
            "UPSTREAM_REPO=https://example.invalid/repo\nUPSTREAM_COMMIT=abc123\n", encoding="utf-8")
        (ws / "build/init-summary.txt").write_text("管理地址: http://192.168.10.1/\nroot 密码: 已设置 (19 位)\n", encoding="utf-8")
        (ws / "build/meta/requested-packages.json").write_text(
            json.dumps({"add": ["luci-app-ttyd"], "explicit_add": ["luci-app-ttyd"], "remove": []}), encoding="utf-8")
        (ws / "build/meta/resolved-packages.json").write_text(
            json.dumps({
                "dependencies": ["kmod-tun", "ttyd"],
                "kmods": ["kmod-tun"],
                "builtin_satisfied": [],
            }), encoding="utf-8")
        return ws

    def test_collect_pad_zip_and_checksums(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = self._ws(td)
            bin_dir = ws / "openwrt/bin/targets/msm89xx/msm8916"
            bin_dir.mkdir(parents=True)
            prefix = "immortalwrt-msm89xx-msm8916-openstick-jz02v10-squashfs"
            (bin_dir / f"{prefix}-boot.img").write_bytes(b"B" * 100)
            (bin_dir / f"{prefix}-system.img").write_bytes(b"S" * 200)
            (bin_dir / f"{prefix}-sysupgrade.bin").write_bytes(b"U" * 300)
            (bin_dir / "immortalwrt-msm89xx-msm8916-openstick-jz02v10.manifest").write_text(
                "luci-app-ttyd - 1.0\n", encoding="utf-8")
            (bin_dir / "profiles.json").write_text("{}", encoding="utf-8")
            (bin_dir / "sha256sums").write_text("x\n", encoding="utf-8")
            out = ws / "dist"
            res = run_py("package_firmware.py", "--workspace", str(ws), "--bin-dir", str(bin_dir), "--out", str(out),
                         "--device", "jz02v10", "--kernel-version", "7.3.11", "--kernel-series", "7.3",
                         "--kernel-source", "official", "--kernel-preset", "7.3.11",
                         "--build-date", "12.30.2026")
            self.assertEqual(res.returncode, 0, res.stderr)
            prefix = self.PREFIX
            self.assertTrue((out / f"{prefix}-squashfs-sysupgrade.bin").is_file())
            self.assertTrue((out / f"{prefix}-squashfs-boot.img").is_file())
            self.assertTrue((out / f"{prefix}-squashfs-system.img").is_file())
            self.assertTrue((out / f"{prefix}.manifest").is_file())
            self.assertTrue((out / f"{prefix}-profiles.json").is_file())
            self.assertTrue((out / f"{prefix}-sha256sums").is_file())
            zip_path = out / f"{prefix}-flash-edl.zip"
            self.assertTrue(zip_path.is_file())
            with zipfile.ZipFile(zip_path) as zf:
                self.assertEqual(len(zf.read("boot.img")), 512)
                self.assertEqual(len(zf.read("rootfs.img")), 512)
                self.assertEqual(zf.read("boot.img")[:100], b"B" * 100)
                self.assertEqual(set(zf.namelist()), {"boot.img", "rootfs.img", "README.txt", "SHA256SUMS.txt"})
            info = (out / f"{prefix}-BUILD-INFO.txt").read_text(encoding="utf-8")
            self.assertIn("Linux 内核: 7.3.11", info)
            self.assertIn(f"{prefix}-squashfs-sysupgrade.bin", info)
            self.assertIn("自动解析依赖 (2，其中 kmod 1)", info)
            self.assertNotIn("ChangeMe", info)
            meta = json.loads((out / f"{prefix}-meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["prefix"], prefix)
            self.assertEqual(meta["kernel_version"], "7.3.11")
            self.assertEqual(meta["sysupgrade"], f"{prefix}-squashfs-sysupgrade.bin")
            self.assertEqual(meta["flash_zip"], f"{prefix}-flash-edl.zip")
            self.assertEqual(meta["packages"]["dependencies"], ["kmod-tun", "ttyd"])
            notes = (out / f"{prefix}-release-notes.md").read_text(encoding="utf-8")
            self.assertIn(f"{prefix}-flash-edl.zip", notes)
            sums = {}
            for line in (out / f"{prefix}-SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
                digest, name = line.split("  ", 1)
                sums[name] = digest
                self.assertEqual(hashlib.sha256((out / name).read_bytes()).hexdigest(), digest)
            self.assertIn(zip_path.name, sums)
            self.assertIn(f"{prefix}-meta.json", sums)
            self.assertNotIn(f"{prefix}-SHA256SUMS.txt", sums)

    def test_6x_ext4_gzip_without_sysupgrade_succeeds(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = self._ws(td)
            bin_dir = ws / "bin"
            bin_dir.mkdir(parents=True)
            old_prefix = "immortalwrt-msm89xx-msm8916-openstick-jz02v10"
            boot_raw = b"B" * 64
            system_raw = b"S" * 64
            (bin_dir / f"{old_prefix}-ext4-boot.img.gz").write_bytes(gzip.compress(boot_raw))
            (bin_dir / f"{old_prefix}-ext4-system.img.gz").write_bytes(gzip.compress(system_raw))
            (bin_dir / f"{old_prefix}.manifest").write_text("base-files - 1\n", encoding="utf-8")
            out = ws / "dist"
            res = run_py("package_firmware.py", "--workspace", str(ws), "--bin-dir", str(bin_dir),
                         "--out", str(out), "--device", "jz02v10", "--kernel-version", "6.18.35",
                         "--kernel-series", "6.18", "--kernel-source", "lkiuyu",
                         "--build-date", "12.30.2026")
            self.assertEqual(res.returncode, 0, res.stderr)
            new_prefix = "immortalwrt-12.30.2026-msm89xx-msm8916-openstick-jz02v10-linux-6.18.35"
            zip_path = out / f"{new_prefix}-flash-images.zip"
            self.assertTrue(zip_path.is_file())
            self.assertFalse((out / f"{new_prefix}-flash-edl.zip").exists())
            self.assertTrue((out / f"{new_prefix}-ext4-boot.img.gz").is_file())
            self.assertTrue((out / f"{new_prefix}-ext4-system.img.gz").is_file())
            with zipfile.ZipFile(zip_path) as zf:
                self.assertEqual(set(zf.namelist()), {"boot.img", "system.img", "README.txt", "SHA256SUMS.txt"})
                self.assertEqual(zf.read("boot.img"), boot_raw)
                self.assertEqual(zf.read("system.img"), system_raw)
            meta = json.loads((out / f"{new_prefix}-meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["boot_image"], f"{new_prefix}-ext4-boot.img.gz")
            self.assertEqual(meta["system_image"], f"{new_prefix}-ext4-system.img.gz")
            self.assertEqual(meta["naming_example"], f"{new_prefix}-ext4-boot.img.gz")
            notes = (out / f"{new_prefix}-release-notes.md").read_text(encoding="utf-8")
            self.assertIn("-ext4-boot.img.gz", notes)
            self.assertIn(f"{new_prefix}-flash-images.zip", notes)
            self.assertIn("仅输出 boot/system", (out / f"{new_prefix}-BUILD-INFO.txt").read_text(encoding="utf-8"))

    def test_invalid_build_date_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = self._ws(td)
            bin_dir = ws / "bin"
            bin_dir.mkdir(parents=True)
            res = run_py("package_firmware.py", "--workspace", str(ws), "--bin-dir", str(bin_dir),
                         "--out", str(ws / "dist"), "--device", "jz02v10", "--kernel-version", "7.3.11",
                         "--kernel-series", "7.3", "--kernel-source", "official", "--build-date", "2026-12-30")
            self.assertEqual(res.returncode, 2)

    def test_missing_firmware_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            bin_dir = ws / "bin"
            bin_dir.mkdir(parents=True)
            res = run_py("package_firmware.py", "--workspace", str(ws), "--bin-dir", str(bin_dir),
                         "--out", str(ws / "dist"), "--device", "jz02v10", "--kernel-version", "7.3.11",
                         "--kernel-series", "7.3", "--kernel-source", "official")
            self.assertNotEqual(res.returncode, 0)


class DefaultConfigTests(unittest.TestCase):
    def test_default_packages_include_bbr_ttyd_and_6x_ipv6(self) -> None:
        base = [l.split("#", 1)[0].strip() for l in (REPO / "config/packages.base").read_text(encoding="utf-8").splitlines()]
        for pkg in ("kmod-tcp-bbr", "kmod-sched", "luci-app-ttyd", "luci-theme-7dollar"):
            self.assertIn(pkg, base)
        self.assertNotIn("luci-theme-argon", base)
        self.assertNotIn("luci", base)
        pkgs7 = [l.split("#", 1)[0].strip() for l in (REPO / "config/packages.7x").read_text(encoding="utf-8").splitlines()]
        self.assertNotIn("luci-i18n-argon-config-zh-cn", pkgs7)
        pkgs6 = [l.split("#", 1)[0].strip() for l in (REPO / "config/packages.6x").read_text(encoding="utf-8").splitlines()]
        for pkg in ("odhcp6c", "odhcpd-ipv6only"):
            self.assertIn(pkg, pkgs6)
        removes = [l.split("#", 1)[0].strip() for l in (REPO / "config/packages.remove").read_text(encoding="utf-8").splitlines()]
        for pkg in ("luci", "luci-light", "luci-theme-argon", "luci-theme-bootstrap", "default-settings"):
            self.assertIn(pkg, removes)
        sysctl = (REPO / "files/etc/sysctl.d/99-bbr.conf").read_text(encoding="utf-8")
        self.assertIn("net.core.default_qdisc=fq", sysctl)
        self.assertIn("net.ipv4.tcp_congestion_control=bbr", sysctl)

    def test_6x_attr_patch_for_older_kernel_headers(self) -> None:
        patch = REPO / "overlay/msm89xx-6x/patches/010-attr-xattrat-older-kernel-headers.patch"
        self.assertTrue(patch.is_file())
        text = patch.read_text(encoding="utf-8")
        self.assertIn("ATTR_HAVE_XATTR_ARGS", text)
        self.assertIn("KERNEL_VERSION(6, 13, 0)", text)
        diy2 = (REPO / "scripts/diy-part2.sh").read_text(encoding="utf-8")
        self.assertIn("010-attr-xattrat-older-kernel-headers.patch", diy2)
        self.assertIn("PKG_VERSION:=2\\.6\\.0", diy2)
        acl_patch = REPO / "overlay/msm89xx-6x/patches/030-acl-xattrat-older-kernel-headers.patch"
        self.assertTrue(acl_patch.is_file())
        acl_text = acl_patch.read_text(encoding="utf-8")
        self.assertIn("ATTR_HAVE_XATTR_ARGS", acl_text)
        self.assertIn("KERNEL_VERSION(6, 13, 0)", acl_text)
        self.assertIn("030-acl-xattrat-older-kernel-headers.patch", diy2)
        self.assertIn("PKG_VERSION:=2\\.4\\.0", diy2)

    def test_6x_netfilter_patch_for_duplicate_iptables_modules(self) -> None:
        patch = REPO / "overlay/msm89xx-6x/patches/020-netfilter-drop-duplicate-iptables-files.patch"
        self.assertTrue(patch.is_file())
        text = patch.read_text(encoding="utf-8")
        self.assertIn("FILES:=", text)
        self.assertIn("ip_tables.ko", text)
        self.assertIn("020-netfilter-drop-duplicate-iptables-files.patch", (REPO / "scripts/diy-part2.sh").read_text(encoding="utf-8"))


class PluginParserTests(unittest.TestCase):
    def test_default_configs_include_sms_support(self) -> None:
        for name in ("packages.7x", "packages.6x"):
            pkgs = [
                line.split("#", 1)[0].strip()
                for line in (REPO / "config" / name).read_text(encoding="utf-8").splitlines()
            ]
            self.assertIn("luci-app-simadmin", pkgs, f"{name} 应默认包含 SimAdmin 短信/VoLTE")
        menu = json.loads((REPO / "files/usr/share/luci/menu.d/luci-app-simadmin.json").read_text(encoding="utf-8"))
        self.assertIn("admin/services/simadmin", menu)
        self.assertTrue((REPO / "files/www/luci-static/resources/view/simadmin/overview.js").is_file())
        for name in ("plugins.conf", "plugins-6x.conf"):
            sys.path.insert(0, str(SCRIPTS))
            import install_plugins  # type: ignore

            install_plugins.parse_plugins(REPO / "config" / name)
        plugins_all = install_plugins.parse_plugins(REPO / "config/plugins.conf")
        self.assertIn("luci-theme-7dollar", [p["name"] for p in plugins_all])
        plugins = install_plugins.parse_plugins(REPO / "config/plugins-6x.conf")
        self.assertEqual([p["name"] for p in plugins], ["luci-app-simadmin"])
        self.assertEqual(plugins[0]["subdir"], "utils/luci-app-simadmin")

    def test_patch_plugins_disables_ut_precompile_for_7dollar(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "package"
            theme = dest / "luci-theme-7dollar"
            theme.mkdir(parents=True)
            mk = theme / "Makefile"
            mk.write_text(
                "LUCI_DEPENDS:=+luci-base\nLUCI_MINIFY_CSS:=0\nLUCI_MINIFY_JS:=0\n\n"
                "include $(TOPDIR)/feeds/luci/luci.mk\n",
                encoding="utf-8")
            res = run_py("patch_plugins.py", "--dest", str(dest))
            self.assertEqual(res.returncode, 0, res.stderr)
            text = mk.read_text(encoding="utf-8")
            self.assertIn("LUCI_MINIFY_UT:=0", text)
            self.assertLess(text.index("LUCI_MINIFY_UT:=0"), text.index("include $(TOPDIR)"))
            self.assertEqual(text.count("LUCI_MINIFY_UT:=0"), 1)
            # 再次运行应保持幂等
            res = run_py("patch_plugins.py", "--dest", str(dest))
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(mk.read_text(encoding="utf-8"), text)

    def test_parse_and_install_local_plugin(self) -> None:
        sys.path.insert(0, str(SCRIPTS))
        import install_plugins  # type: ignore

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "src"
            pkg = src / "luci-app-demo"
            pkg.mkdir(parents=True)
            (pkg / "Makefile").write_text("include $(TOPDIR)/rules.mk\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=str(src), check=True)
            subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=str(src), check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=str(src), check=True)
            subprocess.run(["git", "add", "."], cwd=str(src), check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=str(src), check=True)
            conf = root / "plugins.conf"
            conf.write_text(f"# comment\nluci-app-demo|file://{src}|master|luci-app-demo\n", encoding="utf-8")
            dest = root / "package"
            dest.mkdir()
            res = run_py("install_plugins.py", "--config", str(conf), "--dest", str(dest), "--work-dir", str(root / "work"))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertTrue((dest / "luci-app-demo/Makefile").is_file())
            self.assertFalse((dest / "luci-app-demo/.git").exists())

            conf.write_text("bad name|https://example.invalid/x.git||\n", encoding="utf-8")
            res = run_py("install_plugins.py", "--config", str(conf), "--dest", str(dest), "--work-dir", str(root / "work"))
            self.assertNotEqual(res.returncode, 0)


class MaintenanceTests(unittest.TestCase):
    def _copy_config(self, ws: Path) -> None:
        shutil.copytree(REPO / "config", ws / "config")
        (ws / "overlay/msm89xx").mkdir(parents=True)
        (ws / "overlay/msm89xx/PROVENANCE.md").write_text(
            "# 来源\n\n- 来源提交：`" + "0" * 40 + "`（2026-01-01）\n", encoding="utf-8")

    def test_parse_kernel_meta_and_build_plan(self) -> None:
        sys.path.insert(0, str(SCRIPTS))
        import check_upstreams  # type: ignore

        self.assertEqual(
            check_upstreams.parse_kernel_meta("LINUX_VERSION-6.18 = .35\nLINUX_KERNEL_HASH-6.18.35 = " + "a" * 64 + "\n", "6.18"),
            ("6.18.35", "a" * 64),
        )
        self.assertEqual(
            check_upstreams.parse_kernel_meta("LINUX_VERSION-6.18 = \nLINUX_KERNEL_HASH-6.18 = " + "b" * 64 + "\n", "6.18"),
            ("6.18", "b" * 64),
        )
        sums = check_upstreams.parse_sums(
            "cc" * 32 + "  linux-7.4.3.tar.xz\n" + "dd" * 32 + "  linux-7.4.tar.xz\n")
        self.assertEqual(check_upstreams.latest_74(sums), ("7.4.3", "cc" * 32))

        current = {
            "OFFICIAL_REPO": "https://example.invalid/o.git", "OFFICIAL_REF": "1" * 40,
            "LKIUYU_REPO": "https://example.invalid/l.git", "LKIUYU_REF": "2" * 40,
            "OVERLAY_REPO": "https://example.invalid/a.git", "OVERLAY_REF": "3" * 40,
            "KERNELS": {
                "7.4": {"version": "7.4", "sha256": "d" * 64},
                "6.18": {"version": "6.18.35", "sha256": "a" * 64},
                "6.12": {"version": "6.12.93", "sha256": "e" * 64},
            },
        }
        plan = check_upstreams.build_plan(
            current, "9" * 40, "2" * 40, "3" * 40,
            ("7.4.3", "c" * 64), ("6.18.36", "f" * 64), ("6.12.93", "e" * 64))
        self.assertTrue(plan["has_updates"])
        self.assertTrue(plan["official"]["changed"])
        self.assertFalse(plan["lkiuyu"]["changed"])
        self.assertTrue(plan["kernels"]["7.4"]["changed"])
        self.assertTrue(plan["kernels"]["6.18"]["changed"])
        self.assertFalse(plan["kernels"]["6.12"]["changed"])
        summary = check_upstreams.render_summary(plan)
        self.assertIn("🔄 有更新", summary)
        self.assertIn("Linux 7.4", summary)

    def test_run_check_with_injected_fetchers(self) -> None:
        sys.path.insert(0, str(SCRIPTS))
        import check_upstreams  # type: ignore

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            self._copy_config(ws)
            sha_map = {
                ("https://github.com/immortalwrt/immortalwrt.git", "refs/heads/master"): "a" * 40,
                ("https://github.com/lkiuyu/immortalwrt.git", "refs/heads/master"): "b" * 40,
                ("https://github.com/xuxin1955/Actions.git", "refs/heads/main"): "c" * 40,
            }
            def fake_ls(repo: str, ref: str) -> str:
                return sha_map[(repo, ref)]
            def fake_fetch(url: str) -> str:
                if url.endswith("sha256sums.asc"):
                    return "d" * 64 + "  linux-7.4.2.tar.xz\n"
                if url.endswith("kernel-6.18"):
                    return "LINUX_VERSION-6.18 = .40\nLINUX_KERNEL_HASH-6.18.40 = " + "e" * 64 + "\n"
                if url.endswith("kernel-6.12"):
                    return "LINUX_VERSION-6.12 = .93\nLINUX_KERNEL_HASH-6.12.93 = 492648a87c0b69c5ac7f43be64792b9000e3439550d4e82e4a14710c49094fa3\n"
                raise AssertionError(url)
            plan = check_upstreams.run_check(ws, sums_url="https://example.invalid/sha256sums.asc",
                                             fetch_text_fn=fake_fetch, ls_remote_fn=fake_ls)
            self.assertTrue(plan["has_updates"])
            self.assertEqual(plan["kernels"]["7.4"]["latest"], "7.4.2")
            self.assertEqual(plan["kernels"]["6.18"]["latest"], "6.18.40")
            self.assertFalse(plan["kernels"]["6.12"]["changed"])

    def test_apply_plan_updates_configs_and_overlay(self) -> None:
        sys.path.insert(0, str(SCRIPTS))
        import apply_updates  # type: ignore

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            self._copy_config(ws)
            new_sha = "c" * 40
            # Build a fake upstream archive with CRLF content.
            archive = ws / "overlay.tar.gz"
            with tarfile.open(archive, "w:gz") as tf:
                def add(name: str, content: bytes) -> None:
                    info = tarfile.TarInfo(name)
                    info.size = len(content)
                    tf.addfile(info, io.BytesIO(content))
                add(f"Actions-{new_sha}/scripts/msm89xx/target/linux/msm89xx/Makefile", b"KERNEL_PATCHVER:=7.4\r\n")
                add(f"Actions-{new_sha}/scripts/msm89xx/patches/001-test.patch", b"--- a/x\r\n+++ b/x\r\n")
                add(f"Actions-{new_sha}/scripts/msm89xx/feeds.conf.default", b"ignored\n")
                add(f"Actions-{new_sha}/README.md", b"ignored\n")
            plan = {
                "has_updates": True,
                "official": {"repo": "https://example.invalid/o.git", "current": "1" * 40, "latest": "2" * 40, "changed": True},
                "lkiuyu": {"repo": "https://example.invalid/l.git", "current": "3" * 40, "latest": "4" * 40, "changed": True},
                "overlay": {"repo": "https://example.invalid/a.git", "current": "5" * 40, "latest": new_sha, "changed": True},
                "kernels": {
                    "7.4": {"current": "7.4", "latest": "7.4.2", "sha256": "d" * 64, "changed": True},
                    "6.18": {"current": "6.18.35", "latest": "6.18.40", "sha256": "e" * 64, "changed": True},
                    "6.12": {"current": "6.12.93", "latest": "6.12.93", "sha256": "f" * 64, "changed": False},
                },
            }
            apply_updates.apply_plan(ws, plan, archive_path=archive)
            upstreams = (ws / "config/upstreams.conf").read_text(encoding="utf-8")
            self.assertIn("OFFICIAL_REF=" + "2" * 40, upstreams)
            self.assertIn("LKIUYU_REF=" + "4" * 40, upstreams)
            self.assertIn("OVERLAY_REF=" + new_sha, (ws / "config/overlay.conf").read_text(encoding="utf-8"))
            kernels = json.loads((ws / "config/kernels.json").read_text(encoding="utf-8"))
            self.assertEqual(kernels["7.4"]["version"], "7.4.2")
            self.assertEqual(kernels["6.18"]["version"], "6.18.40")
            self.assertEqual(kernels["6.12"]["version"], "6.12.93")
            self.assertEqual((ws / "overlay/msm89xx/target/linux/msm89xx/Makefile").read_bytes(), b"KERNEL_PATCHVER:=7.4\n")
            self.assertTrue((ws / "overlay/msm89xx/patches/001-test.patch").is_file())
            self.assertFalse((ws / "overlay/msm89xx/feeds.conf.default").exists())
            self.assertIn(new_sha, (ws / "overlay/msm89xx/PROVENANCE.md").read_text(encoding="utf-8"))


class ResolveDepsTests(unittest.TestCase):
    PACKAGEINFO = """Package: luci-app-demo
Section: luci
Depends: +libc +luci-base +kmod-demo +PACKAGE_OPT:extra-opt +@BUSYBOX_CONFIG_X +!SELINUX:procd +app-with-builtin
Kernel-Config: 
@@
 demo

Package: libc
Section: libs
Depends: 
@@

Package: luci-base
Section: luci
Depends: +libc +ip
@@

Package: kmod-demo
Section: kernel
Depends: +kmod-core
Kernel-Config: CONFIG_DEMO
@@

Package: kmod-core
Section: kernel
Depends: 
Kernel-Config: CONFIG_CORE
@@

Package: kmod-builtin
Section: kernel
Depends: 
Kernel-Config: CONFIG_BUILTIN=y
@@

Package: app-with-builtin
Section: utils
Depends: +kmod-builtin
@@

Package: ip-tiny
Section: network
Provides: ip
Depends: 
@@

Package: ip-full
Section: network
Provides: ip
Depends: 
@@

Package: extra-opt
Section: utils
Depends: 
@@

Package: procd
Section: base-system
Depends: 
@@

Package: broken
Section: utils
Depends: +no-such-pkg
@@
"""

    def _ws(self, td: str) -> Path:
        ws = Path(td) / "ws"
        (ws / "openwrt/tmp").mkdir(parents=True)
        (ws / "openwrt/target/linux/msm89xx").mkdir(parents=True)
        (ws / "openwrt/target/linux/generic").mkdir(parents=True)
        (ws / "openwrt/tmp/.packageinfo").write_text(self.PACKAGEINFO, encoding="utf-8")
        (ws / "openwrt/target/linux/msm89xx/config-7.3").write_text("CONFIG_BUILTIN=y\n", encoding="utf-8")
        (ws / "openwrt/target/linux/generic/config-7.3").write_text("CONFIG_OTHER=y\n", encoding="utf-8")
        (ws / "openwrt/.config").write_text(
            "CONFIG_PACKAGE_luci-app-demo=y\nCONFIG_PACKAGE_libc=y\n"
            "CONFIG_PACKAGE_luci-base=y\nCONFIG_PACKAGE_kmod-demo=y\nCONFIG_PACKAGE_procd=y\n",
            encoding="utf-8")
        (ws / "build/meta").mkdir(parents=True)
        (ws / "build/meta/requested-packages.json").write_text(json.dumps({
            "device": "jz02v10", "source": "official", "series": "7.3",
            "add": ["luci-app-demo", "kmod-builtin"],
            "explicit_add": ["luci-app-demo"], "remove": [],
        }), encoding="utf-8")
        return ws

    def test_closure_selects_packages_kmods_and_virtual_provider(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = self._ws(td)
            res = run_py("resolve_deps.py", "--workspace", str(ws), "--series", "7.3")
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            cfg = (ws / "openwrt/.config").read_text(encoding="utf-8")
            for pkg in ("kmod-core", "ip-full", "app-with-builtin", "extra-opt"):
                if pkg == "extra-opt":
                    continue
                self.assertIn(f"CONFIG_PACKAGE_{pkg}=y", cfg)
            self.assertNotIn("CONFIG_PACKAGE_extra-opt=y", cfg)
            self.assertNotIn("CONFIG_PACKAGE_kmod-builtin=y", cfg)
            resolved = json.loads((ws / "build/meta/resolved-packages.json").read_text(encoding="utf-8"))
            self.assertEqual(resolved["builtin_satisfied"], ["kmod-builtin"])
            self.assertIn("kmod-demo", resolved["kmods"])
            self.assertIn("kmod-core", resolved["kmods"])
            self.assertIn("app-with-builtin", resolved["dependencies"])
            self.assertEqual(resolved["virtual_providers"].get("ip"), "ip-full")
            self.assertIn("kmod-demo", resolved["required"])
            self.assertNotIn("kmod-builtin", resolved["required"])
            self.assertEqual(resolved["missing"], [])
            self.assertEqual(resolved["kmod_kconfig"]["kmod-demo"], ["CONFIG_DEMO"])

    def test_conditional_dependency_selected_when_condition_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = self._ws(td)
            cfg_path = ws / "openwrt/.config"
            cfg_path.write_text(cfg_path.read_text(encoding="utf-8") + "CONFIG_PACKAGE_OPT=y\n", encoding="utf-8")
            res = run_py("resolve_deps.py", "--workspace", str(ws), "--series", "7.3")
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("CONFIG_PACKAGE_extra-opt=y", cfg_path.read_text(encoding="utf-8"))

    def test_missing_dependency_and_blocked_remove_fail(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = self._ws(td)
            meta_path = ws / "build/meta/requested-packages.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["add"] = ["broken"]
            meta["explicit_add"] = ["broken"]
            meta_path.write_text(json.dumps(meta), encoding="utf-8")
            res = run_py("resolve_deps.py", "--workspace", str(ws), "--series", "7.3")
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("no-such-pkg", res.stderr)

        with tempfile.TemporaryDirectory() as td:
            ws = self._ws(td)
            meta_path = ws / "build/meta/requested-packages.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["remove"] = ["kmod-demo"]
            meta_path.write_text(json.dumps(meta), encoding="utf-8")
            res = run_py("resolve_deps.py", "--workspace", str(ws), "--series", "7.3")
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("kmod-demo", res.stderr)


class VerifyManifestTests(unittest.TestCase):
    def _ws(self, td: str) -> tuple[Path, Path]:
        ws = Path(td) / "ws"
        (ws / "build/meta").mkdir(parents=True)
        (ws / "build/meta/resolved-packages.json").write_text(json.dumps({
            "required": ["luci-app-demo", "kmod-demo", "kmod-builtin", "libcurl"],
            "builtin_satisfied": [],
            "kmod_kconfig": {"kmod-demo": ["CONFIG_DEMO"], "kmod-builtin": ["CONFIG_BUILTIN"]},
        }), encoding="utf-8")
        kdir = ws / "openwrt/build_dir/target-aarch64_generic_musl/linux-msm89xx_msm8916/linux-7.3.11"
        kdir.mkdir(parents=True)
        (kdir / ".config").write_text("CONFIG_BUILTIN=y\nCONFIG_DEMO=m\n", encoding="utf-8")
        bin_dir = ws / "bin"
        bin_dir.mkdir()
        (bin_dir / "immortalwrt-msm89xx-msm8916-openstick-jz02v10.manifest").write_text(
            "luci-app-demo - 1.0\nkmod-demo - 7.3.11-r1\nlibcurl4 - 8.24.0-r1\nbase-files - 1\n",
            encoding="utf-8")
        return ws, bin_dir

    def test_all_required_packages_present_including_builtin_kmod(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws, bin_dir = self._ws(td)
            res = run_py("verify_manifest.py", "--workspace", str(ws), "--bin-dir", str(bin_dir),
                         "--kernel-version", "7.3.11")
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("校验通过", res.stdout)
            check = json.loads((ws / "build/meta/manifest-check.json").read_text(encoding="utf-8"))
            self.assertEqual(check["builtin_in_kernel"], ["kmod-builtin"])
            self.assertEqual(check["abi_matched"], {"libcurl": "libcurl4"})
            self.assertEqual(check["missing"], [])

    def test_missing_package_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws, bin_dir = self._ws(td)
            manifest = bin_dir / "immortalwrt-msm89xx-msm8916-openstick-jz02v10.manifest"
            manifest.write_text("base-files - 1\n", encoding="utf-8")
            res = run_py("verify_manifest.py", "--workspace", str(ws), "--bin-dir", str(bin_dir),
                         "--kernel-version", "7.3.11")
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("luci-app-demo", res.stderr)
            self.assertIn("kmod-demo", res.stderr)
            self.assertIn("libcurl", res.stderr)
            self.assertNotIn("kmod-builtin", res.stderr)


class _FakeGitHubState:
    def __init__(self) -> None:
        self.releases: dict[str, dict] = {}
        self.uploads: dict[int, bytes] = {}
        self.next_release_id = 1
        self.next_asset_id = 1


class _FakeGitHubHandler(http.server.BaseHTTPRequestHandler):
    state: _FakeGitHubState

    def log_message(self, *args) -> None:  # noqa: ANN002
        pass

    def _json(self, code: int, obj: dict | list) -> None:
        data = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def _release(self, release_id: int) -> dict | None:
        return next((r for r in self.state.releases.values() if r["id"] == release_id), None)

    def _public(self, rel: dict) -> dict:
        return {k: rel[k] for k in ("id", "tag_name", "name", "body")}

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path.startswith("/repos/o/r/releases/tags/"):
            tag = urllib.parse.unquote(path.rsplit("/", 1)[1])
            rel = self.state.releases.get(tag)
            if not rel:
                self._json(404, {"message": "Not Found"})
            else:
                self._json(200, self._public(rel))
        elif re.match(r"^/repos/o/r/releases/\d+/assets$", path):
            rel = self._release(int(path.split("/")[5]))
            if not rel:
                self._json(404, {"message": "Not Found"})
            else:
                self._json(200, [{"id": a["id"], "name": a["name"], "size": a["size"]} for a in rel["assets"]])
        elif re.match(r"^/repos/o/r/releases/assets/\d+$", path):
            asset_id = int(path.rsplit("/", 1)[1])
            data = self.state.uploads.get(asset_id)
            if data is None:
                self._json(404, {"message": "Not Found"})
            else:
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        else:
            self._json(404, {"message": "Not Found"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path, query = parsed.path, urllib.parse.parse_qs(parsed.query)
        body = self._body()
        if path == "/repos/o/r/releases":
            payload = json.loads(body.decode("utf-8"))
            tag = payload["tag_name"]
            if tag in self.state.releases:
                self._json(422, {"message": "already_exists"})
                return
            rel = {
                "id": self.state.next_release_id, "tag_name": tag,
                "name": payload.get("name", ""), "body": payload.get("body", ""), "assets": [],
            }
            self.state.next_release_id += 1
            self.state.releases[tag] = rel
            self._json(201, self._public(rel))
        elif re.match(r"^/repos/o/r/releases/\d+/assets$", path):
            rel = self._release(int(path.split("/")[5]))
            if not rel:
                self._json(404, {"message": "Not Found"})
                return
            name = query.get("name", [""])[0]
            if any(a["name"] == name for a in rel["assets"]):
                self._json(422, {"message": "already_exists"})
                return
            asset = {"id": self.state.next_asset_id, "name": name, "size": len(body)}
            self.state.next_asset_id += 1
            rel["assets"].append(asset)
            self.state.uploads[asset["id"]] = body
            self._json(201, asset)
        else:
            self._json(404, {"message": "Not Found"})

    def do_PATCH(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        m = re.match(r"^/repos/o/r/releases/(\d+)$", path)
        rel = self._release(int(m.group(1))) if m else None
        if not rel:
            self._json(404, {"message": "Not Found"})
            return
        payload = json.loads(self._body().decode("utf-8"))
        rel["body"] = payload.get("body", rel["body"])
        rel["name"] = payload.get("name", rel["name"])
        self._json(200, self._public(rel))

    def do_DELETE(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        m = re.match(r"^/repos/o/r/releases/assets/(\d+)$", path)
        if not m:
            self._json(404, {"message": "Not Found"})
            return
        asset_id = int(m.group(1))
        for rel in self.state.releases.values():
            rel["assets"] = [a for a in rel["assets"] if a["id"] != asset_id]
        self.state.uploads.pop(asset_id, None)
        self.send_response(204)
        self.end_headers()


class PublishReleaseTests(unittest.TestCase):
    def _dist(self, root: Path, date: str, kernel: str) -> Path:
        d = root / f"dist-{kernel}-{date}"
        d.mkdir(parents=True)
        prefix = f"immortalwrt-{date}-msm89xx-msm8916-openstick-jz02v10-linux-{kernel}"
        (d / f"{prefix}-squashfs-sysupgrade.bin").write_bytes(b"U" * 16)
        (d / f"{prefix}-flash-edl.zip").write_bytes(b"Z" * 8)
        (d / f"{prefix}-BUILD-INFO.txt").write_text("info\n", encoding="utf-8")
        meta = {
            "device": "jz02v10", "kernel_version": kernel,
            "kernel_series": kernel.rsplit(".", 1)[0], "kernel_source": "official",
            "upstream_commit": "a" * 40, "build_time": "2026-12-30 10:00:00 +0800",
            "prefix": prefix, "sysupgrade": f"{prefix}-squashfs-sysupgrade.bin",
            "flash_zip": f"{prefix}-flash-edl.zip", "init_summary": "管理地址: http://192.168.10.1/",
            "packages": {
                "explicit_add": ["luci-app-ttyd"], "dependencies": ["kmod-tun"],
                "kmods": ["kmod-tun"], "builtin_satisfied": [], "remove": [],
            },
        }
        (d / f"{prefix}-meta.json").write_text(json.dumps(meta), encoding="utf-8")
        return d

    def test_compose_body_groups_and_sorts_kernels(self) -> None:
        sys.path.insert(0, str(SCRIPTS))
        import publish_release  # type: ignore

        metas = [
            {"kernel_version": "7.4", "kernel_series": "7.4", "kernel_source": "official",
             "upstream_commit": "b" * 40, "build_time": "2026-12-30 11:00:00 +0800",
             "prefix": "immortalwrt-12.30.2026-msm89xx-msm8916-openstick-jz02v10-linux-7.4",
             "sysupgrade": "f-7.4", "flash_zip": "z-7.4", "init_summary": "管理地址: http://192.168.10.1/",
             "packages": {"explicit_add": ["luci-app-ttyd"], "dependencies": ["kmod-tun"], "kmods": ["kmod-tun"]}},
            {"kernel_version": "7.3.11", "kernel_series": "7.3", "kernel_source": "official",
             "upstream_commit": "a" * 40, "build_time": "2026-12-30 10:00:00 +0800",
             "prefix": "immortalwrt-12.30.2026-msm89xx-msm8916-openstick-jz02v10-linux-7.3.11",
             "sysupgrade": "f-7.3", "flash_zip": "z-7.3", "init_summary": "管理地址: http://192.168.10.1/",
             "packages": {"explicit_add": ["luci-app-ttyd"], "dependencies": ["kmod-tun"], "kmods": ["kmod-tun"]}},
        ]
        assets = [
            {"name": "immortalwrt-12.30.2026-msm89xx-msm8916-openstick-jz02v10-linux-7.4-squashfs-sysupgrade.bin", "size": 2048},
            {"name": "immortalwrt-12.30.2026-msm89xx-msm8916-openstick-jz02v10-linux-7.3.11-squashfs-sysupgrade.bin", "size": 1024},
        ]
        body = publish_release.compose_release_body("jz02v10", metas, assets)
        self.assertLess(body.index("## Linux 7.3.11"), body.index("## Linux 7.4"))
        self.assertIn("immortalwrt-12.30.2026-msm89xx-msm8916-openstick-jz02v10-linux-7.3.11-squashfs-sysupgrade.bin", body)
        self.assertIn("自动补齐依赖（1 个，其中 kmod 1 个）", body)
        self.assertIn("本 Release 按**机型**聚合", body)

    def test_publish_merges_kernels_into_one_release_and_replaces_old_build(self) -> None:
        state = _FakeGitHubState()
        _FakeGitHubHandler.state = state
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FakeGitHubHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                d7311 = self._dist(root, "12.30.2026", "7.3.11")
                d74 = self._dist(root, "12.30.2026", "7.4")
                common = ["--repo", "o/r", "--token", "test-token", "--api-url", base, "--upload-url", base]
                res = run_py("publish_release.py", "--dist", str(d7311), "--device", "jz02v10",
                             "--kernel-version", "7.3.11", *common)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                res = run_py("publish_release.py", "--dist", str(d74), "--device", "jz02v10",
                             "--kernel-version", "7.4", *common)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertEqual(list(state.releases), ["msm8916-jz02v10"])
                rel = state.releases["msm8916-jz02v10"]
                names = {a["name"] for a in rel["assets"]}
                self.assertIn("immortalwrt-12.30.2026-msm89xx-msm8916-openstick-jz02v10-linux-7.3.11-squashfs-sysupgrade.bin", names)
                self.assertIn("immortalwrt-12.30.2026-msm89xx-msm8916-openstick-jz02v10-linux-7.4-squashfs-sysupgrade.bin", names)
                self.assertIn("## Linux 7.3.11", rel["body"])
                self.assertIn("## Linux 7.4", rel["body"])

                # Rebuild 7.3.11 on a later date: old 7.3.11 assets replaced, 7.4 untouched.
                d7311_new = self._dist(root, "12.31.2026", "7.3.11")
                res = run_py("publish_release.py", "--dist", str(d7311_new), "--device", "jz02v10",
                             "--kernel-version", "7.3.11", *common)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertEqual(list(state.releases), ["msm8916-jz02v10"])
                rel = state.releases["msm8916-jz02v10"]
                names = {a["name"] for a in rel["assets"]}
                self.assertIn("immortalwrt-12.31.2026-msm89xx-msm8916-openstick-jz02v10-linux-7.3.11-squashfs-sysupgrade.bin", names)
                self.assertNotIn("immortalwrt-12.30.2026-msm89xx-msm8916-openstick-jz02v10-linux-7.3.11-squashfs-sysupgrade.bin", names)
                self.assertIn("immortalwrt-12.30.2026-msm89xx-msm8916-openstick-jz02v10-linux-7.4-squashfs-sysupgrade.bin", names)
                self.assertIn("12.31.2026-msm89xx-msm8916-openstick-jz02v10-linux-7.3.11", rel["body"])
                self.assertNotIn("12.30.2026-msm89xx-msm8916-openstick-jz02v10-linux-7.3.11", rel["body"])
                self.assertIn("## Linux 7.4", rel["body"])
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
