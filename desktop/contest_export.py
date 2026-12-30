"""Readable and machine-readable contest archives, with per-file checksums."""

import hashlib
import json
import re
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from core import output_root
from contest_tools import read_file, summarize


LABELS = {"manual": "人工操作", "statement": "原始描述", "verdict": "核验记录（手动）", "user": "提问", "assistant": "AI 回复", "note": "操作笔记", "file": "导入附件", "step": "手动操作", "error": "请求失败"}


def encode(value):
    return json.dumps(value, ensure_ascii=False, indent=2)


def block(text):
    # Keep user and model text literal even when it contains HTML or code fences.
    return "\n".join("    " + line for line in text.split("\n"))


def describe(session):
    return [f"项目名称  {session['name']}", f"团队  {session['team'] or '未填写'}",
            f"姓名  {session['player'] or '未填写'}", f"编号  {session['student_id'] or '未填写'}",
            "时间（北京时间）  " + " / ".join(session[k].replace("T", " ") or "未设置"
                                           for k in ("start", "end", "deadline"))]


def details(e):
    role = e.get("role")
    fields = [str(e.get("time") or ""), "本地 Python" if e.get("native") else LABELS.get(role, "其他记录")]
    if isinstance(e.get("model"), str) and e["model"]:
        fields.append(e["model"])
    if "thinking" in e:
        fields.append("深度思考" + ("开" if e["thinking"] else "关"))
    if "duration_ms" in e:
        fields.append(f'{e["duration_ms"]} ms')
    if e.get("finish_reason"):
        fields.append("结束原因 " + str(e["finish_reason"]))
    usage = e.get("usage")
    if isinstance(usage, dict):
        fields.append(f'{usage.get("total_tokens", "未知")} tokens')
    estimate = e.get("estimate")
    if isinstance(estimate, dict) and estimate.get("cny") not in (None, ""):
        fields.append(f'估算 ¥{estimate["cny"]}')
    if isinstance(e.get("image_id"), str) and e["image_id"]:
        fields.append("发送原图 " + e["image_id"])
    return " · ".join(filter(None, fields))


def export_records(session, questions, all_questions, stamp):
    folder = output_root() / "工作记录"
    folder.mkdir(parents=True, exist_ok=True)
    title = session["name"] if all_questions else questions[0]["title"]
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title)[:48].strip(" .")
    scope = "项目" if all_questions else "主题"
    path = folder / f"{scope}-{safe}-{uuid4().hex[:10]}.zip"
    staged = path.with_suffix(".tmp")
    manifest = {"version": 3, "usage": summarize(questions), "scope": scope, "session": session, "exported_at": stamp,
                "questions": [], "requests": 0, "errors": 0, "total_tokens": 0, "warnings": []}
    hashes = []
    overview = ["# Cairn 工作记录", *describe(session), "导出时间  " + stamp,
                "本包仅含本机当前项目所选范围的记录。笔记为本地保存内容，未发送给模型。",
                "每轮上下文由 JSON 中 context_turns 指向的历史问答和本次提问组成。",
                "分析仅记录模型接口实际返回的内容。校验值用于核对文件完整性。"]
    summary = manifest["usage"]
    overview.extend([f'估算 ¥{summary["cny"]} · 缓存命中 {summary["cached"]} · '
                     f'输入未命中 {summary["uncached"]} · 输出 {summary["output"]} · '
                     f'未计价 {summary["unpriced"]} 次 · 缓存未知 {summary["unknown_cache"]} 次',
                     "按北京时间和公开价估算，未自动排除法定节假日，缓存未知按未命中计算。以实际账单为准。",
                     summary["source"], "附件仅收录已发送的原图。其他附件记录文件名、大小和 SHA-256。"])
    timeline = []

    def add(name, text):
        data = text if isinstance(text, bytes) else text.encode("utf-8")
        archive.writestr(name, data)
        hashes.append(hashlib.sha256(data).hexdigest() + "  " + name)

    try:
        with ZipFile(staged, "w", ZIP_DEFLATED) as archive:
            for number, q in enumerate(questions, 1):
                prefix = f"Q{number:03}/" if all_questions else ""
                manifest["questions"].append({"usage": summarize([q]), "title": q["title"], "id": q["id"],
                                              "path": prefix + "record.json", "events": len(q["events"])})
                label = f'Q{number:03}  {q["title"]}'
                overview.append(block(label))
                heading = [*describe(session), "主题  " + q["title"], "创建时间  " + q.get("created", "")]
                txt = list(heading)
                md = ["# 主题记录", block("\n".join(heading))]
                notes = ["# 本地操作笔记", block(label)]
                images = {}
                for fid in dict.fromkeys(e["image_id"] for e in q["events"]
                                         if isinstance(e.get("image_id"), str) and e.get("image_id")):
                    meta, raw = read_file(q, fid)
                    ext = meta["kind"].split("/")[-1]
                    if ext not in {"png", "jpeg", "gif", "webp"}:
                        raise ValueError("无效图片类型")
                    images[fid] = "images/" + fid + "." + ext
                    add(prefix + images[fid], raw)
                if not q["events"]:
                    manifest["warnings"].append(label + " · 无记录")
                for e in q["events"]:
                    header = details(e)
                    stamp = e.get("time", "")
                    timeline.append((stamp, f"Q{number:03}  " + header))
                    text = e.get("text", "")
                    if isinstance(e.get("system"), str) and e["system"]:
                        text = "系统指令\n" + e["system"] + "\n\n请求\n" + text
                    if isinstance(e.get("reasoning_content"), str) and e["reasoning_content"]:
                        text = ("接口返回的分析\n" + e["reasoning_content"] + "\n\n" +
                                LABELS.get(e.get("role"), "其他记录") + "\n" + text)
                    txt.append(header + "\n" + text)
                    md.extend(["## " + header, block(text)])
                    if e["role"] in ("note", "step", "manual"):
                        notes.extend(["## " + stamp, block(text)])
                    if e["role"] == "user":
                        manifest["requests"] += 1
                    if e["role"] == "error":
                        manifest["errors"] += 1
                        manifest["warnings"].append(label + " · " + stamp + " · 请求失败")
                    if e["role"] == "assistant":
                        if e.get("finish_reason") != "stop":
                            manifest["warnings"].append(label + " · 回答可能未完成")
                        if e.get("thinking") and not e.get("reasoning_content"):
                            manifest["warnings"].append(label + " · 开启思考但接口未返回分析")
                    event_usage = e.get("usage")
                    tokens = event_usage.get("total_tokens") if isinstance(event_usage, dict) else 0
                    if isinstance(tokens, int) and not isinstance(tokens, bool) and tokens > 0:
                        manifest["total_tokens"] += tokens
                add(prefix + "record.json", encode({**q, "profile": session, "images": images, "usage": summarize([q])}))
                analysis = q.get("analysis") if isinstance(q.get("analysis"), dict) else {}
                if isinstance(analysis.get("report"), str) and analysis["report"]:
                    add(prefix + "复现记录.md", block(analysis["report"]))
                add(prefix + "记录.txt", "\n\n".join(txt))
                add(prefix + "记录.md", "\n\n".join(md))
                add(prefix + "操作笔记.md", "\n\n".join(notes) if len(notes) > 2 else "# 暂无操作笔记")
            overview.append(f'{len(questions)} 个主题 · 提问 {manifest["requests"]} 次 · '
                            f'失败 {manifest["errors"]} 次 · 已报告用量 {manifest["total_tokens"]} tokens')
            if manifest["warnings"]:
                overview.extend(["## 需核对", block("\n".join(manifest["warnings"]))])
            overview.extend(["## 时间线", block("\n".join(item for _, item in sorted(timeline, key=lambda x: x[0])))])
            add("总览.md", "\n\n".join(overview))
            add("manifest.json", encode(manifest))
            archive.writestr("SHA256SUMS.txt", "\n".join(hashes) + "\n")
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)
    return {"path": str(path), "count": len(questions), "warnings": manifest["warnings"]}
