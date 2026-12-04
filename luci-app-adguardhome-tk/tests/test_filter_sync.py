#!/usr/bin/env python3
"""过滤规则订阅刷新的合并语义：uci 托管条目前置，配置里手加的条目必须保留。"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "root" / "usr" / "share" / "AdGuardHome" / "refresh_filters.sh"

YAML = """filters:
  - enabled: true
    url: https://anti-ad.net/easylist.txt
    name: old-name-should-be-replaced
    id: 9
  - enabled: false
    url: https://manual.example.com/list.txt
    name: Manual List
    id: 10
whitelist_filters: []
user_rules: []
dns:
  port: 3053
"""

URLS = """AdGuardHome.AdGuardHome.filter_url='https://anti-ad.net/easylist.txt|anti-AD'
AdGuardHome.AdGuardHome.filter_url='https://adrules.top/dns.txt'
"""


class FilterSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        (self.work / "config.yaml").write_text(YAML, encoding="utf-8")
        (self.work / "urls").write_text(URLS, encoding="utf-8")

        bindir = self.work / "bin"
        bindir.mkdir()
        (bindir / "uci").write_text(
            "#!/bin/sh\n"
            'case "$*" in\n'
            '  "-q get AdGuardHome.AdGuardHome.filter_sync") echo 1 ;;\n'
            '  "-q get AdGuardHome.AdGuardHome.workdir") echo "$WORK" ;;\n'
            '  "-q get AdGuardHome.AdGuardHome.configpath") echo "$WORK/config.yaml" ;;\n'
            '  "-q show AdGuardHome.AdGuardHome.filter_url") cat "$WORK/urls" ;;\n'
            "  *) exit 0 ;;\n"
            "esac\n",
            encoding="utf-8",
        )
        (bindir / "logger").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        for item in bindir.iterdir():
            item.chmod(0o755)

        self.env = dict(os.environ, WORK=str(self.work), PATH=f"{bindir}:{os.environ['PATH']}")

    def run_sync(self):
        return subprocess.run(
            ["sh", str(SCRIPT)], env=self.env, capture_output=True, text=True, timeout=30
        )

    def entries(self):
        text = (self.work / "config.yaml").read_text(encoding="utf-8")
        block = text.split("filters:", 1)[1].split("whitelist_filters:", 1)[0]
        result, current = [], {}
        for line in block.splitlines():
            stripped = line.strip()
            if stripped.startswith("- enabled:"):
                if current:
                    result.append(current)
                current = {"enabled": stripped.split(":", 1)[1].strip()}
            elif stripped.startswith("url:"):
                current["url"] = stripped.split(":", 1)[1].strip().strip('"')
            elif stripped.startswith("name:"):
                current["name"] = stripped.split(":", 1)[1].strip().strip('"')
            elif stripped.startswith("id:"):
                current["id"] = int(stripped.split(":", 1)[1].strip())
        if current:
            result.append(current)
        return result

    def test_managed_entries_come_first(self):
        self.assertEqual(self.run_sync().returncode, 0)
        entries = self.entries()
        self.assertEqual(
            [e["url"] for e in entries[:2]],
            ["https://anti-ad.net/easylist.txt", "https://adrules.top/dns.txt"],
        )

    def test_manual_entry_is_kept_with_its_state(self):
        # 界面手加的条目不能被定时任务删掉，enabled=false 也要保持
        self.assertEqual(self.run_sync().returncode, 0)
        manual = [e for e in self.entries() if "manual.example.com" in e["url"]]
        self.assertEqual(len(manual), 1)
        self.assertEqual(manual[0]["enabled"], "false")
        self.assertEqual(manual[0]["name"], "Manual List")

    def test_managed_url_overrides_the_local_copy(self):
        # 同 url 的本地条目被 uci 版替代，不留下重名副本
        self.assertEqual(self.run_sync().returncode, 0)
        entries = self.entries()
        same = [e for e in entries if "anti-ad.net" in e["url"]]
        self.assertEqual(len(same), 1)
        self.assertNotIn("old-name-should-be-replaced", [e.get("name") for e in entries])

    def test_ids_are_unique_and_continuous(self):
        self.assertEqual(self.run_sync().returncode, 0)
        ids = [e["id"] for e in self.entries()]
        self.assertEqual(ids, list(range(1, len(ids) + 1)))

    def test_second_run_is_idempotent(self):
        self.assertEqual(self.run_sync().returncode, 0)
        first = (self.work / "config.yaml").read_text(encoding="utf-8")
        self.assertEqual(self.run_sync().returncode, 0)
        second = (self.work / "config.yaml").read_text(encoding="utf-8")
        self.assertEqual(first, second)

    def test_rest_of_the_config_is_untouched(self):
        self.assertEqual(self.run_sync().returncode, 0)
        text = (self.work / "config.yaml").read_text(encoding="utf-8")
        self.assertIn("whitelist_filters: []", text)
        self.assertIn("user_rules: []", text)
        self.assertIn("  port: 3053", text)

    def test_rotation_backup_written(self):
        self.assertEqual(self.run_sync().returncode, 0)
        backups = list(self.work.glob("config.yaml.bak.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), YAML)

    def test_empty_list_block_gets_replaced(self):
        # AdGuardHome 第一次启用时写的是 filters: []，原实现匹配不到、静默不生效
        (self.work / "config.yaml").write_text(
            "filters: []\nwhitelist_filters: []\ndns:\n  port: 3053\n", encoding="utf-8"
        )
        self.assertEqual(self.run_sync().returncode, 0)
        entries = self.entries()
        self.assertEqual(
            [e["url"] for e in entries],
            ["https://anti-ad.net/easylist.txt", "https://adrules.top/dns.txt"],
        )
        text = (self.work / "config.yaml").read_text(encoding="utf-8")
        self.assertIn("  port: 3053", text)

    def test_deeper_indented_entries_are_kept(self):
        # 手写的 4 空格缩进也要能解析，否则保留条目会被当成不存在而丢掉
        (self.work / "config.yaml").write_text(
            "filters:\n"
            "    - enabled: true\n"
            "      url: https://manual2.example.com/x.txt\n"
            "      name: Deep Indent\n"
            "whitelist_filters: []\n",
            encoding="utf-8",
        )
        self.assertEqual(self.run_sync().returncode, 0)
        manual = [e for e in self.entries() if "manual2" in e["url"]]
        self.assertEqual(len(manual), 1, self.entries())
        self.assertEqual(manual[0]["name"], "Deep Indent")


if __name__ == "__main__":
    unittest.main()
