#!/usr/bin/env python3
"""Offline self-tests for the repository helper scripts (stdlib only)."""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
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
                         "--extra-packages", "luci-app-ttyd, luci-app-argon-config",
                         "--remove-packages", "luci-app-upnp")
            self.assertEqual(res.returncode, 0, res.stderr)
            cfg = (ws / "openwrt/.config").read_text(encoding="utf-8")
            self.assertIn("CONFIG_TARGET_msm89xx_msm8916_DEVICE_openstick-ufi003=y", cfg)
            self.assertNotIn("@DEVICE@", cfg)
            self.assertIn("CONFIG_PACKAGE_luci-app-ttyd=y", cfg)
            self.assertIn("CONFIG_PACKAGE_luci-app-simadmin=y", cfg)
            self.assertIn("# CONFIG_PACKAGE_luci-app-upnp is not set", cfg)
            self.assertIn("# CONFIG_DEFAULT_luci-app-upnp is not set", cfg)
            self.assertIn("# CONFIG_PACKAGE_kmod-fs-f2fs is not set", cfg)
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
            self.assertIn("CONFIG_PACKAGE_luci-theme-argon=y", cfg)
            res = run_py("configure_build.py", "verify", "--workspace", str(ws))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_conflicting_add_remove_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = self._workspace(td)
            res = run_py("configure_build.py", "prepare", "--workspace", str(ws), "--device", "jz02v10",
                         "--source", "official", "--series", "7.3",
                         "--extra-packages", "luci-app-ttyd", "--remove-packages", "luci-app-ttyd")
            self.assertNotEqual(res.returncode, 0)


class PackageFirmwareTests(unittest.TestCase):
    def test_collect_pad_zip_and_checksums(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            (ws / "build/meta").mkdir(parents=True)
            (ws / "build/meta/source.env").write_text(
                "UPSTREAM_REPO=https://example.invalid/repo\nUPSTREAM_COMMIT=abc123\n", encoding="utf-8")
            (ws / "build/init-summary.txt").write_text("管理地址: http://192.168.10.1/\nroot 密码: 已设置 (19 位)\n", encoding="utf-8")
            (ws / "build/meta/requested-packages.json").write_text(
                json.dumps({"add": ["luci-app-ttyd"], "remove": []}), encoding="utf-8")
            bin_dir = ws / "openwrt/bin/targets/msm89xx/msm8916"
            bin_dir.mkdir(parents=True)
            prefix = "immortalwrt-msm89xx-msm8916-openstick-jz02v10-squashfs"
            (bin_dir / f"{prefix}-boot.img").write_bytes(b"B" * 100)
            (bin_dir / f"{prefix}-system.img").write_bytes(b"S" * 200)
            (bin_dir / f"{prefix}-sysupgrade.bin").write_bytes(b"U" * 300)
            (bin_dir / "profiles.json").write_text("{}", encoding="utf-8")
            out = ws / "dist"
            res = run_py("package_firmware.py", "--workspace", str(ws), "--bin-dir", str(bin_dir), "--out", str(out),
                         "--device", "jz02v10", "--kernel-version", "7.3.11", "--kernel-series", "7.3",
                         "--kernel-source", "official", "--kernel-preset", "7.3.11")
            self.assertEqual(res.returncode, 0, res.stderr)
            zip_path = out / "flash-edl-jz02v10-linux-7.3.11.zip"
            self.assertTrue(zip_path.is_file())
            with zipfile.ZipFile(zip_path) as zf:
                self.assertEqual(len(zf.read("boot.img")), 512)
                self.assertEqual(len(zf.read("rootfs.img")), 512)
                self.assertEqual(zf.read("boot.img")[:100], b"B" * 100)
                self.assertEqual(set(zf.namelist()), {"boot.img", "rootfs.img", "README.txt", "SHA256SUMS.txt"})
            info = (out / "BUILD-INFO.txt").read_text(encoding="utf-8")
            self.assertIn("Linux 内核: 7.3.11", info)
            self.assertNotIn("ChangeMe", info)
            sums = {}
            for line in (out / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
                digest, name = line.split("  ", 1)
                sums[name] = digest
                self.assertEqual(hashlib.sha256((out / name).read_bytes()).hexdigest(), digest)
            self.assertIn(zip_path.name, sums)
            self.assertNotIn("SHA256SUMS.txt", sums)

    def test_6x_without_sysupgrade_succeeds(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            bin_dir = ws / "bin"
            bin_dir.mkdir(parents=True)
            prefix = "immortalwrt-msm89xx-msm8916-openstick-jz02v10-squashfs"
            (bin_dir / f"{prefix}-boot.img").write_bytes(b"B" * 64)
            (bin_dir / f"{prefix}-system.img").write_bytes(b"S" * 64)
            out = ws / "dist"
            res = run_py("package_firmware.py", "--workspace", str(ws), "--bin-dir", str(bin_dir),
                         "--out", str(out), "--device", "jz02v10", "--kernel-version", "6.18.35",
                         "--kernel-series", "6.18", "--kernel-source", "lkiuyu")
            self.assertEqual(res.returncode, 0, res.stderr)
            zip_path = out / "flash-images-jz02v10-linux-6.18.35.zip"
            self.assertTrue(zip_path.is_file())
            self.assertFalse((out / "flash-edl-jz02v10-linux-6.18.35.zip").exists())
            with zipfile.ZipFile(zip_path) as zf:
                self.assertEqual(set(zf.namelist()), {"boot.img", "system.img", "README.txt", "SHA256SUMS.txt"})
                self.assertEqual(zf.read("boot.img"), b"B" * 64)
                self.assertEqual(zf.read("system.img"), b"S" * 64)
            notes = (out / "release-notes.md").read_text(encoding="utf-8")
            self.assertIn("仅输出 boot.img / system.img", notes)
            self.assertIn("flash-images-jz02v10-linux-6.18.35.zip", notes)
            self.assertIn("仅输出 boot/system", (out / "BUILD-INFO.txt").read_text(encoding="utf-8"))

    def test_missing_firmware_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            bin_dir = ws / "bin"
            bin_dir.mkdir(parents=True)
            res = run_py("package_firmware.py", "--workspace", str(ws), "--bin-dir", str(bin_dir),
                         "--out", str(ws / "dist"), "--device", "jz02v10", "--kernel-version", "7.3.11",
                         "--kernel-series", "7.3", "--kernel-source", "official")
            self.assertNotEqual(res.returncode, 0)


class PluginParserTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
