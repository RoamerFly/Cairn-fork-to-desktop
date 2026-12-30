"""Offline regression checks for the manual contest notebook."""

import hashlib
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from contest import ContestNotebook


class ContestTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {"CAIRN_DESKTOP_STORAGE_ROOT": temp.name})
        env.start()
        self.addCleanup(env.stop)
        self.book = ContestNotebook()

    def call(self, action, **kwargs):
        return self.book.handle({"action": action, **kwargs}, "test-secret", "deepseek-flash")

    def test_auto_title_and_reuse_only_current_empty_chat(self):
        def new(reuse=None):
            return self.call("create", title="新对话", auto_title=True, reuse=reuse)["id"]
        q = new()
        self.assertEqual(new(q), q)
        self.call("draft", id=q, text="未发出")
        other = new(q)
        self.assertNotEqual(q, other)
        self.assertEqual(self.call("read", id=q)["draft"], "未发出")
        self.assertEqual(self.call("note", id=q, text="第一行\n第二行")["title"], "第一行")
        self.assertEqual(self.call("note", id=q, text="下一条")["title"], "第一行")
        self.call("report_save", id=other, revision=0, draft={"sections":["内容","","",""],"proofs":[]})
        self.assertNotEqual(new(other), other)
        named = self.call("create", title="我的名称")["id"]
        self.assertEqual(self.call("note", id=named, text="笔记")["title"], "我的名称")
        file_chat = new()
        self.assertEqual(self.call("import", id=file_chat, name="附件.txt", data="YQ==")["title"], "附件.txt")

    def test_task_source_project_is_recorded_without_leaking_into_title(self):
        task = self.call("create", title="任务标题", source_project="proj_001")
        self.assertEqual(task["title"], "任务标题")
        self.assertEqual(task["source_project"], "proj_001")
        bad = self.call("create", title="另一个", source_project="../escape")
        self.assertNotIn("source_project", bad)

    def test_quick_wp_uses_completed_result_and_respects_manual_draft(self):
        from pathlib import Path
        q = self.call("create", title="练习")
        key = q["id"]
        q["analysis"] = {"status":"done", "statement":"练习\n目标", "answer":"ABC",
                         "report":"ABC\n我的思路\n复现步骤\n1. 核对记录\n\n运行路径   不应包含"}
        q["events"] = [{"role":"verdict", "answer":"DEF", "state":"通过"},
                       {"role":"note", "text":"私有笔记"}]
        self.book.save(q)
        draft = self.call("report_read", id=key)
        self.assertEqual(draft["sections"][:3], ["目标","我的思路","1. 核对记录"])
        self.assertIn("待核验",draft["sections"][3])
        self.assertFalse(draft["proofs"])
        def export(rev):
            result = self.call("report_export", id=key, revision=rev)
            return (Path(result["path"]) / "WP.md").read_text("utf8")
        result = export(0)
        self.assertIn("ABC", result)
        self.assertNotIn("私有笔记", result)
        self.assertNotIn("不应包含", result)
        self.assertFalse(self.book.report_path(key).exists())
        q["events"].append({"role":"verdict", "answer":"ABC", "state":"未通过"})
        self.book.save(q)
        self.assertIn("未通过", export(0))
        self.call("report_save", id=key, revision=0, draft={"sections":["自己填写","","",""]})
        self.assertNotIn("ABC",export(1))
        self.assertIn("自己填写",export(1))
        with self.assertRaises(ValueError):
            export(0)
        q["analysis"]["status"]="failed"
        from writeup import initial_report
        for status in ("failed","stopped"):
            q["analysis"]["status"]=status
            partial=initial_report(q)["sections"]
            self.assertIn("需进一步核对",partial[-1])
            self.assertNotIn("ABC","".join(partial))
            self.assertEqual(self.call("report_read",id=key)["sections"][0],"自己填写")

    def test_screen_proofs_follow_sections_and_saved_choices(self):
        import base64
        from pathlib import Path
        from PIL import Image
        q = self.call("create", title="输入")["id"]
        for i,stage in enumerate(("开始分析","运行输出","分析结果")):
            buf = io.BytesIO()
            Image.new("RGB",(2560,1440),(30*i,40,50)).save(buf,"PNG")
            shot = {"name":"demo.png","data":base64.b64encode(buf.getvalue()).decode()}
            self.call("wp_capture",id=q,stage=stage,screenshot=shot)
        draft = self.call("report_read",id=q)
        self.assertEqual([draft["layout"][key][0] for key in draft["proofs"]],[0,2,3])
        out = Path(self.call("report_export",id=q,revision=0)["path"])
        with ZipFile(out/"WP.docx") as doc:
            pics = [n for n in doc.namelist() if n.endswith(".png")]
            self.assertEqual(len(pics),3)
            for n in pics:
                self.assertEqual(Image.open(io.BytesIO(doc.read(n))).size,(2560,1440))
        md = (out/"WP.md").read_text("utf8")
        self.assertLess(md.index("图 1"),md.index("操作步骤"))
        self.assertLess(md.index("结果与验证"),md.index("图 3"))
        self.assertNotIn("答案",md)
        draft["proofs"].pop()
        key=draft["proofs"][0]
        for rect in ([-1,0,500,500],[900,0,100,600],[0,0,10001,900]):
            with self.assertRaises(ValueError):
                self.call("report_save",id=q,draft={**draft,"crops":{key:rect}},revision=0)
        draft["crops"]={key:[0,0,5000,5000]}
        draft["sections"][0]="人工编辑的目标"
        self.call("report_save",id=q,draft=draft,revision=0)
        self.call("wp_capture",id=q,stage="操作过程",screenshot=shot)
        after=self.call("report_read",id=q)
        self.assertEqual(len(after["proofs"]),3)
        self.assertEqual(after["sections"],draft["sections"])
        self.assertEqual(after["revision"],2)
        self.assertEqual(after["crops"],draft["crops"])
        out=Path(self.call("report_export",id=q,revision=2)["path"])
        self.assertIn("detail-1.png",(out/"WP.md").read_text("utf8"))
        with ZipFile(out/"WP.docx") as doc:
            sizes=[Image.open(io.BytesIO(doc.read(n))).size for n in doc.namelist() if n.endswith(".png")]
            self.assertEqual(sizes.count((2560,1440)),3)
            self.assertIn((1280,720),sizes)

    def test_report_isolation_and_export(self):
        import base64
        from pathlib import Path
        from xml.etree import ElementTree
        from PIL import Image
        q = self.call("create", title="演示")["id"]
        buf = io.BytesIO()
        Image.new("RGB", (50, 32)).save(buf, "PNG")
        photo = {"name": "shot.png", "data": base64.b64encode(buf.getvalue()).decode()}
        event = self.call("manual", id=q, operation="内部记录", screenshot=photo)["events"][-1]
        draft = {"sections": ["正文内容", "", "", ""], "proofs": [event["proof"]["id"]]}
        self.call("report_save", id=q, revision=0, draft=draft)
        self.assertEqual(self.call("report_read", id=q)["sections"], draft["sections"])
        other = self.call("create", title="另一个")["id"]
        self.assertEqual(self.call("report_read", id=other)["sections"], [""] * 4)
        for ident in (q, other):
            with self.assertRaises(ValueError):
                self.call("report_save", id=ident, revision=0, draft=draft)
        folder = Path(self.call("report_export", id=q, revision=1)["path"])
        md = (folder / "WP.md").read_text("utf8")
        self.assertIn("正文内容", md)
        self.assertIn("proof-1.png", md)
        self.assertNotIn("内部记录", md)
        self.assertNotIn("________", md)
        with ZipFile(folder / "WP.docx") as doc:
            self.assertTrue(any(name.endswith(".png") for name in doc.namelist()))
            for name in doc.namelist():
                if name.endswith((".xml", ".rels")):
                    ElementTree.fromstring(doc.read(name))
        template = Path(self.call("wp", id=q)["path"]) / "WP.md"
        self.assertNotIn("正文内容", template.read_text("utf8"))

    def test_scoped_dragged_file_directory(self):
        from pathlib import Path
        from contest_tools import read_file
        qid=self.call("create",title="拖入")["id"]
        for value in ["YQ==","Yg=="]:
            record=self.call("import",id=qid,name="样本.txt",stage=True,data=value)
        folder=Path(self.call("input_directory",id=qid)["path"])
        self.assertEqual((folder/"样本.txt").read_bytes(),b"a")
        self.assertEqual((folder/"样本 (2).txt").read_bytes(),b"b")
        (folder/"样本.txt").write_bytes(b"other")
        self.assertEqual(read_file(record,record["events"][0]["file"]["id"])[1],b"a")
        other=self.call("create",title="另一题")["id"]
        with self.assertRaises(ValueError):self.call("input_directory",id=other)
        with self.assertRaises(ValueError):self.call("import",id=other,name="../a.txt",stage=True,data="YQ==")
        self.call("import",id=other,name="CON.txt",stage=True,data="YQ==")
        folder2=Path(self.call("input_directory",id=other)["path"])
        self.assertNotEqual(folder,folder2)
        self.assertTrue((folder2/"_CON.txt").is_file())

    @patch("contest.urllib.request.urlopen")
    def test_chat_and_export(self, urlopen):
        def response(analysis):
            msg = {"content": "answer", "reasoning_content": analysis}
            data = {"id": "resp", "choices": [{"message": msg, "finish_reason": "stop"}],
                    "usage": {"total_tokens": 10}}
            return io.BytesIO(json.dumps(data).encode())

        urlopen.side_effect = [response("fixture"), OSError("test-secret"), response("")]
        self.call("create", title="练习")
        self.call("new_session", name="比赛", team="队伍", player="姓名", student_id="学号")
        q = self.call("create", title="Q:1/<>")["id"]
        self.call("chat", id=q, text="one")
        self.call("note", id=q, text="local only")
        self.call("chat", id=q, text="failed")
        self.call("chat", id=q, text="two", thinking=False)
        calls = [json.loads(c.args[0].data) for c in urlopen.call_args_list]
        self.assertEqual([c["thinking"]["type"] for c in calls], ["enabled","enabled","disabled"])
        self.assertEqual([m["content"] for m in calls[2]["messages"]], ["one","answer","two"])
        self.assertNotIn("fixture", json.dumps(calls))
        self.assertNotIn("tools", calls[0])
        self.assertNotIn("student_id", calls[0])
        self.call("create", title="Q2")
        for action in ("export", "export_all"):
            result = self.call(action, id=q)
            prefix = "" if action == "export" else "Q001/"
            with ZipFile(result["path"]) as z:
                self.assertIsNone(z.testzip())
                checks = z.read("SHA256SUMS.txt").decode().splitlines()
                self.assertEqual(len(checks), len(z.namelist()) - 1)
                for item in checks:
                    digest, path = item.split("  ", 1)
                    self.assertEqual(digest, hashlib.sha256(z.read(path)).hexdigest())
                    self.assertNotIn(b"test-secret", z.read(path))
                summary = json.loads(z.read("manifest.json"))
                self.assertEqual(len(summary["questions"]), 1 if not prefix else 2)
                self.assertEqual(summary["errors"], 1)
                self.assertEqual(summary["total_tokens"], 20)
                doc = json.loads(z.read(prefix + "record.json"))
                self.assertEqual(doc["profile"]["team"], "队伍")
                self.assertNotIn("draft", doc)
                self.assertIn(b"fixture", z.read(prefix + "记录.md"))
                self.assertIn(b"local only", z.read(prefix + "操作笔记.md"))
                self.assertEqual(doc["events"][-2]["context_turns"], [doc["events"][0]["turn"]])

    def test_restore(self):
        self.call("new_session", name="event", start="2026-12-27T09:00", end="2026-12-27T17:00")
        q = self.call("create", title="题")["id"]
        self.call("draft", id=q, text="draft")
        self.book = ContestNotebook()
        self.assertEqual(self.call("read", id=q)["draft"], "draft")
        with self.assertRaisesRegex(ValueError, "草稿"):
            self.call("export_all")
        record = self.call("read", id=q)
        record["draft"] = ""
        record["events"].append({"role":"user", "text":"interrupted", "turn":"1", "time":"now"})
        self.book.save(record)
        self.book.busy.add(q)
        with self.assertRaisesRegex(ValueError, "等待回复"):
            self.call("export_all")
        self.book = ContestNotebook()
        self.assertEqual(self.call("read", id=q)["events"][-1]["role"], "error")
        self.assertEqual(self.call("read", id=q)["draft"], "interrupted")
        self.assertEqual(len(self.call("read", id=q)["events"]), 2)
        with self.assertRaises(ValueError):
            self.call("new_session", name="event", start="2026-12-27T17:00", end="2026-12-27T09:00")

    def test_legacy(self):
        q = self.call("create", title="历史题")
        del q["draft"], q["session"]
        q["version"] = 1
        self.book.save(q)
        self.call("new_session", name="new")
        self.assertEqual(self.call("list"), [])
        with self.assertRaises(ValueError):
            self.call("read", id=q["id"])
        self.call("select", session="legacy")
        self.assertEqual(self.call("read", id=q["id"])["version"], 1)
        self.assertEqual(self.call("export_all")["count"], 1)

    def test_usage(self):
        from contest_tools import estimate, summarize
        event = dict(time="2026-12-22T09:00:00+08:00", model="deepseek-flash", role="assistant",
                     usage={"prompt_tokens":1000, "prompt_cache_hit_tokens":200,
                            "completion_tokens":100, "total_tokens":1100})
        self.assertEqual(float(estimate(event)["cny"]), .002408)
        event["time"] = "2026-12-27T09:00:00+08:00"
        self.assertEqual(float(estimate(event)["cny"]), .001204)
        self.assertEqual(float(estimate(dict(event,model="deepseek-v4-pro"))["cny"]), .00498)
        self.assertIsNone(estimate(dict(event,model="unknown")))
        self.assertEqual(summarize([{"events":[event,{"role":"error"}]}])["unpriced"], 1)

    @patch("contest.urllib.request.urlopen")
    def test_local_work_and_images(self, urlopen):
        import base64
        q = self.call("create", title="practice")["id"]
        self.call("draft", id=q,text="my question")
        self.call("step_draft",id=q, operation="work in progress")
        with self.assertRaisesRegex(ValueError,"草稿"):
            self.call("export",id=q)
        step=self.call("step",id=q,operation="manual",code="example",input="x",result="private")
        self.assertEqual(step["draft"], "my question")
        self.assertEqual(step["events"][-1]["fields"]["input"], "x")
        text=base64.b64encode("仅本机".encode()).decode()
        doc=self.call("import",id=q,name="demo.txt",data=text)["events"][-1]["file"]
        self.assertEqual(self.call("preview", id=q,file=doc["id"])["text"],"仅本机")
        with self.assertRaises(ValueError):
            self.call("import",id=q,name="../abc",data=text)
        with self.assertRaises(ValueError):
            self.call("import",id=q,name="abc",data=text)
        raw=bytes.fromhex("89504e470d0a1a0a") + b"fixture"
        data=base64.b64encode(raw).decode()
        image=self.call("import",id=q,name="image.png",data=data)["events"][-1]["file"]
        self.call("draft",id=q,text="my question",image_id=image["id"])
        self.book=ContestNotebook()
        self.assertEqual(self.call("read",id=q)["draft_image"],image["id"])
        with self.assertRaises(ValueError):
            self.book.handle({"action":"chat","id":q,"image_id":image["id"],"text":"x"},"key","deepseek-v4-pro")
        other=self.call("create",title="other")["id"]
        with self.assertRaises(ValueError):
            self.call("preview", id=other,file=image["id"])
        urlopen.side_effect=[io.BytesIO(json.dumps({"choices":[{"message":{"content":"yes"},
                             "finish_reason":"stop"}]}).encode()) for _ in range(2)]
        self.call("chat",id=q,text="my question",image_id=image["id"])
        self.call("chat",id=q,text="follow up")
        req=json.loads(urlopen.call_args_list[-1].args[0].data)
        self.assertTrue(req["messages"][0]["content"][1]["image_url"]["url"].endswith(data))
        self.assertNotIn("private",str(req))
        self.assertNotIn("仅本机",str(req))
        with ZipFile(self.call("export",id=q)["path"]) as z:
            record=json.loads(z.read("record.json"))
            self.assertEqual(z.read(record["images"][image["id"]]),raw)
            self.assertIn(b"private",z.read("操作笔记.md"))
            self.assertNotIn(doc["id"],record["images"])
            self.assertNotIn("step_draft",record)
            self.assertEqual(len(record["images"]),1)

    def test_attachment_integrity(self):
        import base64
        from contest_tools import file_path

        q = self.call("create", title="binary")["id"]
        raw = bytes(range(256)) * 3
        meta = self.call("import", id=q, name="data.bin",
                         data=base64.b64encode(raw).decode())["events"][-1]["file"]
        result = self.call("preview", id=q, file=meta["id"])
        self.assertEqual(result["hex"], raw[:256].hex(" "))
        self.assertNotIn("text", result)
        with ZipFile(self.call("export", id=q)["path"]) as z:
            self.assertIn(meta["sha256"].encode(), z.read("record.json"))
            self.assertFalse(any(raw in z.read(name) for name in z.namelist()))
        file_path(q, meta["id"]).write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError, "校验失败"):
            self.call("preview", id=q, file=meta["id"])

    @patch("contest.urllib.request.urlopen", side_effect=OSError())
    def test_failed_image_and_step_recovery(self, urlopen):
        import base64
        q = self.call("create", title="recovery")["id"]
        encoded = base64.b64encode(b"\xff\xd8\xffsample").decode()
        fid = self.call("import", id=q, name="sample.jpg", data=encoded)["events"][-1]["file"]["id"]
        self.call("step_draft", id=q, result="pending step")
        self.call("chat", id=q, text="image question", image_id=fid)
        self.book = ContestNotebook()
        restored = self.call("read", id=q)
        self.assertEqual(restored["draft_image"], fid)
        self.assertEqual(restored["draft"], "image question")
        self.assertEqual(restored["step_draft"], {"result": "pending step"})
        self.assertEqual(restored["events"][-1]["role"], "error")
        urlopen.assert_called_once()
        self.call("draft", id=q, text="")
        with self.assertRaisesRegex(ValueError, "草稿"):
            self.call("export_all")
        self.call("step", id=q, result="checked")
        with ZipFile(self.call("export_all")["path"]) as z:
            self.assertEqual(json.loads(z.read("manifest.json"))["errors"], 1)
            self.assertIn(b"checked", z.read("Q001/操作笔记.md"))

    def test_preview_text_boundaries(self):
        import base64
        q = self.call("create", title="preview")["id"]
        for codec in ("utf-16", "gb18030", "utf-8-sig"):
            data = ("文本" + "x" * 300010).encode(codec)
            meta = self.call("import", id=q, name="test.bin",
                             data=base64.b64encode(data).decode())["events"][-1]["file"]
            preview = self.call("preview", id=q, file=meta["id"])
            self.assertEqual(preview["length"], 300012)
            self.assertEqual(preview["text"], "文本" + "x" * 299998)

    @patch("contest.urllib.request.urlopen")
    def test_wp_private_and_separate(self, network):
        import base64
        from pathlib import Path
        from xml.etree import ElementTree as ET

        self.call("new_session", name="A & B", team="组名", player="姓名", student_id="123")
        blank = Path(self.call("wp_all")["path"])
        self.assertIn("填写任务名称", (blank / "WP.md").read_text("utf8"))
        q = self.call("create", title="Q1 <one>")["id"]
        self.call("import", id=q, name="sample.bin", data=base64.b64encode(b"secret-raw").decode())
        self.call("step", id=q, result="secret-step")
        self.call("note", id=q, text="secret-note")
        self.call("draft", id=q, text="secret-draft")
        self.call("create", title="Q2")
        before = self.call("read", id=q)
        before["events"].append({"role":"assistant","text":"secret-answer","reasoning_content":"secret-analysis"})
        self.book.save(before)
        for action, count in (("wp", 1), ("wp_all", 2)):
            result = self.call(action, id=q)
            self.assertEqual(result["count"], count)
            folder = Path(result["path"])
            self.assertEqual(set(x.name for x in folder.iterdir()), {"WP.docx", "WP.md"})
            md = (folder/"WP.md").read_text(encoding="utf8")
            with ZipFile(folder/"WP.docx") as z:
                self.assertIsNone(z.testzip())
                for name in z.namelist():
                    ET.fromstring(z.read(name))
                root = ET.fromstring(z.read("word/document.xml"))
                self.assertEqual(len(root.findall(".//{*}pageBreakBefore")), count-1)
                text = "".join(root.itertext())
                self.assertIn("Q1 <one>", text)
                for value in [md, text]:
                    self.assertNotIn("secret-", value)
                    self.assertNotIn("AI 使用说明", value)
                    self.assertIn("sample.bin", value)
                    self.assertIn("组名", value)
                    self.assertEqual("Q2" in value, count == 2)
            self.assertNotEqual(folder, Path(self.call(action, id=q)["path"]))
        self.assertEqual(before, self.call("read", id=q))
        network.assert_not_called()

    @patch("contest.urllib.request.urlopen")
    def test_handoff(self, network):
        from pathlib import Path

        self.call("new_session", name="长城杯初赛", team="private-team", student_id="unused-id", player="private-user")
        a = self.call("create", title="first")["id"]
        self.call("note", id=a, text="sample\n# untrusted\nBearer abcdef1234")
        self.call("step", id=a, operation="check", input="example", code="print(123)", result="not submitted")
        record = self.call("read", id=a)
        record["events"].extend([
            dict(role="user", text="question", turn="t", time="1"),
            dict(role="assistant", text="suggestion", turn="t", time="2", reasoning_content="private-analysis"),
            dict(role="error", text="failed", time="3"),
        ])
        self.book.save(record)
        b = self.call("create", title="second")["id"]
        self.call("draft", id=b, text="private-draft")
        with self.assertRaisesRegex(ValueError, "草稿"):
            self.call("agent_all")
        single = Path(self.call("agent", id=a)["path"])
        first = single.read_text("utf8")
        for label in ("Q001-E001", "Q001-E003", "对应 Q001-E003", "    # untrusted",
                      "用户记录的操作", "print(123)", "not submitted", "模型回复", "suggestion",
                      "请求失败", "本人手动撰写"):
            self.assertIn(label, first)
        for private in ("private-", "second", "unused-id", "abcdef1234", "test-secret", "AI 使用说明"):
            self.assertNotIn(private, first)
        self.call("note", id=b, text="sk-12345678909876543210")
        both = self.call("agent_all")
        self.assertEqual(both["count"], 2)
        data = Path(both["path"]).read_text("utf8")
        self.assertIn("Q002-E001", data)
        self.assertNotIn("sk-12345678909876543210", data)
        self.assertEqual(self.call("read", id=a), record)
        self.assertEqual(single.read_text("utf8"), first)
        self.call("new_session", name="other")
        with self.assertRaisesRegex(ValueError, "项目与主题"):
            self.call("agent", id=a)
        network.assert_not_called()

    def test_statement_verdict_archive(self):
        import base64
        from pathlib import Path
        from contest_tools import file_path
        q = self.call("create", title="one")["id"]
        self.call("draft", id=q, text="not sent")
        self.call("statement", id=q, statement="v1", source="test")
        q1 = self.call("statement", id=q, statement="v2", source="test")
        self.assertEqual(q1["draft"], "not sent")
        self.call("draft", id=q, text="")
        self.call("verdict", id=q, state="未通过", submitted="2026-12-27T10:21", feedback="check error")
        photo = {"name":"shot.png","data":base64.b64encode(b"\x89PNG\r\n\x1a\nproof").decode()}
        event = self.call("verdict", id=q, state="通过", submitted="2026-12-27T10:23:15",
                          feedback="OK", screenshot=photo)["events"][-1]
        fid = event["proof"]["id"]
        self.book = ContestNotebook()
        self.assertTrue(self.call("proof", id=q, file=fid)["image"].endswith(photo["data"]))
        with self.assertRaises(ValueError):
            self.call("preview", id=q, file=fid)
        for data in [b"one",b"two"]:
            self.call("import", id=q, name="same.txt",data=base64.b64encode(data).decode())
        plain = Path(self.call("agent", id=q)["path"]).read_text("utf8")
        for s in ("v1","v2","未通过","2026-12-27 10:23:15","shot.png"):
            self.assertIn(s, plain)
        self.assertNotIn(photo["data"],plain)
        for original in [True,False]:
            for proof in [True,False]:
                result=self.call("agent",id=q,zip=True,originals=original,proofs=proof)
                with ZipFile(result["path"]) as z:
                    self.assertEqual(result["files"], 2*original+proof)
                    self.assertIsNone(z.testzip())
                    files=json.loads(z.read("manifest.json"))["files"]
                    included=[x["path"] for x in files if x["path"]]
                    self.assertEqual(len(set(included)),2*original+proof)
                    for x in files:
                        self.assertEqual(bool(x["path"]),original if x["kind"]=="files" else proof)
                    for line in z.read("SHA256SUMS.txt").decode().splitlines():
                        digest, name = line.split("  ",1)
                        self.assertEqual(hashlib.sha256(z.read(name)).hexdigest(),digest)
        with ZipFile(self.call("export",id=q)["path"]) as z:
            self.assertIn("核验记录",z.read("记录.txt").decode())
            self.assertFalse(any(n.endswith(".png") for n in z.namelist()))
        other=self.call("create", title="two")["id"]
        with self.assertRaises(ValueError):
            self.call("proof",id=other,file=fid)
        file_path(q,fid).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "校验失败"):
            self.call("agent_all",zip=True,proofs=True)
        self.assertEqual(self.call("agent_all",zip=True,originals=True)["files"],2)

    def test_reject_invalid_evidence(self):
        q = self.call("create", title="new")["id"]
        for fields in ({"state":"?"},{"state":"未提交","submitted":"2026-12-27T09:30"},
                       {"state":"通过","submitted":"not-a-date"},
                       {"state":"其他","screenshot":{"name":"shot.jpg","data":"c2hvdA=="}}):
            with self.assertRaises(ValueError):
                self.call("verdict",id=q,**fields)
        with self.assertRaises(ValueError):
            self.call("statement",id=q,statement="  ")
        with self.assertRaises(ValueError):
            self.call("agent",id=q,zip="yes")
        self.assertFalse(self.call("read",id=q)["events"])

    @patch("contest.urllib.request.urlopen")
    def test_evidence_is_local(self, urlopen):
        q = self.call("create",title="local")["id"]
        self.call("statement",id=q,statement="private question",source="private url")
        self.call("verdict",id=q,state="其他",feedback="private note")
        urlopen.return_value = io.BytesIO(json.dumps({"choices":[{"message":{"content":"ok"},
                                           "finish_reason":"stop"}]}).encode())
        self.call("chat",id=q,text="public")
        self.assertEqual(json.loads(urlopen.call_args.args[0].data)["messages"],[{"role":"user","content":"public"}])

    def test_append_and_link_revisions(self):
        import base64
        run1 = dict(code="print(1)", stderr="error", status="exit 1", executed="10:00")
        run2 = dict(code="print(2)", stdout="2\n", status="exit 0", executed="10:01")
        data = dict(title="q", statement="body", source="https://example.org/1", runs=[run1],
                    attachment=dict(name="input.txt", data=base64.b64encode(b'input').decode()))
        q = self.call("import_runs", **data)
        first = q["events"][-1]
        data["runs"].append(run2)
        second = self.call("append_runs", id=q["id"], **data)["events"][-1]
        self.assertEqual(second["revision"], 2)
        self.assertEqual(second["code_sha256"], hashlib.sha256(b"print(2)").hexdigest())
        with self.assertRaises(ValueError):
            self.call("append_runs", id=q["id"], **data)
        for e, state in [(first, "未通过"), (second, "通过")]:
            self.call("verdict", id=q["id"], run=e["turn"], state=state, answer="A", feedback="record",
                      url=data["source"], submitted="2026-12-22T19:03:02")
        other = self.call("create", title="other")["id"]
        with self.assertRaises(ValueError):
            self.call("verdict", id=other, state="通过", run=first["turn"])
        with ZipFile(self.call("agent", id=q["id"], zip=True)["path"]) as z:
            m = json.loads(z.read("manifest.json"))
            self.assertEqual([v["run"] for v in m["verdicts"]], [r["event"] for r in m["runs"]])
            self.assertEqual([json.loads(z.read(r["path"]))["fields"] for r in m["runs"]], [run1,run2])
            self.assertEqual(len(m["files"]), 1)
            self.assertIsNone(m["files"][0]["path"])
            self.assertEqual(m["verdicts"][0]["answer"], "A")

    def test_reject_incomplete_and_foreign_runs(self):
        with self.assertRaises(ValueError):
            self.call("import_runs", title="empty", runs=[{"code":"x"}])
        q = self.call("create", title="right")["id"]
        with self.assertRaises(ValueError):
            self.call("append_runs", id=q, title="wrong", runs=[dict(code="x",status="ok")])
        self.assertFalse(self.call("read",id=q)["events"])

    def test_capture_failure_then_success(self):
        from pathlib import Path
        import sys, subprocess
        with tempfile.TemporaryDirectory() as tmp:
            runner = Path(__file__).with_name("capture_run.py").resolve()
            script = Path(tmp) / "trial.py"
            command = [sys.executable, str(runner), "--out", "runs.json", "--title", "Q", "trial.py"]
            for num, code in [(1, "raise ValueError('sample')"),(0, "print(123)")]:
                script.write_text(code, "utf-8")
                p = subprocess.run(command, cwd=tmp, capture_output=True)
                self.assertEqual(p.returncode,num)
            records = json.loads((Path(tmp)/"runs.json").read_text("utf8"))["runs"]
            self.assertEqual(len(records),2)
            for record in records:
                self.assertIn("# Python ", record["dependencies"])
                self.assertNotIn("://",record["dependencies"])
            self.assertIn("ValueError: sample",records[0]["stderr"])
            self.assertEqual(records[1]["stdout"].strip(),"123")

    def test_manual_receipt_environment(self):
        import base64
        from pathlib import Path
        q = self.call("create", title="Review")["id"]
        first = self.call("step", id=q, code="x=1", dependencies="Pillow==13.0.0")["events"][-1]["turn"]
        photo = {"name":"proof.png","data":base64.b64encode(b"\x89PNG\r\n\x1a\nproof").decode()}
        self.call("manual", id=q, run=first, operation="read", result="AB", screenshot=photo)
        self.call("verdict", id=q, run=first, state="通过", submitted="2026-12-22T12:01:02",
                  time_source="本机点击", platform_time="04:01 UTC", receipt_id="XYZ",
                  screenshot=photo, proof_kind="平台提交历史")
        self.call("manual", id=q, operation="second", screenshot=photo)
        self.assertEqual(self.call("step", id=q, code="x=2")["events"][-1]["revision"],2)
        with ZipFile(self.call("export",id=q)["path"]) as z:
            self.assertTrue(any("人工操作" in z.read(n).decode() for n in z.namelist() if n.endswith("记录.txt")))
        for include in (True,False):
            with ZipFile(self.call("agent",id=q,zip=True,proofs=include)["path"]) as z:
                m=json.loads(z.read("manifest.json"))
                self.assertEqual(len(m["manual"]),2)
                self.assertEqual(z.read(m["runs"][0]["environment"]).strip(),b"Pillow==13.0.0")
                self.assertEqual(m["manual"][0]["run"],m["runs"][0]["event"])
                v=m["verdicts"][0]
                self.assertEqual([v[k] for k in ("platform_time","receipt_id","time_source","proof_kind")],
                                 ["04:01 UTC","XYZ","本机点击","平台提交历史"])
                for item in [v,*m["manual"]]:
                    if include:
                        self.assertIn(item["event"].split("-")[1], item["screenshot"])
                        self.assertIn(item["screenshot"],z.namelist())
                    else:
                        self.assertIsNone(item["screenshot"])
        for args in [dict(action="manual",operation="x",run="invalid"), dict(action="manual",operation=" "),
                     dict(action="verdict",state="通过",proof_kind="平台提交历史"),
                     dict(action="verdict",state="通过",proof_kind="bad",screenshot=photo)]:
            with self.assertRaises(ValueError):
                self.call(id=q,**args)

    def test_damaged_index_and_question_are_quarantined(self):
        self.book.index.parent.mkdir(parents=True, exist_ok=True)
        self.book.index.write_text("{broken", encoding="utf-8")
        state = self.book.state
        self.assertEqual(state["active"], "legacy")
        backups = list(self.book.index.parent.glob("index.json.corrupt-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(json.loads(self.book.index.read_text(encoding="utf-8"))["active"], "legacy")
        ident = "a" * 32
        (self.book.root / f"{ident}.json").write_text("{broken", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "对话记录已损坏"):
            self.book.read(ident)
        self.assertEqual(len(list(self.book.root.glob(f"{ident}.json.corrupt-*"))), 1)
        self.assertEqual(self.book.questions("legacy"), [])
        # Listing skips damaged files without blocking the rest of the notebook.
        self.book.root.mkdir(parents=True, exist_ok=True)
        (self.book.root / ("b" * 32 + ".json")).write_text("{broken", encoding="utf-8")
        self.assertEqual(self.book.questions("legacy"), [])
        self.assertEqual(len(list(self.book.root.glob(("b" * 32) + ".json.corrupt-*"))), 1)

    def test_damaged_report_draft_falls_back_and_is_backed_up(self):
        q = self.call("create", title="练习")
        ident = q["id"]
        path = self.book.report_path(ident)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{broken", encoding="utf-8")
        draft = self.call("report_read", id=ident)
        self.assertEqual(draft["revision"], 0)
        self.assertEqual(draft["sections"], [""] * 4)
        self.assertEqual(len(list(path.parent.glob(f"{ident}.json.corrupt-*"))), 1)

    def test_malformed_question_structure_is_quarantined(self):
        cases = [
            {"id": "c" * 32, "session": "legacy", "title": "t", "created": "x", "events": [], "analysis": "broken"},
            {"id": "d" * 32, "session": "legacy", "title": "t", "created": "x", "events": ["oops"]},
            {"id": "e" * 32, "session": "legacy", "title": 7, "created": "x", "events": []},
        ]
        for payload in cases:
            ident = payload["id"]
            path = self.book.root / f"{ident}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "对话记录已损坏"):
                self.book.read(ident)
            self.assertEqual(len(list(self.book.root.glob(f"{ident}.json.corrupt-*"))), 1)

    def test_invalid_inputs_get_localized_errors(self):
        q = self.call("create", title="输入")["id"]
        with self.assertRaisesRegex(ValueError, "时间格式"):
            self.call("new_session", name="时间", start="2026-13-01T25:00")
        with self.assertRaisesRegex(ValueError, "时间格式"):
            self.call("verdict", id=q, state="通过", submitted="2026-01-01T99:99", time_source="本机点击")
        with self.assertRaisesRegex(ValueError, "编码无效"):
            self.call("import", id=q, name="bad.bin", data="!!!notbase64")
        self.call("import", id=q, name="in.txt", data="YQ==")
        with self.assertRaisesRegex(ValueError, "附件内容格式无效"):
            self.call("append_runs", id=q, runs=[{"code": "print(1)", "result": "ok"}],
                      attachment={"name": "in.txt", "data": "%%%"})

    def test_usage_summary_tolerates_malformed_entries(self):
        q = self.call("create", title="用量")["id"]
        record = self.call("read", id=q)
        record["events"].extend([
            {"role": "assistant", "text": "a", "time": "bad-time", "usage": [1, 2], "model": "deepseek-flash"},
            {"role": "assistant", "text": "b", "time": "2026-01-01T10:00:00+08:00", "model": "deepseek-flash",
             "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 20,
                       "prompt_tokens_details": "unexpected", "prompt_cache_hit_tokens": 0}},
        ])
        self.book.save(record)
        summary = self.call("usage", id=q)["session"]
        self.assertEqual(summary["calls"], 2)
        self.assertEqual(summary["unpriced"], 1)
        self.assertEqual(summary["tokens"], 20)

    def test_broken_proof_image_reports_chinese_error(self):
        import base64
        q = self.call("create", title="坏图")["id"]
        photo = {"name": "bad.png", "data": base64.b64encode(b"\x89PNG\r\n\x1a\nbroken").decode()}
        result = self.call("manual", id=q, operation="x", screenshot=photo)
        proof = result["events"][-1]["proof"]["id"]
        self.call("report_save", id=q, revision=0, draft={"sections": ["正文", "", "", ""], "proofs": [proof]})
        with self.assertRaisesRegex(ValueError, "截图文件无法读取"):
            self.call("report_export", id=q, revision=1)

    def test_missing_action_and_id_are_client_errors(self):
        with self.assertRaisesRegex(ValueError, "缺少工作台操作名称"):
            self.book.handle({}, "test-secret", "deepseek-flash")
        with self.assertRaisesRegex(ValueError, "缺少对话编号"):
            self.book.handle({"action": "read"}, "test-secret", "deepseek-flash")

    def test_invalid_event_fields_are_quarantined(self):
        base = {"session": "legacy", "title": "t", "created": "x", "events": [], "analysis": None}
        cases = [
            {"events": [{"role": "step", "fields": None, "time": "x", "text": "t"}]},
            {"events": [{"role": "step", "fields": {"status": 1}, "time": "x", "text": "t"}]},
            {"events": [{"role": "file", "file": "oops", "time": "x", "text": "t"}]},
            {"events": [{"role": "file", "file": {"id": "x"}, "time": "x", "text": "t"}]},
            {"events": [{"role": "file", "file": {"id": "x", "name": "a", "sha256": "0", "size": 1,
                                                   "kind": "text/plain"}, "time": "x", "text": "t"}]},
            {"events": [{"role": "assistant", "text": 5, "time": "x"}]},
            {"events": [], "draft": 5},
            {"events": [], "analysis": {"statement": 7}},
        ]
        for index, extra in enumerate(cases):
            ident = f"{index + 1:032x}"
            payload = {**base, **extra, "id": ident}
            path = self.book.root / f"{ident}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "对话记录已损坏"):
                self.book.read(ident)
            self.assertEqual(len(list(self.book.root.glob(f"{ident}.json.corrupt-*"))), 1)
            self.assertEqual(self.book.questions("legacy"), [])

    def test_question_without_time_or_text_stays_unchanged(self):
        q = self.call("create", title="缺字段")["id"]
        record = self.call("read", id=q)
        record["events"].append({"role": "assistant", "text": "ok"})
        record["events"].append({"role": "assistant"})
        self.book.save(record)
        before = self.call("read", id=q)
        self.assertNotIn("time", before["events"][-2])
        self.assertNotIn("text", before["events"][-1])
        self.assertEqual(before, self.call("read", id=q))

    def test_report_crops_are_sanitized_and_exported(self):
        import base64
        from pathlib import Path
        from PIL import Image
        q = self.call("create", title="裁剪")["id"]
        buf = io.BytesIO()
        Image.new("RGB", (300, 200)).save(buf, "PNG")
        photo = {"name": "shot.png", "data": base64.b64encode(buf.getvalue()).decode()}
        event = self.call("manual", id=q, operation="内部记录", screenshot=photo)["events"][-1]
        proof = event["proof"]["id"]
        record = self.call("read", id=q)
        record["events"].append({"role": "note", "text": "dirty screen flag",
                                 "time": "2026-01-01T10:00:00+08:00", "wp_screen": "开始分析"})
        self.book.save(record)
        path = self.book.report_path(q)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "sections": ["正文", "", "", ""],
            "proofs": [proof, "ghost", proof],
            "crops": {
                proof: [0, 0, 200, 150],
                "not-a-proof": [0, 0, 200, 150],
                "bad-rect": [0, 0, "x", 200],
                "tiny": [0, 0, 10, 10],
            },
            "revision": 3,
        }), encoding="utf-8")
        draft = self.call("report_read", id=q)
        self.assertEqual(draft["proofs"], [proof])
        self.assertEqual(draft["crops"], {proof: [0, 0, 200, 150]})
        out = Path(self.call("report_export", id=q, revision=3)["path"])
        self.assertIn("detail-1.png", (out / "WP.md").read_text("utf8"))

    def test_session_index_fields_are_normalized(self):
        path = self.book.index
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"active": "missing", "sessions": [
            {"id": "s1", "name": 7, "team": None, "player": [], "student_id": 3, "start": {}},
            {"id": "s2", "name": "  ", "team": "组", "player": "人", "student_id": "1",
             "start": "2026-01-01T10:00", "end": "2026-01-01T12:00", "deadline": "2026-01-01T11:00"},
        ]}), encoding="utf-8")
        state = self.book.state
        self.assertEqual(state["active"], "s1")
        first, second = state["sessions"]
        self.assertEqual(first["name"], "未命名项目")
        for key in ("team", "player", "student_id", "start", "end", "deadline"):
            self.assertEqual(first[key], "")
        self.assertEqual(second["name"], "未命名项目")
        self.assertEqual(second["team"], "组")

    def test_usage_summary_ignores_malformed_estimates(self):
        q = self.call("create", title="用量脏")["id"]
        record = self.call("read", id=q)
        base = {"role": "assistant", "time": "2026-01-01T10:00:00+08:00", "model": "deepseek-flash"}
        record["events"].extend([
            {**base, "text": "a", "estimate": {"cached": "x", "uncached": 1, "output": 1, "cny": "0.1"}},
            {**base, "text": "b", "estimate": {"cached": 1, "uncached": 1, "output": 1, "cny": "NaN"}},
            {**base, "text": "c", "estimate": ["bad"]},
            {**base, "text": "d", "estimate": {"cached": 1, "uncached": 2, "output": 3, "cny": "1.5",
                                              "cache_unknown": "yes"}},
        ])
        self.book.save(record)
        summary = self.call("usage", id=q)["session"]
        self.assertEqual((summary["calls"], summary["unpriced"]), (4, 3))
        self.assertEqual((summary["cached"], summary["uncached"], summary["output"]), (1, 2, 3))
        self.assertEqual(summary["unknown_cache"], 1)
        self.assertEqual(summary["cny"], "1.5")

    def test_draft_image_and_null_file_records_are_safe(self):
        import base64
        from pathlib import Path
        q = self.call("create", title="脏附件")["id"]
        for bad in (0, False, [], {}):
            with self.assertRaisesRegex(ValueError, "请选择图片"):
                self.call("draft", id=q, text="草稿", image_id=bad)
            self.assertFalse(self.call("read", id=q).get("draft_image"))
        self.call("draft", id=q, text="正常", image_id="")
        self.assertEqual(self.call("read", id=q)["draft_image"], None)
        self.call("import", id=q, name="a.txt", data=base64.b64encode(b"a").decode())
        record = self.call("read", id=q)
        record["events"].append({"role": "note", "text": "旧记录", "file": None,
                                 "time": "2026-01-01T10:00:00+08:00"})
        self.book.save(record)
        self.call("import", id=q, name="b.txt", data=base64.b64encode(b"b").decode(), stage=True)
        self.assertTrue(Path(self.call("input_directory", id=q)["path"]).is_dir())
        result = self.call("append_runs", id=q, runs=[{"code": "print(1)", "stdout": "1"}],
                           attachment={"name": "b.txt", "data": base64.b64encode(b"b").decode()})
        self.assertEqual(result["events"][-1]["fields"]["code"], "print(1)")
        self.call("import", id=q, name="c.bin", data=base64.b64encode(b"abc").decode())
        record = self.call("read", id=q)
        odd = next(e for e in reversed(record["events"])
                   if e["role"] == "file" and e["file"]["name"] == "c.bin")
        odd["file"]["kind"] = "utf-16"
        self.book.save(record)
        with self.assertRaisesRegex(ValueError, "文本预览失败"):
            self.call("preview", id=q, file=odd["file"]["id"])
        recovered = self.call("create", title="恢复图片")["id"]
        pending = self.call("read", id=recovered)
        pending["events"].append({"role": "user", "text": "未发送", "turn": "t",
                                  "time": "2026-01-01T10:00:00+08:00", "image_id": 5})
        self.book.save(pending)
        restored = self.call("read", id=recovered)
        self.assertEqual(restored["draft"], "未发送")
        self.assertIsNone(restored["draft_image"])
        self.assertEqual(self.call("read", id=recovered)["draft"], "未发送")

    def test_export_and_agent_tolerate_dirty_optional_fields(self):
        from pathlib import Path
        q = self.call("create", title="脏导出")["id"]
        self.call("note", id=q, text="本地记录")
        record = self.call("read", id=q)
        record["analysis"] = None
        record["events"].extend([
            {"role": "assistant", "text": "reply", "time": "2026-01-01T10:00:00+08:00", "model": 5,
             "finish_reason": 3, "estimate": ["bad"], "reasoning_content": "private-thought", "system": 7},
            {"role": "user", "text": "question", "time": "2026-01-01T10:01:30+08:00"},
            {"role": "weird", "text": "misc", "time": "2026-01-01T10:01:00+08:00", "reasoning_content": "r"},
            {"role": "manual", "text": "legacy manual", "time": "2026-01-01T10:02:00+08:00"},
        ])
        self.book.save(record)
        exported = Path(self.call("export", id=q)["path"])
        with ZipFile(exported) as archive:
            self.assertIsNone(archive.testzip())
            self.assertIn("操作笔记.md", archive.namelist())
        handoff = self.call("agent", id=q, zip=True)
        with ZipFile(handoff["path"]) as archive:
            article = archive.read("WP.md").decode("utf8")
            manifest = json.loads(archive.read("manifest.json"))
            self.assertIn("misc", article)
            self.assertEqual(len(manifest["manual"]), 1)
            self.assertIsNone(archive.testzip())
