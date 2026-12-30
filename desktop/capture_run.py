"""Save one user-invoked Python run to a Cairn JSON file. Only run trusted local scripts."""
import argparse
import importlib.metadata as metadata
import re
import base64
import hashlib
import json
from datetime import datetime
from pathlib import Path
import subprocess
import sys
from uuid import uuid4


def dependencies():
    """Interpreter environment snapshot. No local paths, repository URLs or credentials."""
    packages = set()
    skipped = 0
    try:
        for dist in metadata.distributions():
            try:
                name, version = dist.metadata["Name"], dist.version
                if not (re.fullmatch(r"[A-Za-z0-9_.-]+", name or "")
                        and re.fullmatch(r"[A-Za-z0-9_.+!-]+", version or "")):
                    skipped += 1
                    continue
                packages.add(f"{name}=={version}")
            except Exception:
                skipped += 1
    except Exception:
        skipped += 1
    lines = [f"# Python {sys.version.split()[0]} · 运行前环境快照（含未使用的已安装包）"]
    if skipped:
        lines.append(f"# 未完整采集，跳过或中断 {skipped} 项")
    for package in sorted(packages, key=str.lower):
        lines.append(package)
    text = "\n".join(lines)
    if len(text) > 100000:
        text = text[:99900].rsplit("\n",1)[0] + "\n# 超出长度，快照不完整"
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--title", required=True)
    parser.add_argument("--source", default="")
    parser.add_argument("--statement", type=Path)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--label", default="")
    parser.add_argument("script", type=Path)
    parser.add_argument("args", nargs=argparse.REMAINDER)
    a = parser.parse_args()
    doc = {"title": a.title, "source": a.source, "runs": []}
    if a.statement:
        doc["statement"] = a.statement.read_text("utf-8-sig")
    if a.input:
        raw = a.input.read_bytes()
        doc["attachment"] = dict(name=a.input.name, data=base64.b64encode(raw).decode())
    if a.out.exists():
        prior = json.loads(a.out.read_text("utf-8"))
        if (not isinstance(prior, dict) or not isinstance(prior.get("runs"), list)
                or any(prior.get(k) != doc.get(k) for k in ("title","source","statement","attachment"))):
            parser.error("任务、来源或输入有变化，请另选输出文件")
        doc = prior
    code = a.script.read_text("utf-8-sig")
    args = [str(a.script), *a.args]
    if a.input:
        args.append(str(a.input))
    if a.out.resolve() in {p.resolve() for p in (a.script, a.statement, a.input) if p}:
        parser.error("输出文件不能与输入文件重名")
    snapshot = dependencies()
    start = datetime.now().astimezone().isoformat(timespec="milliseconds")
    p = subprocess.run([sys.executable, "-X", "utf8", *args], capture_output=True,
                       encoding="utf-8", errors="replace")
    entry = dict(operation=a.label or a.script.name, executed=start, code=code, dependencies=snapshot,
                 command=subprocess.list2cmdline(["python","-X","utf8",*args]),
                 status=f"exit {p.returncode} · Python {sys.version.split()[0]}",
                 stdout=p.stdout, stderr=p.stderr)
    if a.input:
        entry["input"] = a.input.name + " · SHA-256 " + hashlib.sha256(raw).hexdigest()
    doc["runs"].append(entry)
    data = json.dumps(doc, ensure_ascii=False, indent=2).encode()
    # Preserve the complete output even when it is too large for a notebook field.
    stage = a.out.with_name(uuid4().hex + ".tmp")
    stage.write_bytes(data)
    stage.replace(a.out)
    if max(map(len,entry.values())) > 100000 or len(data) > 16000000 or len(doc["runs"]) > 100:
        print("完整记录已保存，超出桌面导入上限，请分拆后导入",file=sys.stderr)
    print(p.stdout,end="")
    print(p.stderr,end="",file=sys.stderr)
    return p.returncode


if __name__ == "__main__":
    sys.exit(main())
