"""Standalone read-only puzzle transformations. Only selected fragments are exported."""
import base64
import io
import json
import re
import sys
from pathlib import Path

trace = []
executed = []
texts = []
pictures = []
raw = Path(sys.argv[1]).read_bytes() if len(sys.argv) > 1 else sys.stdin.buffer.read()
if len(raw) > 12 * 1024 * 1024:
    raise ValueError("附件过大")


def record(tool, message):
    trace.append(dict(tool=tool, detail=str(message)[:1300]))


def collect(value):
    value = value.strip()
    if value and value not in texts and len(texts) < 96:
        texts.append(value[:16000])


def picture(data):
    from PIL import Image
    im = Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "GIF", "BMP", "WEBP"])
    if im.width * im.height > 80000000 or max(im.size) > 50000:
        raise ValueError("图片尺寸超限")
    return im


# tool text
def text():
    if len(raw) > 500000:
        raise ValueError("文本最多 500 KB")
    value = raw.decode("utf-8-sig")
    collect(value)
    record("text", f"UTF-8 文本 · {len(value)} 字符")


# tool comments
def comments():
    im = picture(raw)
    values = [v for k, v in getattr(im, "applist", []) if k == "COM"]
    values.extend(v for v in im.info.values() if isinstance(v, str))
    if not values and im.info.get("comment"):
        values.append(im.info["comment"])
    for value in values[:24]:
        collect(value.decode("utf-8", "replace") if isinstance(value, bytes) else value)
    record("comments", f"{im.format} {im.size} · {len(values)} 条注释或文本字段 · {str(texts)[:650]}")


# tool pixels
def pixels():
    import itertools
    im = picture(raw)
    if im.width * im.height > 5000000:
        raise ValueError("逐像素分析限 500 万像素，可先检查二维码或注释")
    rgb = im.convert("RGB")
    for axis, raster in (("行", rgb), ("列", rgb.transpose(5))):
        runs = list(itertools.islice((v for v, _ in itertools.groupby(raster.get_flattened_data())), 20000))
        data = bytes(c for pixel in runs for c in pixel)
        found = list(dict.fromkeys(re.findall(rb"[ -~]{5,}", data)))[:8]
        for hit in found:
            collect(hit.decode("ascii"))
        record("pixels", f"按{axis}扫描 {im.size}，相邻同色合并，RGB 分量按 ASCII 读取。前几组 {runs[:8]}，文本 {str(found)[:300]}")


# tool tones
def tones():
    import wave
    import numpy as np
    with wave.open(io.BytesIO(raw)) as w:
        rate, channels = w.getframerate(), w.getnchannels()
        if w.getsampwidth() != 2 or channels not in (1,2) or not 8000 <= rate <= 96000:
            raise ValueError("需要单声道或双声道 16 位 PCM WAV")
        samples = np.frombuffer(w.readframes(w.getnframes()), "<i2").reshape(-1, channels).mean(axis=1)
    hop = rate // 100
    peaks = np.max(np.abs(samples[:len(samples)//hop*hop].reshape(-1,hop)),axis=1)
    active = peaks > max(8, peaks.max()*0.04)
    edges = np.flatnonzero(np.diff(np.r_[0, active, 0]))
    frequencies = [697,770,852,941,1209,1336,1477,1633]
    keys = "123A456B789C*0#D"
    tones = []
    for start, end in edges.reshape(-1,2)[:4000]:
        if end-start < 4:
            continue
        segment = samples[(start+1)*hop:min(end,start+9)*hop]
        power = np.abs(np.fft.rfft(segment*np.hanning(len(segment)), rate//5))
        scores = [power[round(f/5)] for f in frequencies]
        i, j = int(np.argmax(scores[:4])), int(np.argmax(scores[4:]))
        if min(scores[i], scores[j+4]) > 0.18*power.max():
            tones.append(keys[i*4+j])
    digits = "".join(tones)
    collect(digits)
    record("tones", f"{rate} Hz · 10 ms 窗分割按键音，对照 DTMF 行列频率 {frequencies} · {len(digits)} 个按键\n{digits}")


# tool grid
def grid():
    from PIL import Image, ImageOps
    from collections import Counter
    for value in texts[:12]:
        runs = re.findall(r"[01]{9,177}", value)
        if not runs:
            continue
        size, count = Counter(map(len, runs)).most_common(1)[0]
        if count < size - 2:
            continue
        rows = [r[-size:] for r in runs if size <= len(r) <= size+16]
        if len(rows) != size:
            continue
        bitmap = Image.frombytes("L",(size,size),bytes(255*int(c) for c in "".join(rows)))
        pictures.append(ImageOps.expand(bitmap,4,255).resize(((size+8)*8,)*2,Image.Resampling.NEAREST))
        record("grid",f"{size} × {size} 二值矩阵，0 为黑、1 为白，加 4 格白边，放大 8 倍")
        break
    if not pictures:
        raise ValueError("没有发现等宽二值方阵")


# tool qr
def qr():
    import zxingcpp
    from collections import Counter
    from PIL import Image
    fmt = zxingcpp.BarcodeFormat.QRCode
    im = pictures.pop() if pictures else picture(raw)
    if min(im.size) < 180:
        im = im.resize((im.width*6, im.height*6), Image.Resampling.NEAREST)
    gray = im.convert("L")
    codes = zxingcpp.read_barcodes(gray,formats=fmt)
    if not codes:
        raise ValueError("未识别到二维码")
    decoded = ""
    if len(codes) >= 9:
        xs = sorted(set(c.position.top_left.x for c in codes))
        ys = sorted(set(c.position.top_left.y for c in codes))
        gaps = [b-a for seq in (xs,ys) for a,b in zip(seq,seq[1:]) if b-a>=20]
        pitch = Counter(gaps).most_common(1)[0][0] if gaps else 0
        if pitch and gray.width%pitch==gray.height%pitch==0 and gray.width*gray.height//pitch**2<=1600:
            parts = []
            for y in range(0,gray.height,pitch):
                for x in range(0,gray.width,pitch):
                    tile = gray.crop((x,y,x+pitch,y+pitch))
                    lo, hi = tile.getextrema()
                    if lo == hi:
                        continue
                    hit = zxingcpp.read_barcode(tile,formats=fmt)
                    if hit:
                        parts.append(hit.text)
            if len(parts) >= len(codes):
                decoded = "".join(parts)[:16000]
                record("qr",f"定位点间距 {pitch} 像素，按行逐格读取 {len(parts)} 个二维码")
    if not decoded:
        decoded = "".join(c.text for c in sorted(codes,key=lambda c:(c.position.top_left.y,c.position.top_left.x)))[:16000]
    collect(decoded)
    record("qr",f"尺寸 {im.size} · 二维码文本 {decoded[:1000]}")


# tool base64
def decode_base64():
    count = 0
    for value in texts.copy():
        for token in re.findall(r"[A-Za-z0-9+/]{12,}={0,2}",value)[:10]:
            try:
                data = base64.b64decode(token+"="*(-len(token)%4),validate=True)
                if data.startswith((b"\x89PNG\r\n\x1a\n",b"\xff\xd8\xff",b"GIF8")) and len(pictures)<2:
                    im = picture(data)
                    if im.width*im.height>4000000:
                        continue
                    pictures.append(im)
                    record("base64",f"Base64 还原为 {im.format} 图片，尺寸 {im.size}")
                else:
                    decoded = data.decode("utf-8").strip()
                    if not decoded or not decoded.isprintable():
                        continue
                    collect(decoded)
                    record("base64","Base64 还原文本 "+decoded[:512])
                count += 1
            except (ValueError, OSError):
                continue
    if not count:
        record("base64","没有可识别的 Base64 图片或文本")


# tool hex
def decode_hex():
    for text in texts.copy():
        for match in re.findall(r"(?:[0-9a-fA-F]{2}[ \t]*){5,}",text)[:32]:
            decoded = bytes.fromhex(match).decode("utf8","replace")
            if decoded.isprintable():
                collect(decoded)
                record("hex","十六进制转文本 "+decoded[:500])


# tool result
def markers():
    markers = []
    for text in texts:
        for hit in re.findall(r"[a-zA-Z][a-zA-Z0-9_]{1,22}\{[^{}\r\n]{1,220}\}",text):
            if hit not in markers:
                markers.append(hit)
    return markers[:12]


def result():
    print(json.dumps(dict(executed=executed, trace=trace[:15], candidates=markers(), excerpts=[v[:1000] for v in texts[:6]]),ensure_ascii=False))
