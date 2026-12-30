"""Local contest files, user-entered steps and DeepSeek usage estimates."""

import base64
import hashlib
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from core import data_root

FILE_LIMIT = 12 * 1024 * 1024
CNY_PER_MILLION = {
    "deepseek-flash": ("0.02", "1", "4"),
    "deepseek-v4-flash": ("0.02", "1", "4"),
    "deepseek-v4-pro": ("0.15", "4.5", "13.5"),
}
PRICE_SOURCE = "https://api-docs.deepseek.com/zh-cn/quick_start/pricing/"
STEP_FIELDS = {"operation": "操作说明", "input": "输入数据", "code": "代码或命令",
               "stdin": "标准输入", "args": "命令参数", "elapsed": "耗时",
               "command": "运行命令", "executed": "执行时间", "status": "执行状态",
               "dependencies": "Python 依赖版本", "stdout": "标准输出", "stderr": "错误输出", "result": "结果与核验"}


def step_fields(body):
    fields = {k: body.get(k, "") for k in STEP_FIELDS}
    if any(not isinstance(v, str) or len(v) > 100000 for v in fields.values()):
        raise ValueError("每个操作字段最多 100000 字符")
    return {k: v for k, v in fields.items() if v.strip()}


def step_text(fields):
    return "\n\n".join(f"【{STEP_FIELDS[k]}】\n{v}" for k, v in fields.items())


def estimate(event):
    usage = event.get("usage")
    if not isinstance(usage, dict):
        return None
    inp, out = usage.get("prompt_tokens"), usage.get("completion_tokens")
    rates = CNY_PER_MILLION.get(event.get("model"))
    if not rates or not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in (inp, out)):
        return None
    hit = usage.get("prompt_cache_hit_tokens")
    if hit is None and isinstance(usage.get("prompt_tokens_details"), dict):
        hit = usage["prompt_tokens_details"].get("cached_tokens")
    if hit is None and isinstance(usage.get("prompt_cache_miss_tokens"), int):
        hit = inp - usage["prompt_cache_miss_tokens"]
    unknown = hit is None
    hit = hit or 0
    if not isinstance(hit, int) or isinstance(hit, bool) or not 0 <= hit <= inp:
        return None
    try:
        dt = datetime.fromisoformat(event["time"]).astimezone(timezone(timedelta(hours=8)))
    except (KeyError, TypeError, ValueError):
        return None
    peak = dt.weekday() < 5 and (9 <= dt.hour < 12 or 14 <= dt.hour < 18)
    unit = [Decimal(rate) * (2 if peak else 1) for rate in rates]
    cost = sum(n * p for n, p in zip((hit, inp - hit, out), unit)) / 1000000
    return {"cny": str(cost), "peak": peak, "cached": hit, "uncached": inp - hit, "output": out,
            "cache_unknown": unknown, "rates_per_million": [str(p) for p in unit]}


def summarize(questions):
    total = dict(tokens=0, cached=0, uncached=0, output=0, unpriced=0, calls=0, unknown_cache=0)
    cost = Decimal(0)
    for q in questions:
        for e in q["events"]:
            if e.get("role") not in ("assistant", "error"):
                continue
            total["calls"] += 1
            usage = e.get("usage")
            tokens = usage.get("total_tokens") if isinstance(usage, dict) else 0
            if isinstance(tokens, int) and not isinstance(tokens, bool) and tokens > 0:
                total["tokens"] += tokens
            billing = e.get("estimate")
            if not isinstance(billing, dict):
                billing = estimate(e)
            if not billing:
                total["unpriced"] += 1
                continue
            values = [billing.get(k) for k in ("cached", "uncached", "output")]
            try:
                cny = Decimal(str(billing.get("cny")))
            except (InvalidOperation, ValueError):
                cny = None
            if any(type(v) is not int or v < 0 for v in values) or cny is None or not cny.is_finite():
                total["unpriced"] += 1
                continue
            for k, v in zip(("cached", "uncached", "output"), values):
                total[k] += v
            total["unknown_cache"] += int(bool(billing.get("cache_unknown")))
            cost += cny
    return {**total, "cny": str(cost), "source": PRICE_SOURCE}


def file_path(qid, fid):
    if not all(isinstance(x, str) and re.fullmatch("[a-f0-9]{32}", x) for x in (qid, fid)):
        raise ValueError("无效附件编号")
    return data_root() / "contest" / "files" / qid / fid


def input_directory(q):
    # Only derive paths from the notebook id. A browser never supplies a local path.
    root = file_path(q["id"], "0"*32).parent
    folder = root / "inputs"
    if folder.resolve() != (data_root().resolve() / "contest" / "files" / q["id"] / "inputs"):
        raise ValueError("任务目录不能指向其他位置")
    return folder


def stage_input(q, meta):
    """Provide a human-readable copy. Keep the verified archive immutable and separate."""
    name = meta["name"]
    folder = input_directory(q)
    folder.mkdir(parents=True,exist_ok=True)
    _, raw = read_verified(q,meta)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name)
    name=name.rstrip(' .')
    stem,dot,ext=name.rpartition('.')
    if not dot or not stem or len(ext)>20:
        stem,ext=name,''
    # Preserve the original in the archive. Give potentially active copies an inert suffix.
    if ext.lower() not in {'png','jpg','jpeg','gif','bmp','webp','wav','csv','tsv','txt','json',
                           'md','log','zip','rar','7z','gz','tar','pdf','docx','xlsx','pptx','bin','dat',''}:
        stem,ext=name,'bin'
    stem=stem.strip(' .')[:90] or "input"
    if re.fullmatch(r'(?:CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³]|CONIN\$|CONOUT\$)',stem.split('.')[0].rstrip(),re.I):
        stem='_'+stem
    for i in range(1,1001):
        leaf=stem+('' if i==1 else f' ({i})')+('.'+ext if ext else '')
        try:
            with (folder / leaf).open("xb") as out:
                out.write(raw)
        except FileExistsError:
            continue
        meta["local_name"]=leaf
        return
    raise ValueError("任务目录中存在过多重名文件")


def file_info(q, fid):
    for e in q["events"]:
        meta = e.get("file")
        if e.get("role") == "file" and isinstance(meta, dict) and meta.get("id") == fid:
            return meta
    raise ValueError("当前主题没有这个附件")


def read_file(q, fid):
    meta = file_info(q, fid)
    return read_verified(q, meta)


def read_verified(q, meta):
    try:
        raw = file_path(q["id"], meta["id"]).read_bytes()
    except OSError as exc:
        raise ValueError(f'附件缺失，请核对 {meta["name"]}') from exc
    if hashlib.sha256(raw).hexdigest() != meta["sha256"]:
        raise ValueError("附件校验失败，请核对本地文件")
    return meta, raw


def detect(raw):
    for prefix, fmt in ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpeg"),
                        (b"GIF87a", "gif"), (b"GIF89a", "gif")):
        if raw.startswith(prefix):
            return "image/" + fmt
    if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        return "image/webp"
    for codec in ("utf-8-sig", "utf-16", "gb18030"):
        if codec == "utf-16" and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            continue
        try:
            text = raw.decode(codec)
            if not re.search(r"[\x00-\x08\x0b\x0e-\x1f]", text):
                return codec
        except UnicodeError:
            continue
    return "binary"


def import_file(q, body, *, screenshot=False):
    name = body.get("name")
    if not isinstance(name, str) or not name or len(name) > 255 or re.search(r'[/\\:\x00-\x1f]', name):
        raise ValueError("无效文件名")
    data = body.get("data")
    if not isinstance(data, str) or len(data) > FILE_LIMIT * 4 // 3:
        raise ValueError("每个附件最多 12 MiB")
    try:
        raw = base64.b64decode(data, validate=True)
    except ValueError as exc:
        raise ValueError("附件内容编码无效，请重新选择文件") from exc
    if not raw:
        raise ValueError("文件为空")
    kind = detect(raw)
    if screenshot and not kind.startswith("image/"):
        raise ValueError("核验截图须为 PNG、JPEG、GIF 或 WebP 图片")
    digest = hashlib.sha256(raw).hexdigest()
    for e in q["events"]:
        meta = e.get("file")
        if not screenshot and isinstance(meta, dict) and meta.get("sha256") == digest:
            raise ValueError("当前主题已导入相同内容，请从附件列表选择")
    fid = uuid4().hex
    path = file_path(q["id"], fid)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return {"name": name, "id": fid, "size": len(raw), "sha256": digest, "kind": kind}


def data_url(meta, raw):
    if meta["kind"] not in ("image/jpeg", "image/png", "image/gif", "image/webp"):
        raise ValueError("请选择 JPG、PNG、GIF 或 WebP 图片")
    return "data:" + meta["kind"] + ";base64," + base64.b64encode(raw).decode("ascii")


def preview(q, fid):
    meta, raw = read_file(q, fid)
    result = {"file": meta, "hex": raw[:256].hex(" ")}
    kind = meta["kind"]
    if kind.startswith("image/"):
        result["image"] = data_url(meta, raw)
    elif kind != "binary":
        try:
            text = raw.decode(kind)
        except (UnicodeError, LookupError) as exc:
            raise ValueError("文本预览失败，请导出原文件后查看。") from exc
        result.update(text=text[:300000], length=len(text))
    return result


def message(q, event, model):
    from question_source import redact_links
    text = redact_links(event.get("text") or "")
    if isinstance(event.get("image_id"), str) and event["image_id"]:
        if model not in ("deepseek-flash", "deepseek-v4-flash"):
            raise ValueError("本轮或历史包含图片，请切换至 deepseek-flash 或新建纯文本主题。")
        url = data_url(*read_file(q, event["image_id"]))
        text = [{"type": "text", "text": text}, {"type": "image_url", "image_url": {"url": url}}]
    return {"role": event["role"], "content": text}
