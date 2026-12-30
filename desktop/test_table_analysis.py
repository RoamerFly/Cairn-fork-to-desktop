"""Ordinary data questions, actual local script execution, deterministic provider replies."""
import base64
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from contest import ContestNotebook
from table_analysis import parse_table, parse_plan


def response(query):
    return dict(role="assistant", text=json.dumps(dict(plan="统计",query=query)),finish_reason="stop")


class TableAnalysis(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        env=patch.dict(os.environ, {"CAIRN_DESKTOP_STORAGE_ROOT":d.name})
        env.start()
        self.addCleanup(env.stop)
        self.book=ContestNotebook()
        self.ident=None
        self.ident=self.call('create',title="统计")['id']

    def call(self, action, **kw):
        return self.book.handle(dict(action=action,id=self.ident,session="legacy",**kw),"dummy","deepseek-flash")

    def attach(self, name, text):
        data=base64.b64encode(text.encode()).decode()
        return self.call("import", name=name, data=data)["events"][-1]["file"]["id"]

    def test_repair_and_export(self):
        a=self.attach("score.csv","id,score\n1,10\n2,8\n3,6\n4,4\n5,2026")
        b=self.attach("types.json",'[{"id":"1","type":"a"},{"id":"2","type":"a"}]')
        with patch("contest.model_reply",side_effect=[
            response("SELECT bad_column FROM t1"),
            response("SELECT SUM(CAST(score AS INT)) FROM t1 JOIN t2 USING(id)"),
            dict(role="assistant",text="合计 18",finish_reason="stop")]) as ask:
            q=self.call("analyze",text="合计",files=[a,b])
        self.assertEqual(q["analysis"]["status"],"done",q["analysis"])
        report = self.call("report_read")
        self.assertIn("合计 18",report["sections"][3])
        self.assertIn("SELECT SUM",report["sections"][2])
        self.assertNotIn("2026", ask.call_args_list[0].args[2][1]["content"])
        self.assertIn("no such column",ask.call_args_list[1].args[2][1]["content"])
        self.assertIn("18",ask.call_args_list[2].args[2][1]["content"])
        runs=[e for e in q["events"] if e["role"]=="step"]
        self.assertEqual([e["fields"]["status"] for e in runs],["exit 1","exit 0"])
        self.assertIn("18",runs[-1]["fields"]["stdout"])
        self.assertEqual(self.call("read")["analysis"]["attempts"],2)
        with ZipFile(self.call("agent_all",zip=True,originals=True)["path"]) as z:
            self.assertEqual(z.read("Q001/runs/V002.stdin.json").decode(),runs[-1]["fields"]["stdin"])
            self.assertIn("Q001/runs/V001.py",z.namelist())
            self.assertIn("合计 18",z.read("Q001/复现记录.md").decode())
        with ZipFile(self.call("export_all")["path"]) as z:
            self.assertEqual(json.loads(z.read("Q001/record.json"))["events"],q["events"])
        with patch("contest.model_reply",return_value=response("SELECT 1")) as chat:
            self.call("chat", text="新问题")
        self.assertEqual(len(chat.call_args.args[2]),1)

    def test_disallowed_and_bounded(self):
        with patch("contest.model_reply",side_effect=[response("SELECT * FROM sqlite_master"),
                response("SELECT randomblob(123)"),response("SELECT 1; SELECT 2")]) as ask:
            q=self.call("analyze",text="统计")
        self.assertEqual(ask.call_count,3)
        self.assertEqual(q["analysis"]["status"],"failed")
        self.assertEqual(sum(e["role"]=="step" and e["fields"]["status"]=="exit 1" for e in q["events"]),3)
        self.assertNotIn("report",q["analysis"])

    def test_only_tables(self):
        fid=self.attach("photo.png","file")
        with patch("contest.model_reply") as ask:
            q=self.call("analyze",text="读取",files=[fid])
        self.assertEqual(q["analysis"]["status"],"failed")
        ask.assert_not_called()
        self.assertEqual(parse_table("a.txt","x\ny")["rows"],[[1,"x"],[2,"y"]])
        self.assertEqual(parse_table("b.tsv","id\tscore\n2\t6")["columns"],["id","score"])
        for value in ["a,a\n1,2","id,x\n1",""]:
            with self.assertRaises(ValueError):parse_table("a.csv",value)
        for value in ('[{"n": NaN}]', '[{"n": Infinity}]', '[{"n": -Infinity}]'):
            with self.assertRaisesRegex(ValueError, "有限值"):
                parse_table("a.json", value)
        self.assertEqual(parse_table("a.json", '[{"n": 1.5}]')["rows"], [[1.5]])
        with self.assertRaises(ValueError): parse_plan('{"query":"DELETE FROM t1"}')

    def test_exact_sum_repair(self):
        fid=self.attach("values.json",json.dumps([{"n":2**62},{"n":2**62},{"n":10}]))
        with patch("contest.model_reply",side_effect=[
            response("SELECT sum(n) FROM t1"),
            response("SELECT exact_sum(n) FROM t1"),
            dict(role="assistant",text="计算完毕",finish_reason="stop")]) as ask:
            q=self.call("analyze",text="统计整数",files=[fid])
        self.assertIn("exact_sum", ask.call_args_list[1].args[2][1]["content"])
        self.assertEqual(q["analysis"]["status"],"done")
        self.assertIn(str(2**63+10),q["analysis"]["report"])

    def test_repeated_integer_overflow(self):
        fid=self.attach("values.json",json.dumps([{"n":2**62},{"n":2**62},{"n":10}]))
        with patch("contest.model_reply",side_effect=[
            response("SELECT SUM(n) FROM t1"), response("SELECT SUM(n) FROM t1"),
            dict(role="assistant",text="完成",finish_reason="stop")]):
            q=self.call("analyze",text="总计",files=[fid])
        self.assertEqual(q["analysis"]["attempts"],2)
        report = self.call("report_read")
        self.assertIn("9223372036854775818",report["sections"][3])
        self.assertIn("exact_sum",report["sections"][2])
        self.assertIn(str(2**63+10),q["analysis"]["report"])
        self.assertTrue(any("本地修正" in e["text"] for e in q["events"]))

    def test_cancellation(self):
        def stop(*args):
            self.call("python_stop")
            return response("SELECT 1")
        with patch("contest.model_reply",side_effect=stop):
            q=self.call("analyze",text="求和")
        self.assertEqual(q["analysis"]["status"],"stopped")
        self.assertFalse(self.book.busy)
        self.assertFalse(any(e["role"]=="step" for e in q["events"]))

    def test_provider_failure_and_recovery(self):
        with patch("contest.model_reply",side_effect=ValueError("不可用")):
            q=self.call("analyze",text="求和")
        self.assertEqual(q["analysis"]["status"],"failed")
        q["analysis"]["status"]="running"
        self.book.save(q)
        self.assertEqual(self.call("read")["analysis"]["status"],"stopped")
        self.assertEqual(self.call("read")["draft"],"")
