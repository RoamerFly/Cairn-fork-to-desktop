"""Desktop control operations with fake Docker calls and no external requests."""

import os
import json
import subprocess
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from core import WORKER_IMAGE, data_root, runtime_root
from web_service import DesktopService


class DesktopServiceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.environment = patch.dict(os.environ, {"CAIRN_DESKTOP_STORAGE_ROOT": self.temporary.name})
        self.environment.start()
        runtime_root().mkdir(parents=True)
        shutil.copyfile(Path(__file__).resolve().parents[1] / "dispatch.deepseek-codex.example.yaml",
                        runtime_root() / "dispatch.deepseek-codex.example.yaml")
        self.service = DesktopService()

    def tearDown(self):
        self.environment.stop()
        self.temporary.cleanup()

    def test_saved_key_reused_and_status_never_returns_secret(self):
        self.service.save({"api_key": "sk-fixture-secret", "model": "deepseek-flash"})
        self.service.save({"api_key": "", "model": "deepseek-v4-pro"})
        with patch("web_service.server_available", return_value=False):
            state = self.service.status()
        self.assertNotIn("sk-fixture-secret", str(state))
        self.assertTrue(state["key_configured"])
        self.assertIsNone(self.service.status(state["log_revision"])["logs"])
        self.assertEqual(state["model"], "deepseek-v4-pro")
        self.assertIn("sk-fixture-secret", (data_root() / "dispatch.yaml").read_text())
        self.assertIn(WORKER_IMAGE, (data_root() / "dispatch.yaml").read_text())
        self.service.log("sk-fixture-secret should be removed")
        self.assertIn("[API KEY]", self.service.logs[-1])

    def test_output_language_validates_and_survives_restart(self):
        self.service.save({"api_key": "sk-fixture-secret", "output_language": "en"})
        self.assertEqual(DesktopService().output_language, "en")
        original = (data_root() / "dispatch.yaml").read_bytes()
        with self.assertRaises(ValueError):
            self.service.save({"output_language": "invalid"})
        self.assertEqual((data_root() / "dispatch.yaml").read_bytes(), original)
        self.service.save({"output_language": "zh-CN"})
        self.assertEqual(DesktopService().output_language, "zh-CN")

    def test_non_string_settings_are_rejected_without_touching_config(self):
        config = data_root() / "dispatch.yaml"
        for body in ({"api_key": 123}, {"api_key": "sk-fixture-secret", "model": ["deepseek-flash"]},
                     {"api_key": "sk-fixture-secret", "output_language": {"zh-CN": True}}):
            with self.assertRaises(ValueError):
                self.service.save(body)
            self.assertFalse(config.exists())
        with patch.object(self.service, "check") as check:
            with self.assertRaises(ValueError):
                self.service.start({"api_key": "sk-fixture-secret", "model": 5})
            check.assert_not_called()
        self.assertFalse(config.exists())

    def test_corrupt_config_falls_back_and_can_be_saved_again(self):
        settings = data_root() / "dispatch.yaml"
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text("runtime: [unclosed\nOPENAI_API_KEY: not-json\n", encoding="utf-8")
        restored = DesktopService()
        self.assertEqual(restored.output_language, "zh-CN")
        self.assertFalse(restored.status()["key_configured"])
        self.assertTrue(any("配置文件无法解析" in line for line in restored.logs))
        restored.save({"api_key": "sk-fixture-secret", "model": "deepseek-flash"})
        rewritten = DesktopService()
        self.assertTrue(rewritten.status()["key_configured"])
        self.assertEqual(rewritten.status()["output_language"], "zh-CN")

    def test_missing_template_is_reported_in_chinese(self):
        (runtime_root() / "dispatch.deepseek-codex.example.yaml").unlink()
        with self.assertRaisesRegex(RuntimeError, "配置模板"):
            self.service.save({"api_key": "sk-fixture-secret"})

    def test_stop_reports_chinese_error_when_service_status_unreadable(self):
        def fake_check():
            self.service.compose_running = True
            self.service.docker = (True, "ready")
            self.service.foreign_server = False
        with patch("web_service.docker_available", return_value=(True, "ready")), \
             patch("web_service.server_available", return_value=True), \
             patch.object(self.service, "check", side_effect=fake_check), \
             patch("web_service.urllib.request.urlopen", side_effect=OSError("boom")):
            with self.assertRaisesRegex(RuntimeError, "无法读取并停止"):
                self.service.stop()

    def test_open_project_and_run_require_ids(self):
        with self.assertRaisesRegex(ValueError, "project_id"):
            self.service.action("open_project", {})
        with self.assertRaisesRegex(ValueError, "project_id"):
            self.service.action("open_run", {"record_id": "explore-1"})
        with self.assertRaisesRegex(ValueError, "record_id"):
            self.service.action("open_run", {"project_id": "proj_001"})

    def test_start_reuses_image_and_only_pulls_if_missing(self):
        body = {"api_key": "sk-fixture-secret", "model": "deepseek-flash"}
        checks = [0]
        def checked():
            checks[0] += 1
            self.service.docker = (True, "ready")
            self.service.server_owned = checks[0] >= 3
            self.service.compose_running = self.service.server_owned
            self.service.foreign_server = False
        with patch("web_service.docker_available", return_value=(True, "ready")), \
             patch("web_service.server_available", return_value=True), \
             patch("web_service.subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout="")), \
             patch.object(self.service, "check", side_effect=checked), \
             patch.object(self.service, "command") as command:
            self.service.start(body)
            self.assertEqual(command.call_count, 1)
            self.assertIn("up", command.call_args.args[0])
        checks[0] = 0
        with patch("web_service.docker_available", return_value=(True, "ready")), \
             patch("web_service.server_available", return_value=True), \
             patch("web_service.subprocess.run", return_value=subprocess.CompletedProcess([], 1, stdout="")), \
             patch.object(self.service, "check", side_effect=checked), \
             patch.object(self.service, "command") as command:
            self.service.start(body)
            self.assertEqual(command.call_count, 2)
            self.assertEqual(command.call_args_list[0].args[0][:2], ["docker", "pull"])

    def test_open_project_uses_sidecar_and_rejects_traversal(self):
        with patch("web_service.os.startfile", create=True) as opened:
            self.service.action("open_project", {"project_id": "proj_001"})
            self.assertTrue(Path(opened.call_args.args[0]).samefile(
                Path(self.temporary.name) / "output" / "proj_001"))
            with self.assertRaises(ValueError):
                self.service.action("open_project", {"project_id": "../../outside"})

    def test_start_launches_installed_docker_desktop_and_waits_for_engine(self):
        executable = Path(self.temporary.name) / "Docker Desktop.exe"
        with patch.object(self.service, "docker_desktop_path", return_value=executable), \
             patch("web_service.docker_available", side_effect=[(False, "未启动"), (True, "已就绪")]), \
             patch("web_service.os.startfile", create=True) as launched:
            self.service.ensure_docker()
        launched.assert_called_once_with(executable)
        self.assertTrue(self.service.docker[0])

    def test_proxy_settings_opens_docker_desktop_without_starting_a_job(self):
        executable = Path(self.temporary.name) / "Docker Desktop.exe"
        with patch.object(self.service, "docker_desktop_path", return_value=executable), \
             patch("web_service.os.startfile", create=True) as launched:
            self.assertEqual(self.service.action("open_docker_desktop", {}), {"accepted": True})
        launched.assert_called_once_with(executable)
        self.assertFalse(self.service.busy)

    def test_stop_with_no_engine_and_no_service_is_idempotent(self):
        with patch("web_service.docker_available", return_value=(False, "未启动")), \
             patch("web_service.server_available", return_value=False), \
             patch.object(self.service, "command") as command:
            self.service.stop()
        command.assert_not_called()

    def test_control_log_persists_and_redacts_key(self):
        self.service.save({"api_key": "sk-fixture-secret"})
        self.service.log("key sk-fixture-secret")
        restored = DesktopService()
        self.assertIn("[API KEY]", restored.logs[-2])
        self.assertNotIn("sk-fixture-secret", restored.log_path.read_text(encoding="utf-8"))

    def test_second_stop_click_is_rejected_without_extra_log(self):
        before = list(self.service.logs)
        result = self.service.action("stop", {})
        self.assertFalse(result["accepted"])
        self.assertEqual(list(self.service.logs), before)

    def test_foreign_server_is_never_stopped(self):
        with patch("web_service.docker_available", return_value=(True, "ready")), \
             patch("web_service.server_available", return_value=True), \
             patch("web_service.subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout="")), \
             patch.object(self.service, "command") as command:
            self.service.stop()
            self.assertTrue(self.service.foreign_server)
        command.assert_not_called()

    def test_compose_identity_must_match_this_runtime(self):
        def docker_run(args, **_kwargs):
            if "ps" in args:
                return subprocess.CompletedProcess(args, 0, stdout="container-1\n")
            return subprocess.CompletedProcess(args, 0, stdout=json.dumps({
                "com.docker.compose.project.working_dir": str(runtime_root()),
                "com.docker.compose.service": "cairn-server"}).encode())
        with patch("web_service.docker_available", return_value=(True, "ready")), \
             patch("web_service.server_available", return_value=True), \
             patch("web_service.subprocess.run", side_effect=docker_run):
            self.service.check()
        self.assertTrue(self.service.compose_running)
        self.assertTrue(self.service.server_owned)
        self.assertFalse(self.service.foreign_server)
        with patch("web_service.docker_available", return_value=(True, "ready")), \
             patch("web_service.server_available", return_value=True), \
             patch("web_service.subprocess.run", side_effect=lambda args, **kwargs:
                   subprocess.CompletedProcess(args, 0, stdout="container-1\n" if "ps" in args else
                                               b'{"com.docker.compose.project.working_dir":"C:\\\\old-app","com.docker.compose.service":"cairn-server"}')):
            self.service.check()
        self.assertFalse(self.service.compose_running)
        self.assertTrue(self.service.foreign_server)

    def test_command_timeout_stops_unresponsive_process(self):
        started = time.monotonic()
        with self.assertRaisesRegex(RuntimeError, "超过 1 秒"):
            self.service.command([sys.executable, "-c", "import time; time.sleep(30)"], timeout=1)
        self.assertLess(time.monotonic() - started, 12)
        self.assertIsNone(self.service.command_process)

    def test_cancel_state_clears_before_next_operation(self):
        entered = threading.Event()
        release = threading.Event()
        def check():
            entered.set()
            release.wait(5)
        with patch.object(self.service, "check", side_effect=check):
            self.service.action("check", {})
            self.assertTrue(entered.wait(2))
            self.service.cancel_operation()
            self.assertTrue(self.service.cancel_requested.is_set())
            release.set()
            deadline = time.monotonic() + 3
            while self.service.busy and time.monotonic() < deadline:
                time.sleep(0.01)
        self.assertFalse(self.service.busy)
        self.assertFalse(self.service.cancel_requested.is_set())

    def test_open_failures_report_chinese_errors(self):
        executable = Path(self.temporary.name) / "Docker Desktop.exe"
        with patch.object(self.service, "docker_desktop_path", return_value=executable), \
             patch("web_service.os.startfile", side_effect=OSError("boom"), create=True):
            with self.assertRaisesRegex(RuntimeError, "无法打开 Docker Desktop"):
                self.service.action("open_docker_desktop", {})
            with self.assertRaisesRegex(RuntimeError, "无法打开本地文件夹"):
                self.service.action("open_output", {})

    def test_start_reports_docker_inspect_failure_in_chinese(self):
        self.service.save({"api_key": "sk-fixture-secret", "model": "deepseek-flash"})
        with patch("web_service.docker_available", return_value=(True, "ready")), \
             patch("web_service.server_available", return_value=False), \
             patch("web_service.subprocess.run", side_effect=OSError("docker missing")), \
             patch.object(self.service, "ensure_docker"):
            with self.assertRaisesRegex(RuntimeError, "无法检查 Worker 镜像"):
                self.service.start({})

    def test_log_write_failure_keeps_in_memory_logs(self):
        with patch("web_service.Path.open", side_effect=OSError("disk full")):
            self.service.log("离线日志仍保留")
        self.assertIn("离线日志仍保留", self.service.logs[-1])


if __name__ == "__main__":
    unittest.main()
