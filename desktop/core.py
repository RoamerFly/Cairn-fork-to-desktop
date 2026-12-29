"""Runtime extraction and configuration helpers for Cairn Desktop."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
import urllib.error
import urllib.request
from pathlib import Path
from zipfile import ZipFile


APP_TITLE = "Cairn 桌面版"
WORKER_IMAGE = "ghcr.io/oritera/cairn-worker-container@sha256:d90d40b7c634b8d5dc9464e04b863a185b9efe964ffd2b246f6e5cbc2a2ef053"
SERVER_URL = "http://127.0.0.1:8000"
PLACEHOLDER = "REPLACE_WITH_YOUR_DEEPSEEK_API_KEY"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def bundled_payload() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent / "build"))
    return base / "cairn-runtime.zip"


def app_version() -> str:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    try:
        text = (base / "version.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return "0.0.0"
    return text if re.fullmatch(r"\d+\.\d+\.\d+", text) else "0.0.0"


def storage_root() -> Path:
    override = os.environ.get("CAIRN_DESKTOP_STORAGE_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "CairnDesktopData"
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return base / "CairnDesktop"


def runtime_root() -> Path:
    return storage_root() / "app"


def data_root() -> Path:
    return storage_root() / "data"


def output_root() -> Path:
    return storage_root() / "output"


def migrate_legacy_storage(root: Path) -> None:
    """Copy old AppData or runtime state into the sidecar without overwriting it."""
    data = root / "data"
    old_root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "CairnDesktop"
    candidates = (
        (root / "runtime" / "dispatch.yaml", root / "runtime" / "datas" / "cairn"),
        (old_root / "data" / "dispatch.yaml", old_root / "data" / "cairn"),
        (old_root / "runtime" / "dispatch.yaml", old_root / "runtime" / "datas" / "cairn"),
    )
    for old_config, old_database in candidates:
        if old_config.is_file() and not (data / "dispatch.yaml").exists():
            data.mkdir(parents=True, exist_ok=True)
            shutil.copy2(old_config, data / "dispatch.yaml")
        if old_database.is_dir() and not (data / "cairn").exists():
            data.mkdir(parents=True, exist_ok=True)
            shutil.copytree(old_database, data / "cairn")


def ensure_runtime(payload: Path, destination: Path) -> None:
    digest = hashlib.sha256(payload.read_bytes()).hexdigest()
    stamp = destination / ".payload-sha256"
    try:
        if stamp.is_file() and stamp.read_text(encoding="ascii").strip() == digest:
            return
    except (OSError, UnicodeDecodeError):
        pass  # A damaged stamp only triggers a clean re-extract.
    destination.parent.mkdir(parents=True, exist_ok=True)
    suffix = uuid.uuid4().hex
    stage = destination.parent / f".{destination.name}.stage-{suffix}"
    backup = destination.parent / f".{destination.name}.backup-{suffix}"
    try:
        stage.mkdir()
        with ZipFile(payload) as archive:
            for member in archive.infolist():
                target = (stage / member.filename).resolve()
                if not target.is_relative_to(stage.resolve()):
                    raise ValueError("Invalid bundled file path")
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(member) as source, target.open("wb") as output:
                        shutil.copyfileobj(source, output)
        (stage / ".payload-sha256").write_text(digest, encoding="ascii")
        if destination.exists():
            destination.replace(backup)
        try:
            stage.replace(destination)
        except Exception:
            if backup.exists():
                backup.replace(destination)
            raise
    finally:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
        if backup.exists() and destination.exists():
            try:
                shutil.rmtree(backup)
            except OSError:
                # The replacement is already active; a locked old file should
                # not make the new desktop version fail to launch.
                pass


def make_config(template: str, api_key: str, model: str) -> str:
    api_key = api_key.strip()
    if not api_key or api_key == PLACEHOLDER:
        raise ValueError("请填写 DeepSeek API Key。")
    if model not in {"deepseek-flash", "deepseek-v4-pro"}:
        raise ValueError("请选择受支持的 DeepSeek 模型。")
    result = template.replace(f'OPENAI_API_KEY: "{PLACEHOLDER}"', f"OPENAI_API_KEY: {json.dumps(api_key)}")
    result = result.replace('CODEX_MODEL: "deepseek-flash"', f"CODEX_MODEL: {json.dumps(model)}")
    if result == template or PLACEHOLDER in result:
        raise ValueError("内置配置模板不兼容。")
    return result


def load_saved_settings(path: Path) -> tuple[str, str]:
    """Read key/model from a possibly hand-edited or damaged config."""
    key = ""
    model = "deepseek-flash"
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return key, model
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("OPENAI_API_KEY:"):
            try:
                value = json.loads(stripped.split(":", 1)[1].strip())
            except (ValueError, TypeError):
                continue
            if isinstance(value, str):
                key = value
        elif stripped.startswith("CODEX_MODEL:"):
            try:
                value = json.loads(stripped.split(":", 1)[1].strip())
            except (ValueError, TypeError):
                continue
            if value in {"deepseek-flash", "deepseek-v4-pro"}:
                model = value
    return key, model


def find_docker_desktop() -> Path | None:
    """Find the installed desktop app, including custom Windows install locations."""
    candidates = []
    if sys.platform == "win32":
        import winreg
        key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Docker Desktop"
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, key) as entry:
                    folder, _ = winreg.QueryValueEx(entry, "InstallLocation")
                if isinstance(folder, str):
                    candidates.append(Path(folder.strip().strip('"')) / "Docker Desktop.exe")
            except (OSError, ValueError):
                continue
    roots = [os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
             os.environ.get("LOCALAPPDATA")]
    candidates.extend(Path(root) / "Docker" / "Docker" / "Docker Desktop.exe"
                      for root in roots[:2] if root)
    if roots[2]:
        candidates.append(Path(roots[2]) / "Programs" / "Docker" / "Docker" / "Docker Desktop.exe")
    cli = shutil.which("docker")
    if cli:
        candidates.append(Path(cli).resolve().parent.parent.parent / "Docker Desktop.exe")
    return next((path for path in candidates if path.is_absolute() and path.is_file()), None)


def docker_desktop_diagnostic() -> str:
    """Report installation evidence without treating it as engine readiness."""
    if find_docker_desktop():
        return "已找到 Docker Desktop，但 Linux 引擎尚未就绪。"
    return "未找到 Docker Desktop 安装文件；请检查安装位置或重新安装。"


def docker_available() -> tuple[bool, str]:
    if not shutil.which("docker"):
        return False, "当前环境找不到 Docker CLI"
    try:
        result = subprocess.run(
            ["docker", "version", "--format", "{{.Server.Version}}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False, "Linux 引擎不可用"
    if result.returncode != 0 or not result.stdout.strip():
        return False, "无法连接 Docker 引擎"
    return True, f"已就绪 · {result.stdout.strip()}"


def server_available() -> bool:
    try:
        with urllib.request.urlopen(f"{SERVER_URL}/projects", timeout=3) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError):
        return False
