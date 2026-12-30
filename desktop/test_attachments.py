import base64
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from contest import ContestNotebook


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {"CAIRN_DESKTOP_STORAGE_ROOT": temp.name})
        env.start()
        self.addCleanup(env.stop)
        self.book = ContestNotebook()
        self.ident = None
        self.ident = self.call("create", title="文件")["id"]

    def call(self, action, **values):
        return self.book.handle(dict(action=action, session="legacy", id=self.ident, **values), "dummy", "deepseek-flash")

    def add(self, name, raw):
        data = base64.b64encode(raw).decode()
        return self.call("import", name=name, data=data, stage=True)["events"][-1]["file"]

    def test_mixed_files_preserve_bytes_and_links(self):
        samples = {"data": b"\x00sample", "a.exe": b"\0test", "sample.pdf": b"%PDF-1.4",
                   "notes.custom": b"https://example.test/?token=private"}
        files = [self.add(k,v) for k,v in samples.items()]
        folder = Path(self.call("input_directory")["path"])
        for meta in files:
            self.assertEqual((folder / meta["local_name"]).read_bytes(), samples[meta["name"]])
        self.assertFalse((folder / "a.exe").exists())
        with patch("contest.model_reply") as ask, patch("question_source.read_public") as read:
            q = self.call("analyze", text="环境链接：https://example.test/abc", files=[f["id"] for f in files])
            self.assertEqual(q["analysis"]["status"], "saved")
            self.assertEqual(len(q["analysis"]["environment_links"]), 2)
            self.assertNotIn("answer", q["analysis"])
            ask.assert_not_called()
            read.assert_not_called()

    def test_link_only_does_not_call_model(self):
        with patch("contest.model_reply") as ask:
            q = self.call("analyze", text="环境地址：\nwss://example.test/private\nexample.test:8888")
            self.assertEqual(q["analysis"]["status"], "saved")
            self.assertEqual(q["analysis"]["environment_links"], ["wss://example.test/private", "example.test:8888"])
            ask.assert_not_called()

    def test_saved_page_continue_stays_local(self):
        from question_source import redact_links
        url = "http://example.invalid:80/"
        text = f"说明 [{url}]({url})"
        self.assertEqual(redact_links(text), "说明 [链接]")
        with patch("contest.model_reply") as reply:
            q = self.call("analyze", text=text)
            self.call("draft", text="继续")
            result = self.call("chat", text="继续", with_result=True)
            self.assertIn("local_notice", result)
            self.assertEqual(result["events"], q["events"])
            self.assertEqual(self.call("read")["draft"], "")
            reply.assert_not_called()

    def test_link_filtered_from_table_preview_and_followup(self):
        meta = self.add("sample.csv", b"a,b\n1,https://example.test/?token=private")
        with patch("contest.model_reply", return_value={"role":"assistant","text":'{"unsupported":"skip"}'}) as ask:
            q=self.call("analyze", text="列出行数 https://example.test/private", files=[meta["id"]])
            self.call("chat",text="再看 https://example.test/private", with_result=True)
            self.assertNotIn("private", str(ask.call_args_list))
            self.assertIn("private", q["analysis"]["statement"])
            self.assertNotIn("private", str(self.call("report_read")["sections"]))

    @unittest.skipUnless(os.name=="nt","Windows local path")
    def test_local_picker(self):
        from input_sources import local_input
        with TemporaryDirectory() as t:
            p=Path(t)/"文件 1"
            p.write_bytes(b"demo")
            self.assertEqual(local_input(t)["entries"][0]["name"],p.name)
            self.assertEqual(base64.b64decode(local_input(str(p),True)["data"]),b"demo")
            for value in (r"\\host\share",r"C:\file:stream",r"..\relative","C:\\"):
                with self.assertRaises(ValueError):
                    local_input(value)

    def test_manual_browser_links(self):
        from input_sources import web_url
        from question_source import redact_links
        for value in ("file:///x","javascript:void(0)","http://u:p@demo.invalid","https://bad\nhost",
                      "http://example.invalid:abc/", "http://[::1/"):
            with self.assertRaises(ValueError):
                web_url(value)
        url="http://example.invalid:80/"
        self.assertEqual(web_url(url).port,80)
        self.assertNotIn("secret",redact_links("E:\\private\\secret"))
        with patch("contest.model_reply") as ask:
            q=self.call("analyze",text="说明\n["+url+"]("+url+")")
            self.assertEqual(q["analysis"]["environment_links"],[url])
            self.assertEqual(q["analysis"]["status"],"saved")
            ask.assert_not_called()
