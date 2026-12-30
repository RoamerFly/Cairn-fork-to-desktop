"""Storage usage summary and conservative cleanup of stale temp files.

Only application-owned temporary artifacts older than a day are ever removed.
Project outputs, conversations, reports and downloaded attachments are never
touched by cleanup; they can only be inspected or opened by the user.
"""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from core import data_root, output_root, runtime_root, storage_root

SCAN_DEADLINE_SECONDS = 2.5
STALE_AGE_SECONDS = 24 * 3600


def _scan(path: Path, deadline: float, exclude: tuple[Path, ...] = ()) -> tuple[int, int, bool]:
    total = 0
    files = 0
    if not path.exists():
        return total, files, False
    excluded = {os.path.normcase(os.path.abspath(item)) for item in exclude}
    stack = [path]
    while stack:
        if time.monotonic() > deadline:
            return total, files, True
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            if os.path.normcase(os.path.abspath(entry.path)) in excluded:
                continue
            if time.monotonic() > deadline:
                return total, files, True
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))
                elif entry.is_file(follow_symlinks=False):
                    files += 1
                    total += entry.stat(follow_symlinks=False).st_size
            except OSError:
                continue
    return total, files, False


def _temp_candidates() -> list[Path]:
    candidates: list[Path] = []
    data = data_root()
    for pattern in ("*.tmp", "*.stage-*", "*.backup-*"):
        candidates.extend(data.glob(pattern))
    contest = data / "contest"
    if contest.is_dir():
        candidates.extend(contest.rglob("*.tmp"))
    output = output_root()
    if output.is_dir():
        candidates.extend(output.glob("*/authorized.tmp"))
    root = storage_root()
    for pattern in (".app.stage-*", ".app.backup-*"):
        candidates.extend(root.glob(pattern))
    seen: set[str] = set()
    unique = []
    for path in candidates:
        key = os.path.normcase(os.path.abspath(path))
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def storage_usage(deadline_seconds: float = SCAN_DEADLINE_SECONDS) -> dict:
    deadline = time.monotonic() + deadline_seconds
    data = data_root()
    categories = []
    partial = False
    total = 0

    def add(key: str, label: str, path: Path, *, measured=None):
        nonlocal partial, total
        size, files, cut = measured if measured is not None else _scan(path, deadline)
        partial = partial or cut
        total += size
        categories.append({"key": key, "label": label, "path": str(path),
                           "bytes": size, "files": files, "exists": path.exists()})

    add("contest", "对话与附件", data / "contest")
    add("output", "任务报告与导出", output_root())
    add("config", "配置与数据库", data,
        measured=_scan(data, deadline, exclude=(data / "contest", data / "webview")))
    add("logs", "运行日志", storage_root() / "logs")
    add("webview", "界面缓存", data / "webview")
    add("runtime", "运行环境", runtime_root())

    now = time.time()
    stale_count = 0
    stale_bytes = 0
    for path in _temp_candidates():
        try:
            info = path.stat()
        except OSError:
            continue
        if now - info.st_mtime >= STALE_AGE_SECONDS:
            stale_count += 1
            if path.is_dir() and not path.is_symlink():
                stale_bytes += _scan(path, time.monotonic() + 0.5)[0]
            else:
                stale_bytes += info.st_size
    return {"root": str(storage_root()), "categories": categories, "total_bytes": total,
            "partial": partial, "stale_temp": {"files": stale_count, "bytes": stale_bytes}}


def cleanup_stale_temp(now: float | None = None) -> dict:
    now = time.time() if now is None else now
    removed = 0
    freed = 0
    failed = 0
    for path in _temp_candidates():
        try:
            info = path.stat()
        except OSError:
            continue
        if now - info.st_mtime < STALE_AGE_SECONDS:
            continue
        try:
            if path.is_dir() and not path.is_symlink():
                size, _, _ = _scan(path, time.monotonic() + 1.0)
                shutil.rmtree(path)
                freed += size
            else:
                size = info.st_size
                path.unlink()
                freed += size
            removed += 1
        except OSError:
            failed += 1
    return {"removed": removed, "bytes": freed, "failed": failed}
