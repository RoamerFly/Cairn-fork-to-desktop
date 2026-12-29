import base64
import hashlib
import json
import os
import tempfile
import threading
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from contest import ContestNotebook


class PythonRuns(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        env = patch.dict(os.environ, {"CAIRN_DESKTOP_STORAGE_ROOT": root.name, "TEST_SECRET": "private"})
        env.start()
        self.addCleanup(env.stop)
        self.book = ContestNotebook()
        self.qid = self.book.handle({"action":"create","title":"测试"}, "", "")["id"]

    def call(self, action, **kw):
        return self.book.handle(dict(action=action, id=self.qid, **kw), "", "")

    def test_record_and_export(self):
        raw = "四".encode()
        q = self.call("import", name="数据.txt", data=base64.b64encode(raw).decode())
        fid = q["events"][-1]["file"]["id"]
        source = ("import os, sys\nassert 'TEST_SECRET' not in os.environ\n"
                  "print(input(),sys.argv[1],open(sys.argv[2], encoding='utf8').read())\n")
        first = self.call("python_run", code=source, file_id=fid, args="三 三", stdin="二\n")["events"][-1]
        self.assertEqual(first["fields"]["status"], "exit 0", first["fields"]["stderr"])
        self.assertEqual(first["fields"]["stdout"], "二 三 三 四\n")
        self.assertIn(hashlib.sha256(raw).hexdigest(), first["fields"]["input"])
        self.assertIn("Python ", first["fields"]["dependencies"])
        self.assertEqual(first["code_sha256"], hashlib.sha256(source.encode()).hexdigest())
        self.call("python_run", code="print(1 / 0)")
        last = self.call("read")["events"][-1]
        self.assertEqual(last["revision"], 2)
        self.assertIn("ZeroDivisionError", last["fields"]["stderr"])
        with ZipFile(self.call("agent_all", zip=True, originals=True)["path"]) as z:
            self.assertEqual(z.read("Q001/runs/V001.py"), source.encode())
            self.assertEqual(json.loads(z.read("Q001/runs/V001.json"))["fields"]["stdin"], "二\n")
            self.assertIn("Python ", z.read("Q001/runs/V002-environment.txt").decode())
            self.assertIsNone(z.testzip())

    def test_bounds(self):
        with self.assertRaises(ValueError):
            self.call("python_run", code=" ")
        with self.assertRaises(ValueError):
            self.call("python_run", code="pass", file_id="../no")
        with patch("python_runner.STREAM_LIMIT", 32):
            result = self.call("python_run", code="print('X'*300)")
            self.assertEqual(result["events"][-1]["fields"]["status"], "输出超限")
        with patch("python_runner.TIMEOUT", .2):
            result = self.call("python_run", code="import time; time.sleep(5)")
            self.assertEqual(result["events"][-1]["fields"]["status"], "运行超时")

    def test_stop(self):
        started = threading.Event()
        import python_runner
        original = python_runner.execute

        def execute(*args):
            started.set()
            return original(*args)

        with patch("python_runner.execute", execute):
            worker = threading.Thread(target=lambda: self.call("python_run",code="import time; time.sleep(8)"))
            worker.start()
            self.assertTrue(started.wait(3))
            with self.assertRaises(ValueError):
                self.call("python_run",code="pass")
            with self.assertRaisesRegex(ValueError, "正在运行 Python"):
                self.call("export_all")
            self.call("python_stop")
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.call("read")["events"][-1]["fields"]["status"],"已停止")

    def test_environment_check_failures_are_reported_in_chinese(self):
        import subprocess
        with patch("python_runner.subprocess.run",
                   side_effect=subprocess.TimeoutExpired(cmd="python", timeout=10)):
            result = self.call("python_run", code="print(1)")
        fields = result["events"][-1]["fields"]
        self.assertEqual(fields["status"], "启动失败")
        self.assertIn("环境检查超时", fields["stderr"])
        with patch("python_runner.subprocess.run", side_effect=OSError("no python")):
            result = self.call("python_run", code="print(1)")
        fields = result["events"][-1]["fields"]
        self.assertEqual(fields["status"], "启动失败")
        self.assertIn("无法启动 Python 解释器", fields["stderr"])
