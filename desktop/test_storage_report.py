"""Storage usage summary and conservative temp cleanup checks."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import storage_report


class StorageReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.environment = patch.dict(os.environ, {"CAIRN_DESKTOP_STORAGE_ROOT": str(self.root)})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def old(self, *paths):
        stamp = time.time() - 48 * 3600
        for path in paths:
            os.utime(path, (stamp, stamp))

    def test_usage_uses_non_overlapping_categories_and_marks_stale_entries(self):
        data = self.root / "data"
        output = self.root / "output"
        (data / "contest" / "reports").mkdir(parents=True)
        stale = data / "contest" / "reports" / "stale.tmp"
        stale.write_bytes(b"a" * 20)
        (data / "contest" / "reports" / "fresh.tmp").write_bytes(b"b" * 5)
        (data / "contest" / "chat.json").write_bytes(b"c" * 30)
        (data / "dispatch.yaml").write_bytes(b"k" * 4)
        project = output / "p1"
        project.mkdir(parents=True)
        authorized_tmp = project / "authorized.tmp"
        authorized_tmp.write_bytes(b"d" * 7)
        stage = self.root / ".app.stage-abcd"
        stage.mkdir()
        (stage / "x").write_bytes(b"z" * 3)
        self.old(stale, authorized_tmp, stage)
        usage = storage_report.storage_usage()
        sizes = {item["key"]: item["bytes"] for item in usage["categories"]}
        # Config excludes contest and webview, so categories don't double count.
        self.assertEqual(sizes["contest"], 55)
        self.assertEqual(sizes["config"], 4)
        self.assertEqual(sizes["output"], 7)
        self.assertEqual(usage["total_bytes"], 66)
        self.assertEqual(usage["stale_temp"]["files"], 3)
        self.assertEqual(usage["stale_temp"]["bytes"], 30)

    def test_cleanup_removes_only_stale_application_temp_files(self):
        data = self.root / "data"
        contest = data / "contest" / "reports"
        contest.mkdir(parents=True)
        stale = contest / "stale.tmp"
        stale.write_bytes(b"a" * 20)
        fresh = contest / "fresh.tmp"
        fresh.write_bytes(b"b" * 5)
        chat = data / "contest" / "chat.json"
        chat.write_bytes(b"c" * 30)
        project = self.root / "output" / "p1"
        project.mkdir(parents=True)
        authorized_tmp = project / "authorized.tmp"
        authorized_tmp.write_bytes(b"d" * 7)
        workspace = project / "workspace"
        workspace.mkdir()
        innocent = workspace / "authorized.tmp"
        innocent.write_bytes(b"keep")
        stage = self.root / ".app.stage-old"
        stage.mkdir()
        (stage / "x").write_bytes(b"z" * 3)
        self.old(stale, authorized_tmp, innocent, stage)
        result = storage_report.cleanup_stale_temp()
        self.assertEqual(result, {"removed": 3, "bytes": 30, "failed": 0})
        self.assertFalse(stale.exists())
        self.assertFalse(authorized_tmp.exists())
        self.assertFalse(stage.exists())
        self.assertTrue(fresh.exists())
        self.assertTrue(chat.exists())
        self.assertTrue(innocent.exists())

    def test_recent_or_unowned_temp_files_are_never_touched(self):
        data = self.root / "data"
        data.mkdir()
        tmp = data / "dispatch.yaml.tmp"
        tmp.write_bytes(b"x")
        workspace_tmp = self.root / "output" / "p1" / "workspace" / "user.tmp"
        workspace_tmp.parent.mkdir(parents=True)
        workspace_tmp.write_bytes(b"user")
        self.old(workspace_tmp)
        self.assertEqual(storage_report.cleanup_stale_temp(), {"removed": 0, "bytes": 0, "failed": 0})
        self.assertTrue(tmp.exists())
        self.assertTrue(workspace_tmp.exists())
        usage = storage_report.storage_usage()
        self.assertEqual(usage["stale_temp"]["files"], 0)


if __name__ == "__main__":
    unittest.main()
