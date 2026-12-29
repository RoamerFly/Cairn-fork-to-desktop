"""Local paths and user-requested browser links. No automatic navigation."""
import base64
import os
import re
import stat
from pathlib import Path
from urllib.parse import urlsplit

from contest_tools import FILE_LIMIT


def checked_path(value):
    if (os.name != "nt" or not isinstance(value, str) or
            not re.fullmatch(r'[A-Za-z]:[\\/][^:\x00-\x1f*?"<>|]+', value)):
        raise ValueError("请粘贴本机文件或文件夹的完整路径")
    import ctypes
    path = Path(value)
    if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3):
        raise ValueError("请选择本地磁盘上的文件")
    part = Path(path.anchor)
    for name in path.parts[1:]:
        if name.endswith((" ", ".")) or part.joinpath(name).is_reserved():
            raise ValueError("本地路径无效")
        part /= name
        if part.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("请粘贴原始文件路径，不支持链接或联接目录")
    if part == Path(path.anchor):
        raise ValueError("请选择一个具体文件或文件夹")
    return part


def local_input(value, read=False):
    try:
        path = checked_path(value)
        if path.is_file():
            size = path.stat().st_size
            if not 0 < size <= FILE_LIMIT:
                raise ValueError("请选择非空且不超过 12 MiB 的文件")
            with path.open("rb") as stream:
                raw = stream.read(FILE_LIMIT + 1)
            if len(raw) != size:
                raise ValueError("文件已更改，请重试")
            return {"name":path.name, "data":base64.b64encode(raw).decode("ascii")}
        if read or not path.is_dir():
            raise ValueError("此项不是普通文件")
        entries = []
        for item in path.iterdir():
            if len(entries) >= 500:
                break
            try:
                meta = item.lstat()
            except OSError:
                continue
            if meta.st_file_attributes & (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_SYSTEM):
                continue
            if item.is_dir() or item.is_file():
                entries.append({"name":item.name, "size":meta.st_size, "directory":item.is_dir()})
        return {"folder":str(path), "entries":sorted(entries,key=lambda x:(not x["directory"],x["name"].casefold()))}
    except OSError as exc:
        raise ValueError("文件不存在或无法读取，请检查路径和权限") from exc


def web_url(value):
    if not isinstance(value,str) or len(value)>4096 or re.search(r'[\x00-\x20\\<>"\x7f]',value):
        raise ValueError("网址格式不正确")
    try:
        parsed=urlsplit(value)
        host=parsed.hostname
        port=parsed.port
    except ValueError as exc:
        raise ValueError("网址格式不正确，请检查主机名和端口") from exc
    if parsed.scheme not in ("http","https") or not host or parsed.username is not None:
        raise ValueError("仅支持不含登录凭据的 HTTP 或 HTTPS 网页")
    if port == 0:
        raise ValueError("端口无效")
    return parsed
