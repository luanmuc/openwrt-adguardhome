#!/usr/bin/env python3
"""本仓修复的回归：keep.d 只读回退、内核缺失不谎报成功、接口粒度劫持、定时任务标记。"""

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INIT_PATH = ROOT / "root" / "etc" / "init.d" / "AdGuardHome"
BACKUP_PATH = ROOT / "root" / "usr" / "share" / "AdGuardHome" / "core_backup.sh"
TPL_PATH = ROOT / "root" / "usr" / "share" / "AdGuardHome" / "adguardhome.nft.tpl"
KEEP_PATH = ROOT / "root" / "lib" / "upgrade" / "keep.d" / "luci-app-adguardhome"
CONFIG_PATH = ROOT / "root" / "etc" / "config" / "AdGuardHome"

INIT = INIT_PATH.read_text(encoding="utf-8")
BACKUP = BACKUP_PATH.read_text(encoding="utf-8")
TPL = TPL_PATH.read_text(encoding="utf-8")
KEEP = KEEP_PATH.read_text(encoding="utf-8")
CONFIG = CONFIG_PATH.read_text(encoding="utf-8")


def extract_function(name, source):
    match = re.search(rf"^{re.escape(name)}\(\) \{{\n(?P<body>.*?)^\}}", source, re.S | re.M)
    if not match:
        raise AssertionError(f"{name}() not found in source")
    return match.group("body")


def block_of(condition, source):
    """取出 init 里 if <condition>; then ... fi 的整块，用于断言分支行为。"""
    start = source.find(condition)
    if start < 0:
        raise AssertionError(f"condition not found: {condition}")
    head = source.rfind("\n", 0, start) + 1
    tail = source.find("\n    fi", start)
    if tail < 0:
        raise AssertionError(f"no matching fi for: {condition}")
    return source[head:tail]


class KeepDFallbackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.keepf = os.path.join(self.tmp.name, "keep")
        self.sysf = os.path.join(self.tmp.name, "sysupgrade.conf")

    def run_keep(self, path):
        body = extract_function("add_upgrade_keep", INIT)
        body = body.replace("/lib/upgrade/keep.d/luci-app-adguardhome", self.keepf)
        body = body.replace("/etc/sysupgrade.conf", self.sysf)
        script = "add_upgrade_keep() {\n" + body + "}\nadd_upgrade_keep " + path + "\n"
        return subprocess.run(["sh", "-c", script], capture_output=True, text=True, timeout=20)

    def seed(self, mode):
        with open(self.keepf, "w", encoding="utf-8") as handle:
            handle.write("/etc/AdGuardHome.yaml\n")
        os.chmod(self.keepf, mode)
        Path(self.sysf).write_text("", encoding="utf-8")

    def test_readonly_keepd_falls_back_to_sysupgrade_conf(self):
        # squashfs 只读层写 keep.d 必然失败，必须退回 /etc/sysupgrade.conf
        self.seed(0o444)
        result = self.run_keep("/opt/custom/AdGuardHome")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("/opt/custom/AdGuardHome", Path(self.sysf).read_text())
        self.assertNotIn("/opt/custom/AdGuardHome", Path(self.keepf).read_text())

    def test_readonly_keepd_fallback_is_idempotent(self):
        self.seed(0o444)
        for _ in range(2):
            self.assertEqual(self.run_keep("/opt/custom/AdGuardHome").returncode, 0)
        self.assertEqual(Path(self.sysf).read_text().count("/opt/custom/AdGuardHome"), 1)

    def test_writable_keepd_gets_the_entry(self):
        self.seed(0o644)
        self.assertEqual(self.run_keep("/opt/custom/AdGuardHome").returncode, 0)
        self.assertIn("/opt/custom/AdGuardHome", Path(self.keepf).read_text())
        self.assertNotIn("/opt/custom/AdGuardHome", Path(self.sysf).read_text())

    def test_static_keepd_still_covers_default_config(self):
        # 默认路径靠包内静态 keep.d，不能再靠运行时重定向写入
        self.assertIn("/etc/AdGuardHome.yaml", KEEP.splitlines())
        self.assertNotIn('> /lib/upgrade/keep.d/luci-app-adguardhome', INIT)


class MissingCoreTest(unittest.TestCase):
    def test_missing_core_reports_failure_not_success(self):
        # 内核没下载好时 exit 0 会让 procd 认为服务已起，respawn 也不会触发
        block = block_of('if [ ! -f "$binpath" ]; then', INIT)
        self.assertIn("return 1", block)
        self.assertNotIn("exit 0", block)
        self.assertIn("update_core.sh", block)

    def test_missing_core_download_runs_detached(self):
        block = block_of('if [ ! -f "$binpath" ]; then', INIT)
        self.assertIn("</dev/null", block)
        self.assertIn("&", block)


class WorkdirDefaultTest(unittest.TestCase):
    def test_init_fallback_workdir_is_writable(self):
        # 兜底指向 /usr/bin 会让统计库写进 squashfs 只读层
        self.assertIn('workdir "/tmp/AdGuardHome"', INIT)
        self.assertNotIn('workdir "/usr/bin/AdGuardHome"', INIT)

    def test_backup_helper_uses_same_writable_default(self):
        self.assertIn("workdir:-/tmp/AdGuardHome", BACKUP)
        self.assertNotIn("workdir:-/usr/bin/AdGuardHome", BACKUP)


class InterfaceScopedRedirectTest(unittest.TestCase):
    def test_lan_ifname_generates_whitelist_exclusion(self):
        self.assertIn("lan_ifname", INIT)
        self.assertIn('iifname != {', INIT)

    def test_wan_list_is_read_as_list_not_single_value(self):
        # uci get 只返回 list 第一项，必须走 config_get
        self.assertNotIn("uci -q get AdGuardHome.AdGuardHome.wan_ifname", INIT)
        self.assertIn("config_get wan AdGuardHome wan_ifname", INIT)

    def test_template_keeps_single_placeholder(self):
        self.assertEqual(TPL.count("__AGH_WAN_RETURN_LINE__"), 1)

    def test_config_documents_lan_ifname(self):
        self.assertIn("lan_ifname", CONFIG)


class CronScheduleTest(unittest.TestCase):
    def test_both_schedules_are_marked_for_safe_removal(self):
        self.assertIn("luci-app-adguardhome:auto-backup", INIT)
        self.assertIn("luci-app-adguardhome:filter-sync", INIT)

    def test_cron_lines_carry_their_marker(self):
        body = extract_function("sync_cron", INIT)
        self.assertIn("# luci-app-adguardhome:auto-backup", body)
        self.assertIn("# luci-app-adguardhome:filter-sync", body)

    def test_cron_sync_runs_on_both_enabled_and_disabled(self):
        # 关服务时也要摘掉自己的 cron 行
        self.assertGreaterEqual(INIT.count("sync_cron"), 3)


if __name__ == "__main__":
    unittest.main()
