"""Finding cards use only persisted facts and keep model calls opt-in."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from findings import _normalize, generate_finding, read_finding
from graph_data import read_runs


class _Response:
    def __init__(self, content=None, finish_reason="stop", prompt_tokens=31):
        self.content = content
        self.finish_reason = finish_reason
        self.prompt_tokens = prompt_tokens

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def read(self):
        content = self.content if self.content is not None else json.dumps({"findings": [
            {"title": "示例漏洞", "category": "访问控制", "location": "/example", "summary": "请求可读取资源",
             "impact": "读取资料", "evidence": ["HTTP 200"],
             "reproduction": [{"action": "请求 /example", "expected": "HTTP 200"}], "limitations": "仅限测试环境"}
        ]}, ensure_ascii=False)
        return json.dumps({"choices": [{"message": {"content": content}, "finish_reason": self.finish_reason}],
                           "usage": {"prompt_tokens": self.prompt_tokens, "completion_tokens": 17,
                                     "total_tokens": self.prompt_tokens + 17}}).encode()


class FindingTests(unittest.TestCase):
    def test_normalize_does_not_silently_drop_findings_or_evidence(self):
        long_text = "证据" * 2000
        result = _normalize({"findings": [{"title": str(i), "summary": long_text,
            "evidence": [f"e{n}" for n in range(21)],
            "reproduction": [{"action": f"step {n}", "expected": "ok"} for n in range(21)]}
            for i in range(13)]})
        self.assertEqual(len(result), 13)
        self.assertEqual(result[0]["summary"], long_text)
        self.assertEqual(len(result[0]["evidence"]), 21)
        self.assertEqual(len(result[0]["reproduction"]), 21)

    def test_generate_persists_card_and_usage_and_invalidates_on_fact_change(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"CAIRN_DESKTOP_STORAGE_ROOT": folder}):
            detail = {"facts": [{"id": "f1", "description": "GET /example returned HTTP 200"}],
                      "intents": [{"id": "i1", "to": "f1", "description": "Verify access"}]}
            with patch("findings.urllib.request.urlopen", return_value=_Response()) as request:
                result = generate_finding("p1", "f1", detail, "test-key", "deepseek-flash")
            self.assertEqual(result["findings"][0]["reproduction"][0]["expected"], "HTTP 200")
            self.assertEqual(read_finding("p1", "f1", detail)["findings"], result["findings"])
            self.assertEqual(read_runs(Path(folder) / "output", "p1")[0]["token_usage"]["total_tokens"], 48)
            sent = json.loads(request.call_args.args[0].data)
            self.assertEqual(sent["thinking"], {"type": "disabled"})
            self.assertIn("GET /example returned HTTP 200", sent["messages"][1]["content"])
            self.assertNotIn("test-key", (Path(folder) / "output" / "p1" / "workspace" / ".cairn" / "findings" / "f1.json").read_text(encoding="utf-8"))
            detail["facts"][0]["description"] = "changed"
            self.assertTrue(read_finding("p1", "f1", detail)["stale"])

    def test_empty_or_truncated_response_retries_and_counts_both_calls(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"CAIRN_DESKTOP_STORAGE_ROOT": folder}):
            detail = {"facts": [{"id": "f1", "description": "GET /example returned HTTP 200"}], "intents": []}
            with patch("findings.urllib.request.urlopen", side_effect=[_Response("", "length", 100), _Response()] ) as request:
                result = generate_finding("p1", "f1", detail, "test-key", "deepseek-flash")
            self.assertTrue(result["available"])
            self.assertEqual(request.call_count, 2)
            self.assertEqual(read_runs(Path(folder) / "output", "p1")[0]["token_usage"]["total_tokens"], 165)

    def test_invalid_ids_and_origin_do_not_call_model(self):
        detail = {"facts": [{"id": "origin", "description": "start"}], "intents": []}
        with self.assertRaises(ValueError):
            generate_finding("p1", "origin", detail, "test-key", "deepseek-flash")
        with self.assertRaises(ValueError):
            read_finding("../escape", "../f1", detail)

    def test_broken_config_and_network_failures_report_friendly_errors(self):
        from http.client import RemoteDisconnected
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"CAIRN_DESKTOP_STORAGE_ROOT": folder}):
            detail = {"facts": [{"id": "f1", "description": "GET /example returned HTTP 200"}], "intents": []}
            config = Path(folder) / "data" / "dispatch.yaml"
            config.parent.mkdir(parents=True)
            config.write_text("workers: [unclosed\n", encoding="utf-8")
            with patch("findings.urllib.request.urlopen", side_effect=OSError("timed out")) as request:
                with self.assertRaisesRegex(ValueError, "无法连接模型接口"):
                    generate_finding("p1", "f1", detail, "test-key", "deepseek-flash")
            self.assertEqual(request.call_args.args[0].full_url, "https://api.deepseek.com/chat/completions")
            with patch("findings.urllib.request.urlopen", side_effect=RemoteDisconnected("closed")):
                with self.assertRaisesRegex(ValueError, "无法连接模型接口"):
                    generate_finding("p1", "f1", detail, "test-key", "deepseek-flash")
            config.write_text(json.dumps({"workers": [{"env": {"CODEX_BASE_URL": "http://insecure.example"}}]}),
                              encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "HTTPS"):
                generate_finding("p1", "f1", detail, "test-key", "deepseek-flash")
            config.write_text(json.dumps({"workers": "not-a-list"}), encoding="utf-8")
            with patch("findings.urllib.request.urlopen", side_effect=OSError("offline")) as fallback:
                with self.assertRaisesRegex(ValueError, "无法连接模型接口"):
                    generate_finding("p1", "f1", detail, "test-key", "deepseek-flash")
            self.assertIn("api.deepseek.com", fallback.call_args.args[0].full_url)

    def test_non_object_response_is_retried(self):
        class RawResponse(_Response):
            def read(self):
                return b"[]"
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"CAIRN_DESKTOP_STORAGE_ROOT": folder}):
            detail = {"facts": [{"id": "f1", "description": "GET /example returned HTTP 200"}], "intents": []}
            with patch("findings.urllib.request.urlopen", side_effect=[RawResponse(), _Response()]) as request:
                result = generate_finding("p1", "f1", detail, "test-key", "deepseek-flash")
            self.assertTrue(result["available"])
            self.assertEqual(request.call_count, 2)

    def test_save_failure_reports_friendly_error_and_cleans_staged_file(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"CAIRN_DESKTOP_STORAGE_ROOT": folder}):
            detail = {"facts": [{"id": "f1", "description": "GET /example returned HTTP 200"}], "intents": []}
            with patch("findings.urllib.request.urlopen", return_value=_Response()), \
                 patch("pathlib.Path.replace", side_effect=OSError("disk full")):
                with self.assertRaisesRegex(ValueError, "无法保存漏洞整理结果"):
                    generate_finding("p1", "f1", detail, "test-key", "deepseek-flash")
            findings_dir = Path(folder) / "output" / "p1" / "workspace" / ".cairn" / "findings"
            self.assertEqual(list(findings_dir.glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
