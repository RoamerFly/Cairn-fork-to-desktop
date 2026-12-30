"""User-authorized local directories exposed read-only to task workers.

The desktop process owns validation and persistence. The dispatcher inside the
Docker runtime reads the same JSON file from the mounted output directory and
bind-mounts each directory read-only into the project's worker container.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path

from core import output_root

MAX_DIRECTORIES = 16
CONTAINER_ROOT = "/home/kali/authorized"
PROJECT_ID = re.compile(r"^[A-Za-z0-9_-]+$")
_SAFE_PATH = re.compile(r'[A-Za-z]:[\\/][^:\x00-\x1f*?"<>|]+')


def _normalize(value) -> str:
    if os.name != "nt":
        raise ValueError("本机授权目录仅支持 Windows 桌面版")
    if not isinstance(value, str):
        raise ValueError("目录路径格式无效")
    text = value.strip().strip('"')
    if not text or len(text) > 400 or not _SAFE_PATH.fullmatch(text):
        raise ValueError("请选择本机磁盘上的文件夹完整路径，例如 D:\\资料\\题目")
    path = Path(text)
    if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3):
        raise ValueError("只能授权本地磁盘或移动磁盘上的文件夹")
    if not path.exists() or not path.is_dir():
        raise ValueError("文件夹不存在或无法访问：" + text)
    probe = Path(path.anchor)
    try:
        for name in path.parts[1:]:
            if name.endswith((" ", ".")) or probe.joinpath(name).is_reserved():
                raise ValueError("目录路径无效")
            probe /= name
            if probe.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("不支持链接或联接目录，请选择实际文件夹")
    except OSError as exc:
        raise ValueError("文件夹不存在或无法访问：" + text) from exc
    return os.path.normpath(str(path))


def normalize_directories(values) -> list[str]:
    if values is None:
        return []
    if not isinstance(values, list):
        raise ValueError("授权目录必须是路径列表")
    result: list[str] = []
    seen: set[str] = set()
    for item in values:
        path = _normalize(item)
        key = os.path.normcase(path)
        if key in seen:
            continue
        seen.add(key)
        result.append(path)
    if len(result) > MAX_DIRECTORIES:
        raise ValueError(f"最多授权 {MAX_DIRECTORIES} 个本机目录")
    return result


def container_path(index: int, directory: str) -> str:
    """Destination inside the worker; keep it ASCII so agents can quote it."""
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(directory).name).strip("-")[:40] or "dir"
    return f"{CONTAINER_ROOT}/{index}-{base}"


def authorized_path(project_id: str) -> Path:
    if not isinstance(project_id, str) or not PROJECT_ID.fullmatch(project_id):
        raise ValueError("无效的项目编号")
    return output_root() / project_id / "authorized.json"


def read_authorized(project_id: str) -> list[str]:
    path = authorized_path(project_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    directories = data.get("directories") if isinstance(data, dict) else None
    if not isinstance(directories, list):
        return []
    return [item for item in directories if isinstance(item, str)]


def write_authorized(project_id: str, directories) -> list[str]:
    """Validate again so a deleted folder never reaches the worker mounts."""
    cleaned = normalize_directories(directories)
    path = authorized_path(project_id)
    payload = {
        "project_id": project_id,
        "directories": cleaned,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    staged = path.with_suffix(".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        staged.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        staged.replace(path)
    except OSError as exc:
        raise RuntimeError("无法保存授权目录，请检查数据目录权限或磁盘空间。") from exc
    finally:
        try:
            staged.unlink(missing_ok=True)
        except OSError:
            pass
    return cleaned


def describe(project_id: str) -> dict:
    directories = read_authorized(project_id)
    return {
        "project": project_id,
        "directories": [{"path": item, "container": container_path(index, item),
                         "exists": Path(item).is_dir()}
                        for index, item in enumerate(directories, 1)],
    }


def native_pick_folder(initial: str = "") -> str:
    """Classic Windows folder picker for browser preview or before the window is ready."""
    if os.name != "nt":
        raise ValueError("仅支持 Windows 桌面版")
    from ctypes import wintypes

    class BrowseInfo(ctypes.Structure):
        _fields_ = [("hwndOwner", wintypes.HWND), ("pidlRoot", ctypes.c_void_p),
                    ("pszDisplayName", ctypes.c_void_p), ("lpszTitle", wintypes.LPCWSTR),
                    ("ulFlags", wintypes.UINT), ("lpfn", ctypes.c_void_p),
                    ("lParam", wintypes.LPARAM), ("iImage", ctypes.c_int)]

    shell32 = ctypes.windll.shell32
    ole32 = ctypes.windll.ole32
    # Prototype every pointer argument: on 64-bit Python an untyped int is
    # truncated to 32 bits, which would corrupt the PIDL handed to COM.
    shell32.SHBrowseForFolderW.argtypes = [ctypes.POINTER(BrowseInfo)]
    shell32.SHBrowseForFolderW.restype = ctypes.c_void_p
    shell32.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, wintypes.LPWSTR]
    shell32.SHGetPathFromIDListW.restype = wintypes.BOOL
    ole32.CoInitialize.argtypes = [ctypes.c_void_p]
    ole32.CoInitialize.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None
    initialized = ole32.CoInitialize(None) in (0, 1)
    try:
        display = ctypes.create_unicode_buffer(260)
        info = BrowseInfo()
        info.pszDisplayName = ctypes.cast(display, ctypes.c_void_p)
        info.lpszTitle = "选择本机授权文件目录（Agent 只读）"
        info.ulFlags = 0x0001 | 0x0010  # BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE
        pidl = shell32.SHBrowseForFolderW(ctypes.byref(info))
        if not pidl:
            return ""
        try:
            buffer = ctypes.create_unicode_buffer(260)
            if not shell32.SHGetPathFromIDListW(pidl, buffer):
                return ""
            return buffer.value
        finally:
            ole32.CoTaskMemFree(pidl)
    finally:
        if initialized:
            ole32.CoUninitialize()
