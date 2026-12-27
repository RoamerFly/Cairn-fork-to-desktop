"""Offline puzzle plan regressions with synthetic data, no model or platform access."""
import base64
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from contest import ContestNotebook
from puzzle_agent import program, object_reply


def reply(obj):
    return {"role":"assistant","text":json.dumps(obj),"finish_reason":"stop"}


class PuzzleTests(unittest.TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        env=patch.dict(os.environ,{"CAIRN_DESKTOP_STORAGE_ROOT":root.name})
        env.start()
        self.addCleanup(env.stop)
        self.book=ContestNotebook()
        self.ident=None
        self.ident=self.call("create",title="文本")["id"]

    def call(self, action, **kw):
        return self.book.handle(dict(action=action,id=self.ident,session="legacy",**kw),"test","deepseek-flash")

    def test_follow_up_uses_result_and_drops_private_url(self):
        self.call('draft',text='待发送')
        with patch('question_source.read_public',return_value="Base64 "+base64.b64encode(b"Sample{test}").decode()), \
             patch("contest.model_reply",side_effect=[reply({"steps":["text","base64"]}),reply({"index":1}),reply({})]) as ask:
            q=self.call("analyze",text="https://ctflearn.com/challenge/42\nhttps://example.test/?token=private")
            self.assertEqual(q["analysis"]["status"],"done",q["analysis"])
            self.assertFalse(q["draft"])
            self.call('chat',text="解释结果",with_result=True)
            messages=ask.call_args.args[2]
            self.assertIn('Sample{test}',messages[0]['content'])
            self.assertEqual(messages[-1]['content'],"解释结果")
            self.assertNotIn('private',str(ask.call_args_list))
            with ZipFile(self.call('agent_all',zip=True,originals=True)['path']) as z:
                self.assertTrue(z.read('Q001/公开任务描述.txt').startswith(b'Base64'))

    def test_allowed_tools_only(self):
        for steps in (None,[],["other"],["eval('1')"],[["text"]],["qr"]*5):
            with self.assertRaises(ValueError):
                program(steps)
        with self.assertRaises(ValueError):
            object_reply("not a plan")

    def test_retry_replay_and_export(self):
        flag="Test{a_blue_boat}"
        content=flag.encode().hex(" ")
        with patch("contest.model_reply",side_effect=[
            reply({"steps":["text"]}),reply({"steps":["text","hex"]}),
            reply({"index":1,"explanation":"十六进制转文本"})]) as ask:
            q=self.call("analyze",text="十六进制文本\n"+content)
        self.assertEqual(q["analysis"]["status"],"done",q["analysis"])
        self.assertEqual(q["analysis"]["answer"],flag)
        self.assertEqual(q["analysis"]["attempts"],2)
        self.assertIn("未提取",ask.call_args_list[1].args[2][1]["content"])
        self.assertTrue(all(e["fields"]["status"]=="exit 0" for e in q["events"] if e.get("tools")))
        with ZipFile(self.call("agent_all",zip=True,originals=True)["path"]) as z:
            self.assertEqual(z.read("Q001/runs/V002.stdin.txt").decode(),q["analysis"]["statement"])
            self.assertIn(flag,z.read("Q001/复现记录.md").decode())
            self.assertEqual(json.loads(z.read("manifest.json"))["runs"][1]["tools"],["text","hex"])

    def test_attachment_link_and_candidates(self):
        raw=b"Example{first}\n"+base64.b64encode(b"Example{second}")
        fid=self.call("import",name="example.txt",data=base64.b64encode(raw).decode())["events"][-1]["file"]["id"]
        with patch("contest.model_reply",side_effect=[reply({"steps":["text","base64"]}),
                    reply({"index":2,"explanation":"解码后得到第二个候选"})]):
            q=self.call("analyze",files=[fid],text="Base64 练习")
        self.assertEqual(q["analysis"]["answer"],"Example{second}")
        self.assertEqual(q["analysis"]["candidates"],["Example{first}","Example{second}"])
        with ZipFile(self.call("agent_all",zip=True,originals=True)["path"]) as z:
            m=json.loads(z.read("manifest.json"))
            self.assertEqual(m["runs"][0]["file_ids"],[fid])
            self.assertEqual(z.read(m["files"][0]["path"]),raw)
            self.assertNotIn("stdin",m["runs"][0])

    def test_keep_evidence_after_unusable_followup(self):
        with patch("contest.model_reply",side_effect=[reply({"steps":["text","grid"]}),
                    reply({"index":1,"explanation":"读取成功"})]):
            q=self.call("analyze",text="CTFlearn Plain{evidence}")
        self.assertEqual(q["analysis"]["answer"],"Plain{evidence}")
        step=next(e for e in q["events"] if e.get("tools"))
        self.assertEqual(step["tools"],["text","grid"])
        self.assertIn("grid", step["fields"]["stdout"])

    def test_guest_retry_and_export(self):
        import pydantic_monty
        raw=b"abcSample{bytes_ok}"
        fid=self.call("import",name="broken.gif",data=base64.b64encode(raw).decode())["events"][0]["file"]["id"]
        code="print(latin(data[3:]))"
        with patch("contest.model_reply",side_effect=[reply({"code":"print(1/0)"}),reply({"code":code}),
                reply({"index":1,"explanation":"读取文本"})]) as ask:
            q=self.call("analyze",files=[fid],text="CTFlearn sample")
        self.assertEqual(q["analysis"].get("answer"),"Sample{bytes_ok}",q["analysis"])
        self.assertIn("ZeroDivisionError",ask.call_args_list[1].args[2][1]["content"])
        with ZipFile(self.call("agent_all",zip=True,originals=True)["path"]) as z:
            self.assertEqual(z.read("Q001/runs/V002.monty.txt").decode(),code)
            self.assertIn("pydantic-monty",z.read("Q001/runs/V002-environment.txt").decode().lower())

    def test_guest_files_are_inaccessible(self):
        import pydantic_monty
        with patch("contest.model_reply",side_effect=[reply({"code":"print(open('main.py').read())"}),reply({"unsupported":"stop"})]):
            q=self.call("analyze",text="CTFlearn text")
        run=next(e for e in q["events"] if e.get("guest_source"))
        self.assertIn("PermissionError",run["fields"]["stderr"])
        self.assertFalse(run["fields"]["stdout"])

    def test_json_prose_and_bytes(self):
        from sandbox_task import portable_source
        import pydantic_monty
        self.assertEqual(object_reply('{"code":"print(1)"}\nNote')["code"],"print(1)")
        self.assertRaises(ValueError,object_reply,'{"code":"x"} {"code":"y"}')
        code="b=bytearray([254,255]);n=int.from_bytes(bytes(b),'little',signed=True);print(n)"
        with pydantic_monty.Monty() as pool, pool.checkout() as vm:
            self.assertEqual(vm.feed_run(portable_source(code)+"\nn"), -2)

    def test_no_fabricated_answer(self):
        with patch("contest.model_reply",return_value=reply({"steps":["text"],"answer":"Fake{bogus}"})):
            q=self.call("analyze",text="CTFlearn plain text")
        self.assertEqual(q["analysis"]["status"],"failed")
        self.assertNotIn("answer",q["analysis"])
        self.assertEqual(q["analysis"]["attempts"],4)

    def test_unconfirmed_local_output_is_not_a_result(self):
        fid=self.call("import",name="scan.txt",data=base64.b64encode(b"Token{local}").decode())["events"][0]["file"]["id"]
        with patch("contest.model_reply",side_effect=[
                reply({"code":"print(latin(data))"}),reply({"index":0})]*4):
            q=self.call("analyze",files=[fid],text="CTFlearn sample")
        self.assertEqual(q["analysis"]["status"],"failed")
        self.assertIn("未通过核对",q["analysis"]["phase"])
        self.assertNotIn("answer",q["analysis"])
        draft=self.call("report_read")
        self.assertIn("1 条候选未通过核对",draft["sections"][2])
        self.assertNotIn("Token{local}","".join(draft["sections"]))

    def test_review_can_reject_and_replan(self):
        data=b"Token{first}\nToken{second}"
        fid=self.call("import",name="scan.txt",data=base64.b64encode(data).decode())["events"][0]["file"]["id"]
        with patch("contest.model_reply",side_effect=[
            reply({"code":"print(latin(data[:12]))"}),
            reply({"index":0,"next":"inspect remaining bytes"}),
            reply({"code":"print(data[13:].decode('latin-1'))"}),
            reply({"index":1})]) as ask:
            q=self.call("analyze",files=[fid],text="CTFlearn sample")
        self.assertIn("inspect remaining bytes",ask.call_args_list[2].args[2][1]["content"])
        self.assertEqual(q['analysis'].get('answer'),'Token{second}')
        self.assertEqual(q['analysis']['attempts'],2)

    def test_no_cross_boundary_candidates(self):
        from puzzle_agent import observations
        out="""['Aa{blah', 'xyz}']\nZZ{!}\nANSWER: ok{?}\nflag{example}\nANSWER: valid{123}\n"""
        self.assertEqual(observations(out,"print('flag{example}')","")["candidates"],["valid{123}"])

    def test_format_hints_respect_boundaries(self):
        from puzzle_agent import structure
        def chunk(t,raw):
            return len(raw).to_bytes(4,'big')+t+raw+b'\0'*4
        image=b'\x89PNG\r\n\x1a\n'+chunk(b'IDAT',b'IEND')+chunk(b'IEND',b'')
        hint=structure(image+b'GIF89a')
        self.assertEqual(hint['offsets']['GIF'],len(image))
        self.assertEqual(hint['trailing_offset'],len(image))
        self.assertNotIn('trailing_offset',structure(image[:-1]))

    def test_helpers_synthetic_data(self):
        from sandbox_task import spans,archive
        import io
        buf=io.BytesIO()
        with ZipFile(buf,'w') as w:
            w.writestr("simple.txt",b'ABCDEF\x00sample')
        self.assertEqual(archive(buf.getvalue()),['simple.txt'])
        self.assertEqual(spans(archive(buf.getvalue(),0)),[(0,6,"ABCDEF"),(7,13,"sample")])
        self.assertRaises(ValueError,spans,b'abc',2)

    def test_context_is_bounded(self):
        from puzzle_agent import remember
        payload=dict(attempts=[])
        for _ in range(5):
            remember(payload, code="print(1)", observations=dict(excerpts=["A"*6000+"END"]))
        self.assertNotIn('code',payload['attempts'][0])
        self.assertIn('code',payload['attempts'][-2])
        self.assertTrue(payload['attempts'][0]['observations']['excerpts'][0].endswith('END'))

    def test_byte_list_and_strict_charset(self):
        from sandbox_task import binary,recode
        self.assertEqual(binary([0,255]),b'\x00\xff')
        for value in ([True],[-1],[256],['1']):
            with self.assertRaises(ValueError):
                binary(value)
        self.assertEqual(recode('é'.encode(),'utf8','latin1'),b'\xe9')
        self.assertRaises(ValueError,recode,b'abc','utf8','unicode_escape')

    def test_synthetic_picture_headers_and_counts(self):
        from sandbox_task import picture, survey, histogram
        try:
            import PIL, numpy
        except ImportError:
            self.skipTest("portable image packages required")
        png=picture(4,2,list(b'GIF89a00'))
        self.assertEqual(survey(png)['pixel_headers'],{'L':'GIF'})
        self.assertEqual(histogram([4,4,4,1])[4],3)
        self.assertNotIn('pixel_headers',survey(picture(4,2,b'ABCDEFGH')))
