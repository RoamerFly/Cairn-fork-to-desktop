"""Local report templates and user-authored reports with selected evidence."""

import io
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from core import output_root
from question_source import redact_links


SECTIONS = (
    ("任务目标", "用自己的话说明任务要求、已知条件和需要得到的结果。"),
    ("分析思路", "写下关键线索、判断依据，以及选择这一方法的原因。"),
    ("操作步骤与证据", "按实际顺序写明工具、输入和输出。在对应步骤插入截图或本人编写的代码。"),
    ("结果与验证", "填写最终结果，并记录验证方式及平台反馈。"),
)


def clean(value):
    return " ".join(re.sub(r"[\x00-\x1f\ud800-\udfff\ufffe\uffff]", " ", value).split())


def paragraphs(profile, topics):
    yield "Title", "分析报告 WP"
    yield "Project", clean(profile["name"])
    team, author, number = (clean(profile.get(k, "")) or "________" for k in ("team", "player", "student_id"))
    yield "Normal", f"团队　{team}　　 姓名　{author}　　 编号　{number}"
    for index, topic in enumerate(topics or [{}], 1):
        title = clean(topic.get("title", "")) or "〔填写任务名称〕"
        yield "Heading1", f"{index:02d}　{title}"
        files = [clean(e["file"]["name"]) for e in topic.get("events", [])
                 if e.get("role") == "file" and isinstance(e.get("file"), dict)
                 and isinstance(e["file"].get("name"), str)]
        yield "Normal", "任务类别　________　　 附件　" + ("、".join(files) or "________")
        for head, prompt in SECTIONS:
            yield "Heading2", head
            yield "Hint", f"〔{prompt}〕"


def markdown(rows):
    markers = {"Title": "# ", "Heading1": "## ", "Heading2": "### "}
    return "\n\n".join(markers.get(style, "") + re.sub(r"([\\\x60*_[\]<>#!|~&])", r"\\\1", value)
                       for style, value in rows) + "\n"


# A minimal OOXML package keeps the desktop executable independent of Word and Office automation.
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
STYLES = {
    # Word name, half-points, color, space before in twips, bold
    "Normal": ("Normal", 22, "243348", 40, False),
    "Title": ("Title", 42, "000000", 0, True),
    "Project": ("Project", 25, "234663", 40, True),
    "Heading1": ("heading 1", 32, "194D65", 320, True),
    "Heading2": ("heading 2", 25, "1F3349", 260, True),
    "Caption": ("Caption", 19, "475D73", 20, False),
    "Hint": ("Prompt", 22, "506378", 0, False),
}


def word_style(key):
    name, size, color, before, bold = STYLES[key]
    level = {"Heading1": 0, "Heading2": 1}.get(key)
    outline = f'<w:outlineLvl w:val="{level}"/>' if level is not None else ""
    default = ' w:default="1"' if key == "Normal" else ""
    return (f'<w:style w:type="paragraph" w:styleId="{key}"{default}><w:name w:val="{name}"/>'
            '<w:next w:val="Normal"/><w:qFormat/><w:pPr>'
            + ('<w:keepNext/>' if bold else '') +
            f'<w:spacing w:before="{before}" w:after="90" w:line="350" w:lineRule="auto"/>{outline}'
            '</w:pPr><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="微软雅黑"/>'
            + ('<w:b/>' if bold else '') +
            f'<w:color w:val="{color}"/><w:sz w:val="{size}"/></w:rPr></w:style>')


def drawing(index, size, detail=False):
    w, h = size
    scale = min(5550000 / w, 7800000 / h, 28575 if detail else 9525)
    extent = f'cx="{int(w * scale)}" cy="{int(h * scale)}"'
    return (f'<w:p><w:pPr><w:keepNext/></w:pPr><w:r><w:drawing><wp:inline><wp:extent {extent}/>'
            f'<wp:docPr id="{index}" name="截图 {index}"/><a:graphic>'
            '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{index}" name="截图 {index}"/>'
            '<pic:cNvPicPr/></pic:nvPicPr><pic:blipFill>'
            f'<a:blip r:embed="img{index}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
            f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext {extent}/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
            '</a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>')


def word(path, rows, images=()):
    def relationship(kind, target):
        return (XML + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                f'<Relationship Id="rId1" Type="{REL}/{kind}" Target="{target}"/></Relationships>')

    content = []
    first = True
    for style, text in rows:
        if style == "Image":
            content.append(drawing(text, images[text-1][1], images[text-1][0].name.startswith("detail-")))
            continue
        if style == "Body":
            style = "Normal"
        page = ""
        if style == "Heading1":
            if not first:
                page = "<w:pageBreakBefore/>"
            first = False
        content.append(f'<w:p><w:pPr><w:pStyle w:val="{style}"/>{page}</w:pPr>'
                       f'<w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>')
    with ZipFile(path, "w", ZIP_DEFLATED) as doc:
        doc.writestr("[Content_Types].xml", XML +
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="png" ContentType="image/png"/>'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                     '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>')
        doc.writestr("_rels/.rels", relationship("officeDocument", "word/document.xml"))
        links = []
        for i, (photo, _) in enumerate(images, 1):
            doc.write(photo, "word/media/" + photo.name)
            links.append(f'<Relationship Id="img{i}" Type="{REL}/image" Target="media/{photo.name}"/>')
        doc.writestr("word/_rels/document.xml.rels", relationship("styles", "styles.xml").replace(
            "</Relationships>", "".join(links) + "</Relationships>"))
        doc.writestr("word/styles.xml", XML + f'<w:styles xmlns:w="{W}">' +
                     "".join(map(word_style, STYLES)) + '</w:styles>')
        doc.writestr("word/document.xml", XML + f'<w:document xmlns:w="{W}" xmlns:r="{REL}" '
                     'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
                     'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                     'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><w:body>'  +
                     "".join(content) + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
                     '<w:pgMar w:top="1220" w:right="1400" w:bottom="1220" w:left="1400" '
                     'w:header="600" w:footer="600" w:gutter="0"/></w:sectPr></w:body></w:document>')


def process_sections(topic, analysis):
    events = topic["events"]
    runs = [e for e in events if e.get("role") == "step" and e.get("automatic")]
    goal = redact_links(analysis.get("public_statement") or analysis.get("statement") or topic["title"])
    attachments = [e["file"] for e in events if isinstance(e.get("file"), dict)
                   and e["file"].get("id") in (analysis.get("files") or [])
                   and isinstance(e["file"].get("name"), str) and type(e["file"].get("size")) is int
                   and isinstance(e["file"].get("kind"), str)]
    lines = []
    for file in attachments:
        lines.append(f'输入文件　{clean(file["name"])}（{file["size"]} 字节，{file["kind"]}）')
    offsets = analysis.get("offsets") or {}
    if offsets:
        lines.append("文件特征所在字节位置（从 0 开始）　" + "，".join(
            f"{name} {pos}" for name, pos in sorted(offsets.items(), key=lambda item: item[1])))
    ok = sum(e["fields"].get("status") == "exit 0" for e in runs)
    summary = f'自动分析共 {analysis.get("attempts", 0)} 轮，实际运行 {len(runs)} 次，其中 {ok} 次正常退出。'
    if not runs:
        summary = "尚无可复核的自动运行记录。"
    for e in runs:
        f = e["fields"]
        result = "正常退出" if f.get("status") == "exit 0" else clean(f.get("status") or "状态未知")
        count = len(f.get("stdout", "").splitlines())
        lines.append(f'V{e["revision"]:03}　{result}，标准输出 {count} 行。')
        if e.get("unverified_count"):
            lines.append(f'本次有 {e["unverified_count"]} 条候选未通过核对。')
    state = "已停止" if analysis["status"] == "stopped" else "未确认结果"
    return [clean(goal)[:20000], summary, "\n".join(lines[:40]), state + "。需进一步核对原始输入与运行输出。"]


def initial_report(topic):
    """Build an editable preview without changing the stored report."""
    screens = [e["proof"]["id"] for e in topic["events"] if e.get("wp_screen") and e.get("proof")]
    empty = {"sections": [""] * len(SECTIONS), "proofs": screens[:12], "revision": 0}
    analysis = topic.get("analysis") or {}
    if analysis.get("status") in ("failed", "stopped") and (analysis.get("statement") or analysis.get("attempts")):
        return {**empty, "sections": process_sections(topic, analysis)}
    answer = analysis.get("answer")
    if analysis.get("status") != "done" or not (answer or analysis.get("report")):
        return empty
    goal = redact_links(analysis.get("public_statement") or analysis.get("statement") or topic["title"])
    if goal.startswith(topic["title"] + "\n") and goal[len(topic["title"]):].strip():
        goal = goal[len(topic["title"]):].strip()
    report = (analysis.get("report") or "").replace("\r\n", "\n")
    explanation, _, steps = report.partition("\n复现步骤\n")
    first, _, rest = explanation.partition("\n")
    if answer and first.strip() in (answer, "首选候选  " + answer):
        explanation = rest
    steps = steps.partition("\n\n运行路径")[0]
    verdict = next((e.get("state") for e in reversed(topic["events"])
                    if e.get("role") == "verdict" and e.get("answer") == answer), None)
    status = "待核验"
    if verdict in ("通过", "未通过", "等待核验", "仅本地核验", "未提交"):
        status = "手动记录 · " + verdict
    if answer:
        sections = [goal, explanation, steps, answer + "\n核验状态　" + status]
    else:
        step = next((e for e in reversed(topic["events"]) if e.get("role") == "step"
                     and e.get("revision") == analysis.get("revision")), {})
        summary, _, output = explanation.partition("\n\n实际输出\n")
        method = step.get("fields", {}).get("operation", "").removeprefix("自动分析 · ")
        steps = steps.partition("\n\n执行记录")[0].strip()
        if step.get("query"):
            steps += "\n\n实际查询\n" + step["query"]
        sections = [goal, method, steps, summary + ("\n\n实际输出\n" + output.strip() if output.strip() else "")]
    # Keep long inputs editable and make any shortening visible.
    def fit(value):
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "", value.strip())
        return text if len(text.encode("utf-16-le")) <= 100000 else text[:24980] + "\n〔内容过长，请核对原文〕"
    return {**empty, "sections": [fit(value) for value in sections]}


def validate_report(topic, data):
    if not isinstance(data, dict):
        raise ValueError("报告格式无效")
    sections = data.get("sections")
    if not isinstance(sections, list) or len(sections) != len(SECTIONS):
        raise ValueError("请检查报告分段")
    for text in sections:
        if not isinstance(text, str) or len(text) > 50000 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", text):
            raise ValueError("请检查正文中的特殊字符，每段最多 5 万字")
    ids = data.get("proofs", [])
    allowed = {e["proof"]["id"] for e in topic["events"] if e.get("proof")}
    if (not isinstance(ids, list) or len(ids) > 12 or
            any(not isinstance(i, str) or i not in allowed for i in ids) or len(set(ids)) != len(ids)):
        raise ValueError("只能选择本对话内的截图，最多 12 张")
    crops = data.get("crops", {})
    if not isinstance(crops, dict):
        raise ValueError("请重新框选放大区域")
    for key, rect in crops.items():
        if (key not in ids or not isinstance(rect, list) or len(rect) != 4
                or any(type(n) is not int or not 0 <= n <= 10000 for n in rect)
                or rect[2] - rect[0] < 100 or rect[3] - rect[1] < 100):
            raise ValueError("请重新框选放大区域")
    return {"sections": sections, "proofs": ids, "crops": crops}


def report_info(profile, topic):
    fields = (("team", "团队"), ("player", "姓名"), ("student_id", "编号"))
    author = "　　".join(label + "　" + value for key, label in fields
                       if (value := clean(profile.get(key, ""))))
    files = [clean(e["file"]["name"]) for e in topic["events"]
             if e.get("role") == "file" and isinstance(e.get("file"), dict)
             and isinstance(e["file"].get("name"), str)]
    return ([author] if author else []) + (["附件　" + "、".join(files)] if files else [])


def photo_layout(topic):
    stages = {"开始分析": (0, "输入内容与分析目标"), "运行输出": (2, "本地运行记录与实际输出"),
              "分析结果": (3, "本次分析结果"), "处理状态": (3, "本次处理状态")}
    return {e["proof"]["id"]: stages.get(e.get("wp_screen"), (2, "核验记录" if e["role"] == "verdict" else "操作记录"))
            for e in topic["events"] if e.get("proof")}


def open_proof(raw):
    """Decode a stored screenshot, turning Pillow errors into user-facing text."""
    from PIL import Image
    try:
        return Image.open(io.BytesIO(raw))
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError("截图文件无法读取或尺寸异常，请重新添加截图后再导出") from exc


def report_rows(profile, topic, draft, staged):
    from PIL import Image
    from contest_tools import read_verified
    rows = [("Title", "分析报告 WP"), ("Project", clean(profile["name"])),
            ("Heading1", clean(topic["title"]))]
    rows.extend(("Normal", line) for line in report_info(profile, topic))
    images = []
    layout = photo_layout(topic)
    proofs = {e["proof"]["id"]: e["proof"] for e in topic["events"] if e.get("proof")}
    figure = 0
    for index, ((head, _), text) in enumerate(zip(SECTIONS, draft["sections"])):
        selected = [key for key in draft["proofs"] if layout[key][0] == index]
        if not text.strip() and not selected:
            continue
        rows.append(("Heading2", head))
        rows.extend(("Body", line) for line in text.splitlines())
        if selected:
            for key in selected:
                _, raw = read_verified(topic, proofs[key])
                figure += 1
                path = staged / f"proof-{figure}.png"
                try:
                    with open_proof(raw) as im:
                        if im.width * im.height > 32000000:
                            raise ValueError("截图尺寸过大，请缩小后再导出")
                        if not any(e.get("wp_screen") and isinstance(e.get("proof"), dict)
                                   and e["proof"].get("id") == key for e in topic["events"]):
                            im.thumbnail((2000, 2600))
                        im.convert("RGBA").save(path)
                        images.append((path, im.size))
                except OSError as exc:
                    raise ValueError("截图文件无法读取，请重新添加截图后再导出") from exc
                rows.append(("Image", len(images)))
                rows.append(("Caption", f"图 {figure}　{layout[key][1]}"))
                rect = draft.get("crops", {}).get(key)
                if rect:
                    try:
                        with open_proof(raw) as original:
                            coords = tuple(round(n * original.size[i % 2] / 10000) for i, n in enumerate(rect))
                            if coords[2] <= coords[0] or coords[3] <= coords[1]:
                                raise ValueError("放大区域过小，请重新选择")
                            detail = original.crop(coords).convert("RGBA")
                            detail_path = staged / f"detail-{figure}.png"
                            detail.save(detail_path)
                            images.append((detail_path, detail.size))
                    except OSError as exc:
                        raise ValueError("截图文件无法读取，请重新添加截图后再导出") from exc
                    rows.append(("Image", len(images)))
                    rows.append(("Caption", f"图 {figure} 局部放大"))
    return rows, images


def export_wp(profile, topics, whole, draft=None):
    root = output_root() / "WP"
    root.mkdir(parents=True, exist_ok=True)
    label = profile["name"] if whole else topics[0]["title"]
    safe = re.sub(r'[<>:"/\\|?*]', "_", clean(label))[:36].strip(" .")
    folder = root / f"WP-{safe}-{uuid4().hex[:10]}"
    rows = list(paragraphs(profile, topics))
    with TemporaryDirectory(dir=root) as temp:
        staged = Path(temp) / "wp"
        staged.mkdir()
        images = []
        if draft is not None:
            rows, images = report_rows(profile, topics[0], draft, staged)
        word(staged / "WP.docx", rows, images)
        parts = []
        for style, value in rows:
            if style == "Image":
                filename = images[value-1][0]
                label = "局部放大" if filename.stem.startswith("detail-") else "截图"
                parts.append(f"![{label} {filename.stem.split('-')[-1]}]({filename.name})")
            elif style == "Caption":
                parts.append("*" + value + "*\n")
            elif style == "Body":
                parts.append(markdown([("Normal", value)]).rstrip() + "  ")
            else:
                parts.append(markdown([(style, value)]).rstrip())
        md = markdown(rows) if draft is None else "\n".join(parts) + "\n"
        (staged / "WP.md").write_text(md, encoding="utf-8")
        staged.rename(folder)
    return {"path": str(folder), "count": len(topics), "folder": folder.name}
