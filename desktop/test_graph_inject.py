"""Checks for desktop extensions injected into the bundled graph page."""

import json
import unittest
from pathlib import Path

from graph_inject import GraphInjectionError, inject_graph

ROOT = Path(__file__).resolve().parents[1]
GRAPH_HTML = ROOT / "cairn" / "src" / "cairn" / "server" / "static" / "index.html"
WEB = Path(__file__).resolve().parent / "web"


class GraphInjectionTests(unittest.TestCase):
    def test_injects_desktop_extensions_at_expected_anchors(self):
        page = inject_graph(GRAPH_HTML.read_text(encoding="utf-8"), token="secret-token", web=WEB)
        self.assertIn('<html lang="zh-CN">', page)
        self.assertIn(f"window.DESKTOP_TOKEN={json.dumps('secret-token')}", page)
        self.assertIn("cairnGraphWorkbench", page)
        self.assertIn("sideTab = 'authorized'", page)
        self.assertIn("本机授权文件目录", page)
        self.assertIn("newAuthorized", page)
        self.assertIn("执行记录", page)
        self.assertIn("引用到工作台", page)
        self.assertIn("引用此事实到工作台", page)
        self.assertIn("`来源行动 ${getProducingIntent(fact.id).id} 来自", page)
        self.assertIn("`触发 ${project.project.reason.trigger}`", page)
        self.assertIn("`最近心跳 ${formatTime(project.project.reason.last_heartbeat_at)}`", page)
        self.assertIn("`重命名 ${p.title}`", page)
        self.assertIn("`重命名 ${project.project.title}`", page)
        self.assertIn("'暂停回放' : '继续回放'", page)
        self.assertNotIn("Rename ${", page)
        self.assertNotIn("Produced by ${", page)
        self.assertEqual(page.count('src="/desktop-assets/graph.js"'), 1)

    def test_graph_extension_translates_remaining_upstream_labels(self):
        script = (WEB / "graph.js").read_text(encoding="utf-8")
        for literal in ("'Conclude Intent'", "'New Intent'", "'Complete Project'", "'Reason Running'",
                        "'No activity yet'", "'This action cannot be undone.'", "'Strategy advice or note...'",
                        "已停止 $1 个运行中的任务"):
            self.assertIn(literal, script)
        # "Concluded" is both a detail label (完成时间) and a status badge (已提交).
        self.assertEqual(script.count("'Concluded':'完成时间'"), 1)
        self.assertIn("const statusLabels = {'Concluded':'已提交'}", script)

    def test_missing_anchor_reports_clear_error(self):
        with self.assertRaises(GraphInjectionError) as error:
            inject_graph("<html><body>plain</body></html>", token="t", web=WEB)
        self.assertIn("重新构建程序", str(error.exception))


if __name__ == "__main__":
    unittest.main()
