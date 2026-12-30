"""Loopback-only host for the upstream graph UI and read-only offline history."""

import json
import math
import mimetypes
import re
import os
import secrets
import sqlite3
import subprocess
import threading
import urllib.error
import urllib.request
from contextlib import closing, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import yaml

from core import CREATE_NO_WINDOW, SERVER_URL, app_version, data_root, output_root, runtime_root
from contest import ContestNotebook
from findings import generate_finding, read_finding
from graph_data import read_project_summaries, read_projects, read_record_text, read_runs
from graph_inject import GraphInjectionError, inject_graph
from local_dirs import (
    describe as describe_authorized, native_pick_folder, normalize_directories, read_authorized, write_authorized,
)
from storage_report import cleanup_stale_temp, storage_usage
from web_service import DesktopService

WEB = Path(__file__).resolve().parent / "web"
ASSETS = Path(__file__).resolve().parent / "assets"
PREFERENCE_DEFAULTS = {"layout_mode": "klay_tb", "actor_name": "用户", "sidePanelWidth": 390,
                       "remember_close": False, "close_behavior": "ask"}
LAYOUT_MODES = {"klay_tb", "klay_lr", "dagre_tb", "dagre_lr", "elk_tb", "elk_lr"}
CLOSE_BEHAVIORS = {"ask", "exit", "tray"}
PREFERENCE_LOCK = threading.Lock()


def parse_object(raw: bytes, *, allow_empty: bool = False) -> dict:
    """Decode a JSON object body; arrays and scalars are client errors, not 500s."""
    if allow_empty and not raw:
        return {}
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("请求内容不是有效的 JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("请求内容必须是 JSON 对象")
    return payload


def _panel_width(value):
    """Return a clamped integer width, or None when the value is not a real number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return max(260, min(1500, int(value)))


def sanitize_preferences(saved) -> dict:
    """Ignore invalid fields so a hand-edited ui.json never breaks the settings UI."""
    prefs = PREFERENCE_DEFAULTS.copy()
    if not isinstance(saved, dict):
        return prefs
    mode = saved.get("layout_mode")
    if isinstance(mode, str) and mode in LAYOUT_MODES:
        prefs["layout_mode"] = mode
    actor = saved.get("actor_name")
    if isinstance(actor, str) and actor.strip():
        prefs["actor_name"] = actor.strip()[:100]
    width = _panel_width(saved.get("sidePanelWidth"))
    if width is not None:
        prefs["sidePanelWidth"] = width
    remember = saved.get("remember_close")
    if isinstance(remember, bool):
        prefs["remember_close"] = remember
    behavior = saved.get("close_behavior")
    if isinstance(behavior, str) and behavior in CLOSE_BEHAVIORS:
        prefs["close_behavior"] = behavior
    if not prefs["remember_close"]:
        prefs["close_behavior"] = "ask"
    return prefs


def read_preferences(path: Path) -> dict:
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    return sanitize_preferences(saved)


def update_preferences(path: Path, changes: dict) -> dict:
    with PREFERENCE_LOCK:
        return _update_preferences(path, changes)


def _update_preferences(path: Path, changes: dict) -> dict:
    if not isinstance(changes, dict):
        raise ValueError("界面偏好必须是 JSON 对象")
    unknown = set(changes) - set(PREFERENCE_DEFAULTS)
    if unknown:
        raise ValueError("未知界面偏好：" + ", ".join(sorted(unknown)))
    prefs = read_preferences(path)
    for key, value in changes.items():
        if key == "layout_mode":
            if not isinstance(value, str) or value not in LAYOUT_MODES:
                raise ValueError("无效布局")
            prefs["layout_mode"] = value
        elif key == "actor_name":
            if not isinstance(value, str):
                raise ValueError("操作人名称必须是文字")
            prefs["actor_name"] = value.strip()[:100] or PREFERENCE_DEFAULTS["actor_name"]
        elif key == "sidePanelWidth":
            width = _panel_width(value)
            if width is None:
                raise ValueError("详情面板宽度必须是 260–1500 的整数")
            prefs["sidePanelWidth"] = width
        elif key == "remember_close":
            if not isinstance(value, bool):
                raise ValueError("无效的窗口关闭选项")
            prefs["remember_close"] = value
        elif key == "close_behavior":
            if not isinstance(value, str) or value not in CLOSE_BEHAVIORS:
                raise ValueError("无效的窗口关闭选项")
            prefs["close_behavior"] = value
    if not prefs["remember_close"]:
        prefs["close_behavior"] = "ask"
    staged = path.with_suffix(".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        staged.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
        staged.replace(path)
    except OSError as exc:
        raise RuntimeError("无法保存界面偏好，请检查数据目录权限或磁盘空间。") from exc
    finally:
        try:
            staged.unlink(missing_ok=True)
        except OSError:
            pass
    return prefs


def normalize(detail):
    project = detail["project"].copy()
    project["bootstrap_enabled"] = bool(project.get("bootstrap_enabled", True))
    project["reason"] = ({"worker": project["reason_worker"], "trigger": project.get("reason_trigger"),
                          "started_at": project.get("reason_started_at"),
                          "last_heartbeat_at": project.get("reason_last_heartbeat_at")}
                         if project.get("reason_worker") else None)
    return {**detail, "project": project}


class DesktopHost:
    def __init__(self, service=None):
        self.service = service or DesktopService()
        self.token = secrets.token_urlsafe(32)
        self.static = runtime_root() / "cairn" / "src" / "cairn" / "server" / "static"
        self.finding_lock = threading.Lock()
        self.contest = ContestNotebook()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def reply(self, status, content, mime="application/json; charset=utf-8", *, cache="no-store", etag=None):
                if content is None:
                    content = b""
                body = content if isinstance(content, bytes) else (
                    json.dumps(content, ensure_ascii=False).encode() if mime.startswith("application/json")
                    else content.encode())
                self.send_response(status)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", cache)
                if etag:
                    self.send_header("ETag", etag)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "same-origin")
                self.send_header("Content-Security-Policy", "frame-ancestors 'self'")
                self.send_header("X-Frame-Options", "SAMEORIGIN")
                with suppress(BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                    self.end_headers()
                    self.wfile.write(body)

            def dispatch(self):
                if self.headers.get("Host") != f"127.0.0.1:{owner.server.server_port}":
                    return self.reply(403, {"detail": "Invalid host"})
                try:
                    if self.command != "GET" and not secrets.compare_digest(
                            self.headers.get("X-Cairn-Token", ""), owner.token):
                        return self.reply(403, {"detail": "Invalid desktop token"})
                    parsed = urlsplit(self.path)
                    path = unquote(parsed.path)
                    try:
                        length = int(self.headers.get("Content-Length", "0"))
                    except ValueError:
                        return self.reply(400, {"detail": "请求头 Content-Length 无效"})
                    limit = 17_000_000 if path == "/desktop/contest" else 1_000_000
                    if length > limit or length < 0:
                        return self.reply(413, {"detail": "Request too large"})
                    body = self.rfile.read(length) if length else b""
                    if path == "/" and self.command == "GET":
                        page = (WEB / "shell.html").read_text(encoding="utf-8")
                        page = page.replace("__TOKEN__", owner.token).replace("__VERSION__", app_version())
                        page = page.replace("<!-- contest notebook -->", (WEB / "contest.html").read_text(encoding="utf-8"))
                        return self.reply(200, page, "text/html; charset=utf-8")
                    if path == "/desktop/pick-folder" and self.command == "POST":
                        if self.headers.get("Origin") != owner.url:
                            return self.reply(403, {"detail": "Invalid origin"})
                        payload = parse_object(body, allow_empty=True)
                        initial = payload.get("initial") if isinstance(payload.get("initial"), str) else ""
                        initial = initial if len(initial) <= 400 else ""
                        picker = owner.pick_folder or native_pick_folder
                        return self.reply(200, {"path": picker(initial)})
                    segments = path.strip("/").split("/")
                    if (len(segments) == 4 and segments[:2] == ["desktop", "projects"]
                            and segments[3] == "authorized"):
                        pid = segments[2]
                        if self.command == "GET":
                            owner.detail(pid)
                            return self.reply(200, describe_authorized(pid))
                        if self.command == "POST":
                            if self.headers.get("Origin") != owner.url:
                                return self.reply(403, {"detail": "Invalid origin"})
                            detail = owner.detail(pid)
                            payload = parse_object(body, allow_empty=True)
                            if "directories" not in payload:
                                return self.reply(400, {"detail": "缺少授权目录列表（directories）"})
                            directories = payload.get("directories")
                            write_authorized(pid, directories)
                            result = describe_authorized(pid)
                            if payload.get("apply") is True:
                                busy = owner.active_work(detail)
                                if busy:
                                    result.update(applied=False, apply_message="已保存。" + busy)
                                else:
                                    reset = owner.reset_worker(pid)
                                    result.update(applied=bool(reset.get("removed")),
                                                  apply_message="已保存。" + str(reset.get("message", "")))
                            return self.reply(200, result)
                        return self.reply(405, {"detail": "不支持的方法"})
                    if (len(segments) == 4 and segments[:2] == ["desktop", "projects"]
                            and segments[3] == "reset-worker" and self.command == "POST"):
                        if self.headers.get("Origin") != owner.url:
                            return self.reply(403, {"detail": "Invalid origin"})
                        pid = segments[2]
                        busy = owner.active_work(owner.detail(pid))
                        if busy:
                            return self.reply(409, {"detail": busy})
                        missing = [item for item in read_authorized(pid) if not Path(item).is_dir()]
                        if missing:
                            return self.reply(400, {"detail": "授权目录已不存在或被移动，请先在列表中移除后再重置："
                                                              + "；".join(missing)})
                        return self.reply(200, owner.reset_worker(pid))
                    if path == "/desktop/contest" and self.command == "POST":
                        payload = parse_object(body)
                        action = payload.get("action")
                        if not isinstance(action, str) or not action:
                            return self.reply(400, {"detail": "缺少工作台操作名称（action）"})
                        if action in ("python_run", "python_stop", "analyze", "open_inputs", "local_path", "local_file", "open_page") and self.headers.get("Origin") != owner.url:
                            return self.reply(403, {"detail": "Invalid origin"})
                        if action in ("local_path", "local_file", "open_page"):
                            from input_sources import local_input, web_url
                            value = payload.get("value")
                            if action in ("local_path", "local_file"):
                                return self.reply(200, local_input(value, action == "local_file"))
                            web_url(value)
                            os.startfile("microsoft-edge:" + value)
                            return self.reply(200, {})
                        if action == "open_inputs":
                            result=owner.contest.handle({**payload, "action":"input_directory"}, "", "")
                            os.startfile(result["path"])
                            return self.reply(200, {})
                        if action == "open_wp":
                            name = payload.get("folder")
                            root = (output_root() / "WP").resolve()
                            if not isinstance(name, str) or not re.fullmatch(r"WP-[^/\\:]*-[0-9a-f]{10}", name):
                                raise ValueError("无效的 WP 目录")
                            folder = (root / name).resolve()
                            if folder.parent != root or not folder.is_dir():
                                raise ValueError("找不到该 WP 目录")
                            os.startfile(str(folder))
                            return self.reply(200, {})
                        if action in ("open_exports", "open_agent"):
                            folder = output_root() / ("Agent资料" if action == "open_agent" else "工作记录")
                            if folder.is_dir():
                                os.startfile(str(folder))
                            return self.reply(200, {})
                        key = owner.service.key if action in ("chat", "analyze") else ""
                        return self.reply(200, owner.contest.handle(payload, key, owner.service.model))
                    if path == "/graph" and self.command == "GET":
                        page = (owner.static / "index.html").read_text(encoding="utf-8")
                        try:
                            page = inject_graph(page, token=owner.token, web=WEB)
                        except GraphInjectionError as exc:
                            return self.reply(500, {"detail": str(exc)})
                        return self.reply(200, page, "text/html; charset=utf-8")
                    if path.startswith(("/static/", "/desktop-assets/", "/desktop-icons/")):
                        base = owner.static if path.startswith("/static/") else ASSETS if path.startswith("/desktop-icons/") else WEB
                        file = (base / path.split("/", 2)[2]).resolve()
                        if not file.is_relative_to(base.resolve()) or not file.is_file():
                            return self.reply(404, {"detail": "File not found"})
                        try:
                            info = file.stat()
                        except OSError:
                            return self.reply(404, {"detail": "File not found"})
                        etag = f'"{info.st_mtime_ns:x}-{info.st_size:x}"'
                        tags = {tag.strip() for tag in self.headers.get("If-None-Match", "").split(",") if tag.strip()}
                        if "*" in tags or etag in tags or "W/" + etag in tags:
                            return self.reply(304, b"", "text/plain; charset=utf-8",
                                              cache="private, no-cache", etag=etag)
                        return self.reply(200, file.read_bytes(), mimetypes.guess_type(file)[0] or "application/octet-stream",
                                          cache="private, no-cache", etag=etag)
                    if path == "/desktop/status":
                        known = parse_qs(parsed.query).get("log_revision", [None])[0]
                        try:
                            revision = int(known) if known is not None else None
                        except ValueError:
                            revision = None
                        return self.reply(200, owner.service.status(revision))
                    if path == "/desktop/preferences":
                        preferences = data_root() / "ui.json"
                        if self.command == "GET":
                            return self.reply(200, read_preferences(preferences))
                        if self.command == "PUT":
                            return self.reply(200, update_preferences(preferences, parse_object(body)))
                    if path == "/desktop/storage" and self.command == "GET":
                        return self.reply(200, storage_usage())
                    if path == "/desktop/storage/cleanup" and self.command == "POST":
                        if self.headers.get("Origin") != owner.url:
                            return self.reply(403, {"detail": "Invalid origin"})
                        payload = parse_object(body, allow_empty=True)
                        if payload.get("confirm") is not True:
                            return self.reply(400, {"detail": "请确认后再清理过期临时文件"})
                        return self.reply(200, cleanup_stale_temp())
                    if path == "/desktop/window" and self.command == "POST":
                        request = parse_object(body)
                        if request.get("action") == "tray" and owner.minimize_to_tray:
                            owner.minimize_to_tray()
                        elif request.get("action") == "exit" and owner.exit_application:
                            owner.exit_application()
                        elif request.get("action") == "force_exit" and owner.force_exit_application:
                            owner.force_exit_application()
                        elif request.get("action") == "dismiss" and owner.dismiss_close_dialog:
                            owner.dismiss_close_dialog()
                        else:
                            return self.reply(400, {"detail": "未知窗口操作"})
                        return self.reply(200, {"accepted": True})
                    if path == "/desktop/action" and self.command == "POST":
                        request = parse_object(body)
                        action = request.pop("action", None)
                        if not isinstance(action, str) or not action.strip():
                            return self.reply(400, {"detail": "缺少操作名称（action）"})
                        return self.reply(200, owner.service.action(action, request))
                    if path == "/projects" and self.command == "POST":
                        payload = parse_object(body, allow_empty=True)
                        directories = payload.pop("authorized_dirs", None)
                        single = payload.pop("authorized_dir", None)
                        if directories is not None and not isinstance(directories, list):
                            raise ValueError("授权目录必须是路径列表")
                        if directories is None and single is not None:
                            directories = [single]
                        cleaned = normalize_directories(directories or [])
                        forwarded = urllib.request.Request(SERVER_URL + self.path, method="POST",
                            data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
                        try:
                            with urllib.request.urlopen(forwarded, timeout=15) as response:
                                status, raw, content_type = (response.status, response.read(),
                                                            response.headers.get("Content-Type", "application/json"))
                        except urllib.error.HTTPError as exc:
                            return self.reply(exc.code, exc.read())
                        except urllib.error.URLError:
                            return self.reply(503, {"detail": "Cairn 服务未启动。历史记录可查看；请点击顶栏状态按钮，在“运行环境”中启动服务后重试。"})
                        if cleaned:
                            try:
                                created = json.loads(raw)
                                write_authorized(created["project"]["id"], cleaned)
                            except (KeyError, TypeError, ValueError, OSError):
                                pass
                        try:
                            created_id = json.loads(raw)["project"]["id"]
                        except (KeyError, TypeError, ValueError):
                            created_id = ""
                        if isinstance(created_id, str) and created_id:
                            owner.clear_stale_worker(created_id)
                        return self.reply(status, raw, content_type)
                    parts = path.strip("/").split("/")
                    if len(parts) == 5 and parts[:2] == ["desktop", "projects"] and parts[3] == "findings":
                        detail = owner.detail(parts[2])
                        if self.command == "GET":
                            return self.reply(200, read_finding(parts[2], parts[4], detail))
                        if self.command == "POST":
                            if not owner.finding_lock.acquire(blocking=False):
                                return self.reply(409, {"detail": "正在整理另一条漏洞结果，请稍后重试。"})
                            try:
                                result = generate_finding(parts[2], parts[4], detail, owner.service.key, owner.service.model)
                                return self.reply(200, result)
                            finally:
                                owner.finding_lock.release()
                        return self.reply(405, {"detail": "不支持的方法"})
                    if len(parts) >= 4 and parts[:2] == ["desktop", "projects"] and parts[3] == "runs":
                        all_records = read_runs(output_root(), parts[2])

                        def usage_total(items):
                            usages = [item.get("token_usage") for item in items if isinstance(item.get("token_usage"), dict)]
                            totals = {}
                            for key in ("input_tokens", "output_tokens", "total_tokens", "cached_input_tokens"):
                                values = [usage.get(key) for usage in usages
                                          if isinstance(usage.get(key), int) and not isinstance(usage.get(key), bool)]
                                if values:
                                    totals[key] = sum(values)
                            return {**totals, "reported_stages": len(usages), "total_stages": len(items)}

                        if len(parts) == 5:
                            record = next((r for r in all_records if Path(r["directory"]).name == parts[4]), None)
                            if not record:
                                return self.reply(404, {"detail": "阶段不存在"})
                            return self.reply(200, {"stdout": read_record_text(record, "stdout.log"),
                                                    "stderr": read_record_text(record, "stderr.log")})
                        intent = parse_qs(parsed.query).get("intent_id", [""])[0]
                        exact = [r for r in all_records if intent and r.get("intent_id") == intent]
                        return self.reply(200, {"node_linked": bool(exact), "records": [
                            {**{k: v for k, v in r.items() if k != "directory"}, "record_id": Path(r["directory"]).name}
                            for r in (exact or all_records)],
                            "token_usage": {"project": usage_total(all_records), "intent": usage_total(exact)}})
                    if path == "/projects" and self.command == "GET":
                        return self.reply(200, owner.summaries())
                    if path == "/settings" and self.command == "GET":
                        return self.reply(200, owner.settings())
                    if len(parts) == 2 and parts[0] == "projects" and self.command == "GET":
                        return self.reply(200, owner.detail(parts[1]))
                    if len(parts) == 3 and parts[0] == "projects" and parts[2] == "export" and self.command == "GET":
                        detail = owner.detail(parts[1])
                        export_format = parse_qs(parsed.query).get("format", ["yaml"])[0]
                        if export_format == "yaml":
                            facts = {f["id"]: f["description"] for f in detail["facts"]}
                            snapshot = {"project": {"title": detail["project"]["title"], "origin": facts.get("origin", ""),
                                        "goal": facts.get("goal", ""), "bootstrap_enabled": detail["project"]["bootstrap_enabled"]},
                                        "facts": detail["facts"], "intents": detail["intents"], "hints": detail["hints"]}
                            return self.reply(200, yaml.safe_dump(snapshot, allow_unicode=True, sort_keys=False), "text/plain; charset=utf-8")
                        if export_format == "timeline":
                            return self.reply(200, owner.timeline(detail), "text/plain; charset=utf-8")
                        return self.reply(400, {"detail": "不支持的导出格式，仅支持 yaml 或 timeline"})
                    if parts[0] not in {"projects", "settings"}:
                        return self.reply(404, {"detail": "Unknown route"})
                    request = urllib.request.Request(SERVER_URL + self.path, method=self.command,
                        data=body or None, headers={"Content-Type": "application/json"})
                    try:
                        with urllib.request.urlopen(request, timeout=15) as response:
                            return self.reply(response.status, response.read(), response.headers.get("Content-Type", "application/json"))
                    except urllib.error.HTTPError as exc:
                        return self.reply(exc.code, exc.read())
                    except urllib.error.URLError:
                        return self.reply(503, {"detail": "Cairn 服务未启动。历史记录可查看；请点击顶栏状态按钮，在“运行环境”中启动服务后重试。"})
                except KeyError:
                    self.reply(404, {"detail": "记录不存在"})
                except json.JSONDecodeError:
                    self.reply(500, {"detail": "桌面服务内部错误：本地数据文件不是有效的 JSON"})
                except ValueError as exc:
                    self.reply(400, {"detail": str(exc)})
                except sqlite3.Error as exc:
                    self.reply(500, {"detail": f"桌面服务内部错误：本地数据库读取失败（{exc}）"})
                except OSError as exc:
                    self.reply(500, {"detail": f"桌面服务内部错误：本地文件操作失败（{exc}）"})
                except Exception as exc:  # keep API errors predictable for the desktop UI
                    self.reply(500, {"detail": f"桌面服务内部错误：{exc}"})

            do_GET = dispatch
            do_POST = dispatch
            do_PUT = dispatch
            do_DELETE = dispatch

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.minimize_to_tray = None
        self.exit_application = None
        self.force_exit_application = None
        self.dismiss_close_dialog = None
        self.pick_folder = None

    def start(self):
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        with self.contest.guard:
            for job in self.contest.python_jobs.values():
                job.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    @staticmethod
    def active_work(detail):
        """Explain why a worker cannot be replaced while a stage is running."""
        project = detail.get("project") or {}
        if project.get("reason"):
            return "该任务正在运行推理阶段，请等待阶段结束后再重置 Worker 容器。"
        for intent in detail.get("intents") or []:
            if intent.get("worker") and not intent.get("to"):
                return "该任务正在运行行动阶段，请等待阶段结束后再重置 Worker 容器。"
        return ""

    @staticmethod
    def reset_worker(project_id):
        """Remove only this project's worker container so new mounts apply.

        Some Docker CLIs (e.g. 29.x on Docker Desktop) exit 0 with empty output
        for ``docker rm -f`` on a missing container, so existence is checked
        explicitly instead of trusting the removal exit code.
        """
        name = "cairn-dispatch-" + project_id
        try:
            inspect = subprocess.run(["docker", "inspect", "--format", "{{.Id}}", name],
                                     capture_output=True, text=True, encoding="utf-8", errors="replace",
                                     timeout=15, creationflags=CREATE_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"removed": False, "message": f"无法调用 Docker：{exc}"}
        if inspect.returncode != 0:
            detail = ((inspect.stderr or "") + (inspect.stdout or "")).lower()
            if "no such" in detail:
                return {"removed": False, "message": "当前没有该任务的 Worker 容器，下次运行时会按最新授权目录创建。"}
            return {"removed": False, "message": "未能移除 Worker 容器，请确认 Docker 正在运行后重试。"}
        try:
            result = subprocess.run(["docker", "rm", "-f", name],
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=30, creationflags=CREATE_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"removed": False, "message": f"无法调用 Docker：{exc}"}
        if result.returncode == 0:
            return {"removed": True, "message": "已移除该任务的 Worker 容器，下次运行时将按最新授权目录重建。"}
        output = ((result.stderr or "") + (result.stdout or "")).lower()
        if "no such container" in output or "no such object" in output:
            return {"removed": False, "message": "当前没有该任务的 Worker 容器，下次运行时会按最新授权目录创建。"}
        return {"removed": False, "message": "未能移除 Worker 容器，请确认 Docker 正在运行后重试。"}

    @staticmethod
    def clear_stale_worker(project_id):
        """Remove a same-name worker left behind by a different data directory.

        Worker containers are named cairn-dispatch-<project id>, so a fresh data
        directory reuses ids like proj_001 while an older data directory's
        stopped worker still holds that name. Its mounts point at another output
        root and would block the new task, so drop only that foreign container.
        """
        if not re.fullmatch(r"[A-Za-z0-9_-]+", project_id):
            return False
        name = "cairn-dispatch-" + project_id
        try:
            inspect = subprocess.run(["docker", "inspect", "--format", "{{json .Mounts}}", name],
                                     capture_output=True, text=True, encoding="utf-8", errors="replace",
                                     timeout=15, creationflags=CREATE_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            return False
        if inspect.returncode != 0:
            return False
        try:
            mounts = json.loads(inspect.stdout or "[]") or []
        except ValueError:
            return False
        root = os.path.normcase(os.path.normpath(str(output_root())))
        foreign = False
        for mount in mounts:
            if not isinstance(mount, dict) or mount.get("Destination") not in ("/home/kali/workspace", "/home/kali/.codex"):
                continue
            source = os.path.normcase(os.path.normpath(str(mount.get("Source", ""))))
            if source == root or source.startswith(root + os.sep):
                return False
            foreign = True
        if not foreign:
            return False
        try:
            removed = subprocess.run(["docker", "rm", "-f", name], capture_output=True, text=True,
                                      encoding="utf-8", errors="replace", timeout=30,
                                      creationflags=CREATE_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return removed.returncode == 0

    def detail(self, pid):
        details = read_projects(data_root() / "cairn" / "cairn.db", pid)
        if not details:
            raise KeyError(pid)
        return normalize(details[0])

    def summaries(self):
        return [normalize({"project": item})["project"]
                for item in read_project_summaries(data_root() / "cairn" / "cairn.db")]

    def settings(self):
        database = data_root() / "cairn" / "cairn.db"
        if not database.is_file():
            return {"intent_timeout": 15, "reason_timeout": 15}
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            try:
                row = conn.execute("SELECT intent_timeout, reason_timeout FROM settings LIMIT 1").fetchone()
            except sqlite3.Error:
                row = None
            return dict(row) if row else {"intent_timeout": 15, "reason_timeout": 15}

    @staticmethod
    def timeline(detail):
        rows = [(detail["project"].get("created_at"), "创建项目")]
        rows += [(i.get("created_at"), f"行动 {i.get('id')}：{i.get('description') or ''}")
                 for i in detail["intents"]]
        rows += [(i.get("concluded_at"), f"完成行动 {i.get('id')} → {i.get('to')}")
                 for i in detail["intents"] if i.get("concluded_at")]
        rows += [(h.get("created_at"), f"提示：{h.get('content') or ''}") for h in detail["hints"]]
        rows = [(str(stamp or ""), str(description or "")) for stamp, description in rows]
        return "\n\n".join(f"{stamp}  {description}" for stamp, description in sorted(rows))
