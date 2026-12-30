"""Offline HTTP adapter checks, no Docker or model calls."""

import json
import os
import shutil
import sqlite3
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from core import bundled_payload, ensure_runtime, runtime_root
import test_graph_data as graph_fixtures
from web_host import DesktopHost


class WebHostTests(unittest.TestCase):
    def setUp(self):
        self.fixture = graph_fixtures.GraphDataTests()
        self.fixture.setUp()
        self.environment = patch.dict(os.environ, {"CAIRN_DESKTOP_STORAGE_ROOT": str(self.fixture.root)})
        self.environment.start()
        ensure_runtime(bundled_payload(), runtime_root())
        data = self.fixture.root / "data" / "cairn"
        data.mkdir(parents=True)
        self.db = data / "cairn.db"
        shutil.copyfile(self.fixture.db, self.db)
        stage = self.fixture.root / "output" / "p1" / "workspace" / ".cairn" / "runs" / "explore-1"
        stage.mkdir(parents=True)
        (stage / "task.json").write_text(json.dumps({"phase": "explore", "intent_id": "i2", "duration_ms": 1250,
                                                   "token_usage": {"input_tokens": 12, "output_tokens": 4,
                                                                   "total_tokens": 16, "cached_input_tokens": 3}}))
        (stage / "stdout.log").write_text("synthetic output", encoding="utf-8")
        self.host = DesktopHost()
        self.host.start()

    def tearDown(self):
        self.host.close()
        self.environment.stop()
        self.fixture.tearDown()

    def get(self, path):
        with urllib.request.urlopen(self.host.url + path) as response:
            return response.read()

    def test_explicit_web_link_uses_edge(self):
        url = "http://example.invalid:80/"
        req = urllib.request.Request(self.host.url + "/desktop/contest",
            data=json.dumps({"action": "open_page", "value": url}).encode(),
            headers={"X-Cairn-Token": self.host.token, "Origin": self.host.url,
                     "Content-Type": "application/json"})
        with patch("web_host.os.startfile", create=True) as launch:
            with urllib.request.urlopen(req) as response:
                self.assertEqual(response.status, 200)
            launch.assert_called_once_with("microsoft-edge:" + url)

    def test_script_requires_local_origin_even_with_token(self):
        for action in ("python_run", "python_stop", "analyze", "open_page", "local_path", "local_file"):
            req = urllib.request.Request(self.host.url + "/desktop/contest",
                                         data=json.dumps({"action": action}).encode(),
                                         headers={"X-Cairn-Token": self.host.token, "Origin": "https://example.org"})
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(req)
            self.assertEqual(error.exception.code, 403)

    def test_original_ui_assets_and_graph_are_embedded(self):
        shell = self.get("/").decode()
        graph = self.get("/graph").decode()
        self.assertIn("1.0.0", shell)
        self.assertNotIn("__VERSION__", shell)
        self.assertNotIn("__TOKEN__", shell)
        self.assertIn('id="contest-verdict-extra"', shell)
        self.assertIn('id="contest-use-answer"', shell)
        self.assertIn('aria-controls="contest-tools"', shell)
        self.assertIn('placeholder="输入消息，或粘贴、拖入文件…"', shell)
        self.assertNotIn("输入任务、网址", shell)
        self.assertIn('id="contest-paste-proof"', shell)
        self.assertIn('id="contest-pick-proof"', shell)
        self.assertNotIn("赛", shell)
        self.assertIn('id="contest-execute"', shell)
        self.assertNotIn('id="contest-auto"', shell)
        self.assertNotIn('id="contest-problem"', shell)
        self.assertEqual(shell.count('id="contest-text"'), 1)
        self.assertIn('id="contest-feed"', shell)
        self.assertIn('id="contest-report"', shell)
        for ident in ("trace", "timeline", "show-code"):
            self.assertNotIn(f'id="contest-{ident}"', shell)
            self.assertNotIn(f"f('{ident}')", self.get("/desktop-assets/analysis.js").decode())
        import re
        ids = re.findall(r'\bid="(contest-[^"]+)"', shell)
        self.assertEqual(len(set(ids)),len(ids))
        self.assertIn("python_run", self.get("/desktop-assets/editor.js").decode())
        self.assertIn('id="settings-tab"', shell)
        self.assertIn('id="proxy-settings"', shell)
        self.assertIn('id="shutdown-overlay"', shell)
        # Only the task graph page remains; workbench is a drawer inside it.
        self.assertIn('id="workbench-tab"', shell)
        self.assertIn('id="env-dialog"', shell)
        self.assertIn('id="stage"', shell)
        self.assertIn('id="workbench-close"', shell)
        self.assertIn('class="workbench hidden"', shell)
        self.assertNotIn('id="home-tab"', shell)
        self.assertNotIn('class="workspace-nav"', shell)
        self.assertNotIn('<main id="control"', shell)
        self.assertIn('cairnGraphWorkbench', graph)
        graph_script = self.get('/desktop-assets/graph.js').decode()
        self.assertIn('workbenchContext', graph_script)
        self.assertIn('sendToWorkbench', graph_script)
        shell_script = self.get('/desktop-assets/shell.js').decode()
        self.assertIn('insertContext', shell_script)
        self.assertIn('workbench-backdrop', shell_script)
        self.assertIn('takeContext', self.get('/desktop-assets/report.js').decode())
        self.assertIn('/desktop-assets/shell.css', shell)
        self.assertIn('/desktop-assets/shell.js', shell)
        self.assertTrue(len(self.get('/desktop-assets/shell.css')) > 1000)
        self.assertIn('写 WP', graph)
        self.assertIn("sideTab = 'authorized'", graph)
        self.assertIn('本机授权文件目录', graph)
        self.assertIn('newAuthorized', graph)
        self.assertIn('pickAuthorizedFolder', graph)
        self.assertTrue(self.get("/desktop-icons/cairn.ico").startswith(b'\x00\x00\x01\x00'))
        self.assertIn("执行记录", graph)
        self.assertIn("漏洞结果", graph)
        self.assertIn("查看结果（", graph)
        self.assertIn('aria-label="漏洞整理结果"', graph)
        self.assertIn("现有记录不足以给出可靠复现步骤", graph)
        self.assertIn("查看原始事实（完整记录）", graph)
        self.assertIn('aria-label="原始事实"', graph)
        self.assertIn("cytoscape", graph)
        self.assertIn("startProjectReplay", graph)
        self.assertIn("upstreamCairnApp", self.get("/desktop-assets/graph.js").decode())
        self.assertGreater(len(self.get("/static/vendor/cytoscape.min.js")), 100_000)

    def test_offline_data_and_node_logs_do_not_modify_database(self):
        before = self.db.read_bytes()
        summaries = json.loads(self.get("/projects"))
        detail = json.loads(self.get("/projects/p1"))
        records = json.loads(self.get("/desktop/projects/p1/runs?intent_id=i2"))
        self.assertEqual(summaries[0]["fact_count"], 4)
        self.assertEqual(summaries[0]["intent_count"], 3)
        self.assertIsNone(detail["project"]["reason"])
        self.assertTrue(records["node_linked"])
        self.assertEqual(records["token_usage"]["project"]["total_tokens"], 16)
        self.assertEqual(records["token_usage"]["intent"]["input_tokens"], 12)
        self.assertEqual(records["records"][0]["token_usage"]["output_tokens"], 4)
        self.assertNotIn("directory", records["records"][0])
        output = json.loads(self.get("/desktop/projects/p1/runs/explore-1"))
        self.assertEqual(output["stdout"], "synthetic output")
        self.assertIn("origin: origin", self.get("/projects/p1/export?format=yaml").decode())
        self.assertIn("完成行动 i3", self.get("/projects/p1/export?format=timeline").decode())
        self.assertEqual(self.db.read_bytes(), before)

    def test_mutations_need_token_and_offline_service_returns_useful_error(self):
        url = self.host.url + "/projects/p1/status"
        request = urllib.request.Request(url, method="PUT", data=b'{"status":"stopped"}')
        with self.assertRaises(urllib.error.HTTPError) as denied:
            urllib.request.urlopen(request)
        self.assertEqual(denied.exception.code, 403)
        request.add_header("X-Cairn-Token", self.host.token)
        with patch("web_host.SERVER_URL", "http://127.0.0.1:1"):
            with self.assertRaises(urllib.error.HTTPError) as offline:
                urllib.request.urlopen(request)
        self.assertEqual(offline.exception.code, 503)
        self.assertIn("历史记录可查看", offline.exception.read().decode())
        with self.assertRaises(urllib.error.HTTPError) as traversal:
            self.get("/static/../../web_main.py")
        self.assertEqual(traversal.exception.code, 404)

    def test_preferences_are_persisted_outside_random_web_origin(self):
        request = urllib.request.Request(self.host.url + "/desktop/preferences", method="PUT",
            data=b'{"layout_mode":"elk_lr","actor_name":"tester","sidePanelWidth":450}',
            headers={"X-Cairn-Token": self.host.token, "Content-Type": "application/json"})
        with urllib.request.urlopen(request) as response:
            self.assertEqual(response.status, 200)
        preferences = json.loads(self.get("/desktop/preferences"))
        self.assertEqual(preferences["layout_mode"], "elk_lr")
        self.assertEqual(preferences["sidePanelWidth"], 450)
        self.assertTrue((self.fixture.root / "data" / "ui.json").is_file())

    def test_invalid_preference_values_are_rejected_and_corrupt_store_is_sanitized(self):
        url = self.host.url + "/desktop/preferences"
        headers = {"X-Cairn-Token": self.host.token, "Content-Type": "application/json"}
        def put(body):
            request = urllib.request.Request(url, method="PUT", data=json.dumps(body).encode(), headers=headers)
            with urllib.request.urlopen(request) as response:
                return json.load(response)
        put({"layout_mode": "elk_lr", "actor_name": "tester", "sidePanelWidth": 450})
        ui = self.fixture.root / "data" / "ui.json"
        saved = ui.read_bytes()
        invalid_bodies = ({"layout_mode": ["elk_lr"]}, {"sidePanelWidth": True}, {"sidePanelWidth": "450"},
                          {"sidePanelWidth": float("nan")}, {"actor_name": {"a": 1}},
                          {"remember_close": "yes"}, {"close_behavior": ["tray"]})
        for body in invalid_bodies:
            request = urllib.request.Request(url, method="PUT", data=json.dumps(body).encode(), headers=headers)
            with self.assertRaises(urllib.error.HTTPError) as invalid:
                urllib.request.urlopen(request)
            self.assertEqual(invalid.exception.code, 400, body)
            self.assertEqual(ui.read_bytes(), saved, body)
        # Float widths come from dragging the panel and are truncated to integers.
        self.assertEqual(put({"sidePanelWidth": 472.6})["sidePanelWidth"], 472)
        ui.write_text(json.dumps({"layout_mode": ["bad"], "actor_name": 5, "sidePanelWidth": "wide",
                                  "remember_close": "yes", "close_behavior": "tray"}), encoding="utf-8")
        self.assertEqual(json.loads(self.get("/desktop/preferences")),
                         {"layout_mode": "klay_tb", "actor_name": "用户", "sidePanelWidth": 390,
                          "remember_close": False, "close_behavior": "ask"})
        ui.write_text("[not an object", encoding="utf-8")
        self.assertEqual(json.loads(self.get("/desktop/preferences"))["layout_mode"], "klay_tb")

    def test_malformed_content_length_and_unsupported_export_format_are_client_errors(self):
        import http.client
        connection = http.client.HTTPConnection("127.0.0.1", self.host.server.server_port, timeout=5)
        try:
            connection.putrequest("POST", "/desktop/preferences", skip_host=True)
            connection.putheader("Host", f"127.0.0.1:{self.host.server.server_port}")
            connection.putheader("X-Cairn-Token", self.host.token)
            connection.putheader("Content-Length", "abc")
            connection.endheaders()
            response = connection.getresponse()
            self.assertEqual(response.status, 400)
            self.assertIn("Content-Length", response.read().decode())
        finally:
            connection.close()
        with self.assertRaises(urllib.error.HTTPError) as unsupported:
            self.get("/projects/p1/export?format=pdf")
        self.assertEqual(unsupported.exception.code, 400)
        self.assertIn("不支持的导出格式", unsupported.exception.read().decode())

    def test_graph_preference_save_does_not_reset_close_choice(self):
        url = self.host.url + "/desktop/preferences"
        def put(body):
            request = urllib.request.Request(url, method="PUT", data=json.dumps(body).encode(),
                headers={"X-Cairn-Token": self.host.token, "Content-Type": "application/json"})
            with urllib.request.urlopen(request) as response:
                return json.load(response)
        put({"remember_close": True, "close_behavior": "tray"})
        saved = put({"layout_mode": "dagre_lr", "sidePanelWidth": 500})
        self.assertTrue(saved["remember_close"])
        self.assertEqual(saved["close_behavior"], "tray")
        self.assertEqual(saved["layout_mode"], "dagre_lr")

    def test_authorized_directories_are_validated_and_stored_per_project(self):
        folder = self.fixture.root / "授权资料"
        folder.mkdir()
        self.assertEqual(json.loads(self.get("/desktop/projects/p1/authorized"))["directories"], [])
        payload = json.dumps({"directories": [str(folder)]}).encode()
        request = urllib.request.Request(self.host.url + "/desktop/projects/p1/authorized", data=payload,
            headers={"X-Cairn-Token": self.host.token, "Origin": self.host.url, "Content-Type": "application/json"})
        with urllib.request.urlopen(request) as response:
            data = json.load(response)
        self.assertEqual(data["directories"][0]["path"], str(folder))
        self.assertEqual(data["directories"][0]["container"], "/home/kali/authorized/1-dir")
        saved = json.loads((self.fixture.root / "output" / "p1" / "authorized.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["directories"], [str(folder)])
        with self.assertRaises(urllib.error.HTTPError) as denied:
            urllib.request.urlopen(urllib.request.Request(self.host.url + "/desktop/projects/p1/authorized",
                data=payload, headers={"X-Cairn-Token": self.host.token, "Origin": "https://example.org"}))
        self.assertEqual(denied.exception.code, 403)
        bad = urllib.request.Request(self.host.url + "/desktop/projects/p1/authorized",
            data=json.dumps({"directories": [str(self.fixture.root / "missing")]}).encode(),
            headers={"X-Cairn-Token": self.host.token, "Origin": self.host.url})
        with self.assertRaises(urllib.error.HTTPError) as invalid:
            urllib.request.urlopen(bad)
        self.assertEqual(invalid.exception.code, 400)
        self.assertEqual(json.loads(self.get("/desktop/projects/p1/authorized"))["directories"][0]["path"], str(folder))
        with patch("web_host.subprocess.run") as run:
            run.side_effect = [
                type("Result", (), {"returncode": 0, "stdout": "abc123", "stderr": ""})(),
                type("Result", (), {"returncode": 0, "stdout": "cairn-dispatch-p1\n", "stderr": ""})(),
            ]
            reset = urllib.request.Request(self.host.url + "/desktop/projects/p1/reset-worker", data=b"{}",
                headers={"X-Cairn-Token": self.host.token, "Origin": self.host.url})
            with urllib.request.urlopen(reset) as response:
                self.assertTrue(json.load(response)["removed"])
            self.assertEqual(run.call_args_list[0].args[0][:2], ["docker", "inspect"])
            self.assertIn("cairn-dispatch-p1", run.call_args.args[0])

    def test_project_creation_forwards_authorized_dirs(self):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        folder = self.fixture.root / "notes"
        folder.mkdir()
        captured = {}

        class FakeServer(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                captured["body"] = json.loads(self.rfile.read(length))
                raw = json.dumps({"project": {"id": "p9"}, "facts": [], "intents": [], "hints": []}).encode()
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = HTTPServer(("127.0.0.1", 0), FakeServer)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch("web_host.SERVER_URL", f"http://127.0.0.1:{server.server_port}"), \
                    patch.object(DesktopHost, "clear_stale_worker", return_value=False) as cleared:
                request = urllib.request.Request(self.host.url + "/projects", data=json.dumps({
                    "title": "t", "origin": "o", "goal": "g", "authorized_dirs": [str(folder)]}).encode(),
                    headers={"X-Cairn-Token": self.host.token, "Origin": self.host.url})
                with urllib.request.urlopen(request) as response:
                    self.assertEqual(response.status, 201)
        finally:
            server.shutdown()
            server.server_close()
        cleared.assert_called_once_with("p9")
        self.assertNotIn("authorized_dirs", captured["body"])
        saved = json.loads((self.fixture.root / "output" / "p9" / "authorized.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["directories"], [str(folder)])

    def test_non_list_authorized_dirs_is_rejected_before_forwarding(self):
        for bad in ({"path": "C:////notes"}, 7):
            request = urllib.request.Request(self.host.url + "/projects", data=json.dumps({
                "title": "t", "origin": "o", "goal": "g", "authorized_dirs": bad}).encode(),
                headers={"X-Cairn-Token": self.host.token, "Origin": self.host.url})
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(request)
            self.assertEqual(error.exception.code, 400)
            self.assertIn("授权目录必须是路径列表", error.exception.read().decode("utf-8"))
        self.assertFalse((self.fixture.root / "output" / "p1" / "authorized.json").exists())

    def test_run_usage_totals_ignore_non_integer_fields(self):
        stage = self.fixture.root / "output" / "p1" / "workspace" / ".cairn" / "runs" / "explore-1"
        (stage / "task.json").write_text(json.dumps({
            "phase": "explore", "intent_id": "i2", "started_at": "2026-01-01T00:00:00+00:00",
            "token_usage": {"input_tokens": "bad", "output_tokens": 4, "total_tokens": 5}}))
        raw = self.get("/desktop/projects/p1/runs?intent_id=i2")
        data = json.loads(raw)
        self.assertEqual(data["token_usage"]["intent"]["total_tokens"], 5)
        self.assertEqual(data["token_usage"]["intent"]["output_tokens"], 4)
        self.assertNotIn("input_tokens", data["token_usage"]["intent"])

    def test_stale_worker_from_another_data_directory_is_removed(self):
        import subprocess
        foreign = json.dumps([{"Type": "bind", "Destination": "/home/kali/workspace",
                               "Source": r"C:\OldInstall\CairnDesktopData\output\p1\workspace"},
                              {"Type": "bind", "Destination": "/home/kali/authorized/1-notes",
                               "Source": r"D:\notes", "RW": False}])
        own = json.dumps([{"Type": "bind", "Destination": "/home/kali/workspace",
                           "Source": str(self.fixture.root / "output" / "p1" / "workspace")}])
        calls = []

        def fake_run(args, **kwargs):
            calls.append(args)
            if args[:2] == ["docker", "inspect"]:
                return subprocess.CompletedProcess(args, 0, stdout=foreign if len(calls) == 1 else own, stderr="")
            if args[:2] == ["docker", "rm"]:
                return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="no such container")

        with patch("web_host.subprocess.run", side_effect=fake_run):
            self.assertTrue(DesktopHost.clear_stale_worker("p1"))
            self.assertEqual(calls[1], ["docker", "rm", "-f", "cairn-dispatch-p1"])
            # A worker whose workspace lives under this data directory belongs to us.
            self.assertFalse(DesktopHost.clear_stale_worker("p1"))
            self.assertEqual(len(calls), 3)
            # Invalid ids never reach docker; a missing container is a no-op.
            self.assertFalse(DesktopHost.clear_stale_worker("../escape"))
            self.assertFalse(DesktopHost.clear_stale_worker("p2"))
            self.assertEqual(len(calls), 4)

    def test_reset_worker_refuses_when_authorized_directory_disappeared(self):
        folder = self.fixture.root / "notes-gone"
        folder.mkdir()
        headers = {"X-Cairn-Token": self.host.token, "Origin": self.host.url, "Content-Type": "application/json"}
        request = urllib.request.Request(self.host.url + "/desktop/projects/p1/authorized",
            data=json.dumps({"directories": [str(folder)]}).encode(), headers=headers)
        with urllib.request.urlopen(request) as response:
            self.assertTrue(json.load(response)["directories"][0]["exists"])
        shutil.rmtree(folder)
        described = json.loads(self.get("/desktop/projects/p1/authorized"))
        self.assertFalse(described["directories"][0]["exists"])
        with patch("web_host.subprocess.run") as run:
            reset = urllib.request.Request(self.host.url + "/desktop/projects/p1/reset-worker", data=b"{}",
                headers=headers)
            with self.assertRaises(urllib.error.HTTPError) as missing:
                urllib.request.urlopen(reset)
            self.assertEqual(missing.exception.code, 400)
            message = json.loads(missing.exception.read().decode())["detail"]
            self.assertIn("授权目录已不存在", message)
            self.assertIn(str(folder), message)
            run.assert_not_called()
            apply_missing = urllib.request.Request(self.host.url + "/desktop/projects/p1/authorized",
                data=json.dumps({"directories": [str(folder)], "apply": True}).encode(), headers=headers)
            with self.assertRaises(urllib.error.HTTPError) as invalid:
                urllib.request.urlopen(apply_missing)
            self.assertEqual(invalid.exception.code, 400)
            self.assertIn("文件夹不存在或无法访问", invalid.exception.read().decode())
            run.assert_not_called()

    def test_pick_folder_requires_token_and_origin(self):
        request = urllib.request.Request(self.host.url + "/desktop/pick-folder", data=b"{}",
            headers={"X-Cairn-Token": self.host.token, "Origin": "https://example.org"})
        with self.assertRaises(urllib.error.HTTPError) as denied:
            urllib.request.urlopen(request)
        self.assertEqual(denied.exception.code, 403)
        starts = []
        def picker(initial=""):
            starts.append(initial)
            return "D:////资料"
        self.host.pick_folder = picker
        request = urllib.request.Request(self.host.url + "/desktop/pick-folder",
            data=json.dumps({"initial": "D:\\资料"}).encode(),
            headers={"X-Cairn-Token": self.host.token, "Origin": self.host.url})
        with urllib.request.urlopen(request) as response:
            self.assertEqual(json.load(response)["path"], "D:////资料")
        self.assertEqual(starts, ["D:\\资料"])

    def test_authorized_dirs_auto_apply_when_idle_and_wait_when_running(self):
        folder = self.fixture.root / "notes-auto"
        folder.mkdir()
        headers = {"X-Cairn-Token": self.host.token, "Origin": self.host.url, "Content-Type": "application/json"}
        with patch("web_host.subprocess.run") as run:
            run.side_effect = [
                type("Result", (), {"returncode": 0, "stdout": "abc123", "stderr": ""})(),
                type("Result", (), {"returncode": 0, "stdout": "cairn-dispatch-p1\n", "stderr": ""})(),
            ]
            request = urllib.request.Request(self.host.url + "/desktop/projects/p1/authorized",
                data=json.dumps({"directories": [str(folder)], "apply": True}).encode(), headers=headers)
            with urllib.request.urlopen(request) as response:
                data = json.load(response)
            self.assertTrue(data["applied"])
            self.assertIn("已移除该任务的 Worker 容器", data["apply_message"])
            self.assertIn("cairn-dispatch-p1", run.call_args.args[0])
        with sqlite3.connect(self.db) as conn:
            conn.execute("INSERT INTO intents VALUES('i9', 'p1', NULL, 'running action', 'test', 'worker-1', 't3', NULL)")
            conn.commit()
        conn.close()
        with patch("web_host.subprocess.run") as run:
            request = urllib.request.Request(self.host.url + "/desktop/projects/p1/authorized",
                data=json.dumps({"directories": [str(folder)], "apply": True}).encode(), headers=headers)
            with urllib.request.urlopen(request) as response:
                data = json.load(response)
            self.assertFalse(data["applied"])
            self.assertIn("正在运行行动阶段", data["apply_message"])
            run.assert_not_called()
            reset = urllib.request.Request(self.host.url + "/desktop/projects/p1/reset-worker",
                data=b"{}", headers=headers)
            with self.assertRaises(urllib.error.HTTPError) as busy:
                urllib.request.urlopen(reset)
            self.assertEqual(busy.exception.code, 409)
            self.assertIn("正在运行行动阶段", busy.exception.read().decode())
            run.assert_not_called()

    def test_reset_worker_distinguishes_missing_container_and_docker_failure(self):
        import subprocess
        headers = {"X-Cairn-Token": self.host.token, "Origin": self.host.url, "Content-Type": "application/json"}
        folder = self.fixture.root / "notes-missing"
        folder.mkdir()

        def modern_cli(args, **kwargs):
            # Docker 29.x: ``docker rm -f`` on a missing container exits 0 silently,
            # so existence must come from inspect and rm must not be attempted.
            if args[:2] == ["docker", "inspect"]:
                return subprocess.CompletedProcess(args, 1, stdout="", stderr="error: no such object: cairn-dispatch-p1")
            raise AssertionError(f"unexpected docker call: {args!r}")

        with patch("web_host.subprocess.run", side_effect=modern_cli):
            request = urllib.request.Request(self.host.url + "/desktop/projects/p1/authorized",
                data=json.dumps({"directories": [str(folder)], "apply": True}).encode(), headers=headers)
            with urllib.request.urlopen(request) as response:
                data = json.load(response)
            self.assertFalse(data["applied"])
            self.assertIn("没有该任务的 Worker 容器", data["apply_message"])

        def daemon_down(args, **kwargs):
            return subprocess.CompletedProcess(args, 1, stdout="",
                stderr="Cannot connect to the Docker daemon at unix:///var/run/docker.sock")

        with patch("web_host.subprocess.run", side_effect=daemon_down):
            request = urllib.request.Request(self.host.url + "/desktop/projects/p1/reset-worker", data=b"{}",
                headers=headers)
            with urllib.request.urlopen(request) as response:
                result = json.load(response)
            self.assertFalse(result["removed"])
            self.assertIn("请确认 Docker 正在运行", result["message"])

    def test_unexpected_errors_stay_json_and_invalid_json_is_reported(self):
        request = urllib.request.Request(self.host.url + "/desktop/preferences", method="PUT",
            data=b"{not json", headers={"X-Cairn-Token": self.host.token, "Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as invalid:
            urllib.request.urlopen(request)
        self.assertEqual(invalid.exception.code, 400)
        self.assertIn("不是有效的 JSON", invalid.exception.read().decode())
        with patch.object(DesktopHost, "summaries", side_effect=RuntimeError("boom")):
            with self.assertRaises(urllib.error.HTTPError) as failure:
                self.get("/projects")
        self.assertEqual(failure.exception.code, 500)
        self.assertEqual(failure.exception.headers.get("Content-Type"), "application/json; charset=utf-8")
        self.assertIn("桌面服务内部错误", json.loads(failure.exception.read().decode())["detail"])

    def test_non_object_json_bodies_are_rejected_without_changing_state(self):
        folder = self.fixture.root / "notes-object"
        folder.mkdir()
        headers = {"X-Cairn-Token": self.host.token, "Origin": self.host.url, "Content-Type": "application/json"}
        saved = urllib.request.Request(self.host.url + "/desktop/projects/p1/authorized",
            data=json.dumps({"directories": [str(folder)]}).encode(), headers=headers)
        with urllib.request.urlopen(saved) as response:
            self.assertEqual(response.status, 200)
        cases = [
            ("POST", "/desktop/projects/p1/authorized"),
            ("POST", "/desktop/contest"),
            ("POST", "/desktop/window"),
            ("POST", "/desktop/action"),
            ("PUT", "/desktop/preferences"),
            ("POST", "/projects"),
        ]
        for method, path in cases:
            request = urllib.request.Request(self.host.url + path, data=b"[]", method=method, headers=headers)
            with self.assertRaises(urllib.error.HTTPError) as invalid:
                urllib.request.urlopen(request)
            self.assertEqual(invalid.exception.code, 400, path)
            self.assertIn("请求内容必须是 JSON 对象", invalid.exception.read().decode())
        # A rejected array body must never clear the saved authorized directories.
        described = json.loads(self.get("/desktop/projects/p1/authorized"))
        self.assertEqual([item["path"] for item in described["directories"]], [str(folder)])

    def test_finding_cache_is_read_only_and_generation_requires_token(self):
        path = "/desktop/projects/p1/findings/f1"
        self.assertFalse(json.loads(self.get(path))["available"])
        request = urllib.request.Request(self.host.url + path, method="POST", data=b"")
        with self.assertRaises(urllib.error.HTTPError) as denied:
            urllib.request.urlopen(request)
        self.assertEqual(denied.exception.code, 403)

    def test_static_assets_support_etag_while_pages_stay_uncached(self):
        import http.client
        connection = http.client.HTTPConnection("127.0.0.1", self.host.server.server_port, timeout=5)
        try:
            connection.request("GET", "/desktop-assets/shell.css")
            first = connection.getresponse()
            first.read()
            self.assertEqual(first.status, 200)
            self.assertIn("no-cache", first.getheader("Cache-Control"))
            etag = first.getheader("ETag")
            self.assertTrue(etag)
            connection.request("GET", "/desktop-assets/shell.css", headers={"If-None-Match": etag})
            second = connection.getresponse()
            second.read()
            self.assertEqual(second.status, 304)
            self.assertEqual(second.getheader("ETag"), etag)
        finally:
            connection.close()
        with urllib.request.urlopen(self.host.url + "/graph") as response:
            self.assertEqual(response.headers.get("Cache-Control"), "no-store")

    def test_missing_action_fields_report_explicit_client_errors(self):
        headers = {"X-Cairn-Token": self.host.token, "Origin": self.host.url, "Content-Type": "application/json"}
        cases = (
            ("/desktop/action", b"{}", "缺少操作名称"),
            ("/desktop/action", json.dumps({"action": "open_project"}).encode(), "project_id"),
            ("/desktop/contest", b"{}", "缺少工作台操作名称"),
            ("/desktop/projects/p1/authorized", b"{}", "directories"),
        )
        for path, body, message in cases:
            request = urllib.request.Request(self.host.url + path, data=body, headers=headers)
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(request)
            self.assertEqual(error.exception.code, 400, path)
            self.assertIn(message, error.exception.read().decode(), path)

    def test_corrupt_contest_index_self_heals_and_corrupt_chat_is_explained(self):
        sessions = self.fixture.root / "data" / "contest" / "sessions"
        sessions.mkdir(parents=True, exist_ok=True)
        index = sessions / "index.json"
        index.write_text("{broken", encoding="utf-8")
        headers = {"X-Cairn-Token": self.host.token, "Origin": self.host.url, "Content-Type": "application/json"}
        request = urllib.request.Request(self.host.url + "/desktop/contest",
            data=json.dumps({"action": "sessions"}).encode(), headers=headers)
        with urllib.request.urlopen(request) as response:
            data = json.load(response)
        self.assertEqual(data["active"], "legacy")
        self.assertEqual(len(list(sessions.glob("index.json.corrupt-*"))), 1)
        ident = "b" * 32
        (self.fixture.root / "data" / "contest" / f"{ident}.json").write_text("{broken", encoding="utf-8")
        request = urllib.request.Request(self.host.url + "/desktop/contest",
            data=json.dumps({"action": "read", "id": ident}).encode(), headers=headers)
        with self.assertRaises(urllib.error.HTTPError) as damaged:
            urllib.request.urlopen(request)
        self.assertEqual(damaged.exception.code, 400)
        message = json.loads(damaged.exception.read().decode())["detail"]
        self.assertIn("对话记录已损坏", message)
        self.assertNotIn("不是有效的 JSON", message)

    def test_storage_usage_and_confirmed_safe_cleanup(self):
        import time
        stale = self.fixture.root / "data" / "ui.tmp"
        stale.parent.mkdir(parents=True, exist_ok=True)
        stale.write_bytes(b"x" * 10)
        old = time.time() - 48 * 3600
        os.utime(stale, (old, old))
        usage = json.loads(self.get("/desktop/storage"))
        self.assertGreaterEqual(usage["total_bytes"], 10)
        self.assertEqual(usage["stale_temp"]["files"], 1)
        headers = {"X-Cairn-Token": self.host.token, "Origin": self.host.url, "Content-Type": "application/json"}
        unconfirmed = urllib.request.Request(self.host.url + "/desktop/storage/cleanup", data=b"{}", headers=headers)
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(unconfirmed)
        self.assertEqual(error.exception.code, 400)
        self.assertTrue(stale.exists())
        request = urllib.request.Request(self.host.url + "/desktop/storage/cleanup",
            data=json.dumps({"confirm": True}).encode(), headers=headers)
        with urllib.request.urlopen(request) as response:
            result = json.load(response)
        self.assertEqual(result["removed"], 1)
        self.assertFalse(stale.exists())

    def test_timeline_tolerates_missing_or_non_string_fields(self):
        detail = {"project": {"created_at": None},
                  "intents": [{"id": 3, "description": None, "created_at": 5,
                               "concluded_at": 7, "to": None}, {}],
                  "hints": [{"created_at": None, "content": None}]}
        result = DesktopHost.timeline(detail)
        self.assertIn("创建项目", result)
        self.assertIn("行动 3", result)
        self.assertIn("提示：", result)

    def test_preference_save_failure_is_chinese_and_cleans_temp_file(self):
        from web_host import update_preferences
        ui = self.fixture.root / "data" / "ui.json"
        with patch("pathlib.Path.replace", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(RuntimeError, "无法保存界面偏好"):
                update_preferences(ui, {"layout_mode": "elk_lr"})
        self.assertFalse(ui.with_suffix(".tmp").exists())


if __name__ == "__main__":
    unittest.main()
