from __future__ import annotations

import io
import json
import logging
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import socket
import tarfile
import threading

import docker
from docker.errors import APIError, DockerException, NotFound
from docker.models.containers import Container

from cairn.dispatcher.config import ContainerConfig
from cairn.dispatcher.runtime.process import ManagedProcess

LOG = logging.getLogger(__name__)

AUTHORIZED_MOUNT_ROOT = "/home/kali/authorized"
AUTHORIZED_START = "<!-- cairn-desktop:authorized:start -->"
AUTHORIZED_END = "<!-- cairn-desktop:authorized:end -->"
DEFAULT_AGENT_INSTRUCTIONS = (
    "# Cairn Desktop workspace\n"
    "Keep testing notes, command output and evidence in this project directory. "
    "Work only within the target and goal supplied for this project. "
    "Do not write API keys or credentials into evidence files.\n"
)


class ContainerManager:
    _PREFIX = "cairn-dispatch-"

    def __init__(self, config: ContainerConfig):
        self._config = config
        self._client = docker.from_env()
        self._persistence_host_root: Path | None = None
        self._persistence_local_root: Path | None = None
        if config.persistence_root:
            local_root = Path(config.persistence_root)
            if not local_root.is_absolute():
                raise ValueError("container.persistence_root must be an absolute path")
            current = self._client.containers.get(socket.gethostname())
            mounts = current.attrs.get("Mounts", [])
            mount = next((item for item in mounts if item.get("Destination") == str(local_root)), None)
            if not mount or mount.get("Type") != "bind" or not mount.get("Source"):
                raise RuntimeError(f"dispatcher is missing bind mount for {local_root}")
            self._persistence_host_root = Path(mount["Source"])
            self._persistence_local_root = local_root
        self._ensure_running_locks: dict[str, threading.Lock] = {}
        self._ensure_running_locks_guard = threading.Lock()

    def close(self) -> None:
        self._client.close()

    def artifact_root(self) -> str | None:
        return "/home/kali/workspace/.cairn" if self._persistence_host_root is not None else None

    def container_name(self, project_id: str) -> str:
        sanitized = project_id.replace("/", "-")
        return f"{self._PREFIX}{sanitized}"

    def ensure_running(self, project_id: str) -> str:
        name = self.container_name(project_id)
        with self._ensure_running_lock(name):
            return self._ensure_running_locked(project_id, name)

    def _ensure_running_locked(self, project_id: str, name: str) -> str:
        state = self.inspect_state(name)
        if state == "running":
            self._verify_workspace_mounts(name)
            LOG.debug("container already running project=%s container=%s", project_id, name)
            return name
        if state is not None:
            self._verify_workspace_mounts(name)
            LOG.info("starting existing container project=%s container=%s state=%s", project_id, name, state)
            self._start_existing(name)
            return name
        LOG.info("creating container project=%s container=%s image=%s", project_id, name, self._config.image)
        try:
            volumes = self._workspace_volumes(project_id)
            container = self._client.containers.run(
                self._config.image,
                ["sleep", "infinity"],
                detach=True,
                name=name,
                network_mode=self._config.network_mode,
                cap_add=self._config.cap_add or None,
                volumes=volumes or None,
            )
            if volumes:
                result = container.exec_run(["git", "init", "--quiet", "/home/kali/workspace"])
                if result.exit_code != 0:
                    container.remove(force=True)
                    raise RuntimeError(f"failed to initialize agent workspace for project {project_id}")
            LOG.info("created container project=%s container=%s", project_id, name)
            return name
        except APIError as exc:
            if not self._is_name_conflict(exc):
                raise RuntimeError(f"failed to create container {name}: {exc}") from exc
        LOG.info("container name conflict, reusing existing container project=%s container=%s", project_id, name)
        state = self.inspect_state(name)
        if state == "running":
            self._verify_workspace_mounts(name)
            return name
        if state is not None:
            self._verify_workspace_mounts(name)
            LOG.info("starting conflicted existing container project=%s container=%s state=%s", project_id, name, state)
            self._start_existing(name)
            return name
        raise RuntimeError(f"failed to create container {name}")

    def _bind_source(self, source: str) -> str:
        """Translate a Windows host path into the form the Docker daemon accepts.

        Docker Desktop's Linux daemon exposes Windows drives below a mount root
        (e.g. ``/run/desktop/mnt/host/c/...``). Inside the dispatcher container the
        persistence mount's ``Source`` reveals which root is in use; adapt the
        user-authorized directory paths to it so the daemon can bind them.
        """
        match = re.fullmatch(r"([A-Za-z]):[\\/](.+)", source)
        if not match:
            return source
        drive = match.group(1).lower()
        rest = match.group(2).replace("\\", "/").strip("/")
        root = str(self._persistence_host_root or "").replace("\\", "/").lower()
        for prefix in ("/run/desktop/mnt/host", "/host_mnt", "/mnt/host"):
            if re.match(rf"^{re.escape(prefix)}/[a-z](?:/|$)", root):
                return f"{prefix}/{drive}/{rest}"
        return source

    def authorized_directories(self, project_id: str) -> list[tuple[str, str]]:
        """Read user-authorized local directories written by the desktop host."""
        if self._persistence_local_root is None or self._persistence_host_root is None:
            return []
        if not re.fullmatch(r"[A-Za-z0-9_-]+", project_id):
            return []
        path = self._persistence_local_root / project_id / "authorized.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        entries = data.get("directories") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            return []
        result: list[tuple[str, str]] = []
        seen: set[str] = set()
        for index, entry in enumerate(entries, 1):
            if not isinstance(entry, str) or not entry.strip():
                continue
            source = entry.strip()
            # The dispatcher runs in Linux; the paths refer to the Docker host.
            if re.match(r"^[A-Za-z]:[\\/]", source):
                name = PureWindowsPath(source).name
            elif source.startswith("/"):
                name = PurePosixPath(source).name
            else:
                LOG.warning("ignored invalid authorized directory project=%s path=%s", project_id, entry)
                continue
            key = source.lower() if re.match(r"^[A-Za-z]:", source) else source
            if key in seen:
                continue
            seen.add(key)
            base = re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-")[:40] or "dir"
            result.append((self._bind_source(source), f"{AUTHORIZED_MOUNT_ROOT}/{index}-{base}"))
        return result

    @staticmethod
    def _write_agent_instructions(workspace: Path, mounts: list[tuple[str, str]]) -> None:
        instructions = workspace / "AGENTS.md"
        try:
            existing = instructions.read_text(encoding="utf-8")
            exists = True
        except OSError:
            existing = DEFAULT_AGENT_INSTRUCTIONS
            exists = False
        block = re.compile(
            r"\n*" + re.escape(AUTHORIZED_START) + r".*?" + re.escape(AUTHORIZED_END) + r"\n*", re.S
        )
        text = block.sub("\n", existing).rstrip("\n")
        if mounts:
            lines = [
                AUTHORIZED_START,
                "## 本机授权文件目录（只读）",
                "用户已为本任务授权以下本机目录，并以只读方式挂载在容器内。"
                "可直接列出并读取其中文件以推进任务；不要尝试修改这些目录，也不要上传其中的内容。",
                *[f"- `{destination}`" for _source, destination in mounts],
                AUTHORIZED_END,
            ]
            text += "\n\n" + "\n".join(lines)
        merged = text.rstrip("\n") + "\n"
        if not exists or merged != existing:
            instructions.write_text(merged, encoding="utf-8")

    def _workspace_volumes(self, project_id: str) -> dict[str, dict[str, str]]:
        if self._persistence_host_root is None or self._persistence_local_root is None:
            return {}
        if not re.fullmatch(r"[A-Za-z0-9_-]+", project_id):
            raise ValueError(f"invalid project id for persistent workspace: {project_id}")
        project_root = self._persistence_local_root / project_id
        workspace = project_root / "workspace"
        codex_state = project_root / "codex"
        for directory in (project_root, workspace, codex_state):
            directory.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(directory, 0o777)
            except OSError as exc:
                LOG.warning("could not set agent workspace permissions path=%s error=%s", directory, exc)
        authorized = self.authorized_directories(project_id)
        self._write_agent_instructions(workspace, authorized)
        volumes = {
            str(self._persistence_host_root / project_id / "workspace"): {
                "bind": "/home/kali/workspace", "mode": "rw"
            },
            str(self._persistence_host_root / project_id / "codex"): {
                "bind": "/home/kali/.codex", "mode": "rw"
            },
        }
        for source, destination in authorized:
            if source not in volumes:
                volumes[source] = {"bind": destination, "mode": "ro"}
        return volumes

    def _verify_workspace_mounts(self, name: str) -> None:
        if self._persistence_host_root is None:
            return
        container = self._require_container(name)
        mounts = {mount.get("Destination"): mount for mount in container.attrs.get("Mounts", [])}
        project_id = name.removeprefix(self._PREFIX)
        expected = self._workspace_volumes(project_id)

        def normalized(path: str) -> str:
            return path.replace("\\", "/").rstrip("/")

        if any(
            mounts.get(volume["bind"], {}).get("Type") != "bind"
            or normalized(str(mounts.get(volume["bind"], {}).get("Source", ""))) != normalized(source)
            for source, volume in expected.items()
        ):
            raise RuntimeError(
                f"existing worker {name} uses a different workspace; preserve its files and remove it before resuming "
                "（已有 Worker 容器的挂载目录或本机授权目录已变更；请在任务过程图的“授权目录”中重置 Worker 容器后重试）"
            )

    def _ensure_running_lock(self, name: str) -> threading.Lock:
        with self._ensure_running_locks_guard:
            lock = self._ensure_running_locks.get(name)
            if lock is None:
                lock = threading.Lock()
                self._ensure_running_locks[name] = lock
            return lock

    def inspect_state(self, name: str) -> str | None:
        container = self._get_container(name)
        if container is None:
            return None
        try:
            container.reload()
        except DockerException as exc:
            raise RuntimeError(f"failed to inspect container {name}: {exc}") from exc
        state = container.attrs.get("State", {}).get("Status")
        return str(state) if state else None

    def cleanup_completed(self, project_id: str) -> bool:
        name = self.container_name(project_id)
        state = self.inspect_state(name)
        if state is None:
            return True
        container = self._require_container(name)
        if self._config.completed_action == "remove":
            LOG.info("removing completed project container project=%s container=%s", project_id, name)
            try:
                container.remove(force=True)
            except NotFound:
                return True
            except DockerException as exc:
                LOG.warning("failed to remove container=%s error=%s", name, exc)
                return False
            return self.inspect_state(name) is None
        elif state == "running":
            LOG.info("stopping completed project container project=%s container=%s", project_id, name)
            try:
                container.stop(timeout=1)
            except NotFound:
                return True
            except DockerException as exc:
                LOG.warning("failed to stop container=%s error=%s", name, exc)
                return False
            return self.inspect_state(name) != "running"
        return True

    def cleanup_stopped(self, project_id: str) -> bool:
        name = self.container_name(project_id)
        state = self.inspect_state(name)
        if state != "running":
            return True
        LOG.info("stopping stopped project container project=%s container=%s", project_id, name)
        container = self._require_container(name)
        try:
            container.stop(timeout=1)
        except NotFound:
            return True
        except DockerException as exc:
            LOG.warning("failed to stop stopped project container=%s error=%s", name, exc)
            return False
        return self.inspect_state(name) != "running"

    def cleanup_orphan(self, name: str) -> bool:
        state = self.inspect_state(name)
        if state is None:
            return True
        LOG.info("removing orphan project container container=%s state=%s", name, state)
        container = self._require_container(name)
        try:
            container.remove(force=True)
        except NotFound:
            return True
        except DockerException as exc:
            LOG.warning("failed to remove orphan container=%s error=%s", name, exc)
            return False
        return self.inspect_state(name) is None

    def managed_container_names(self) -> list[str]:
        try:
            containers = self._client.containers.list(all=True)
        except DockerException as exc:
            LOG.warning("failed to list managed containers error=%s", exc)
            return []
        return sorted(container.name for container in containers if container.name.startswith(self._PREFIX))

    def needs_completed_cleanup(self, project_id: str) -> bool:
        name = self.container_name(project_id)
        state = self.inspect_state(name)
        if state is None:
            return False
        if self._config.completed_action == "remove":
            return True
        return state == "running"

    def needs_orphan_cleanup(self, name: str) -> bool:
        return self.inspect_state(name) is not None

    def needs_stopped_cleanup(self, project_id: str) -> bool:
        return self.inspect_state(self.container_name(project_id)) == "running"

    def build_exec_process(
        self,
        container_name: str,
        env: dict[str, str],
        command: list[str],
        timeout_seconds: int | None = None,
        kill_after_seconds: int = 5,
    ) -> ManagedProcess:
        container = self._require_container(container_name)
        argv: list[str] = []
        if timeout_seconds is not None:
            argv.extend(
                [
                    "timeout",
                    "-k",
                    f"{kill_after_seconds}s",
                    f"{timeout_seconds}s",
                ]
            )
        argv.extend(command)
        return ManagedProcess(container, argv, env)

    def write_text_file(self, container_name: str, path: str, content: str) -> None:
        archive_path, archive = self._text_file_archive(path, content)
        container = self._require_container(container_name)
        try:
            ok = container.put_archive(archive_path, archive)
        except DockerException as exc:
            raise RuntimeError(f"failed to write container file {path}: {exc}") from exc
        if not ok:
            raise RuntimeError(f"failed to write container file {path}")

    def _start_existing(self, name: str) -> None:
        LOG.debug("starting container=%s", name)
        container = self._require_container(name)
        try:
            container.start()
            return
        except DockerException as exc:
            if self.inspect_state(name) == "running":
                return
            raise RuntimeError(f"failed to start container {name}: {exc}") from exc

    def _get_container(self, name: str) -> Container | None:
        try:
            return self._client.containers.get(name)
        except NotFound:
            return None
        except DockerException as exc:
            raise RuntimeError(f"failed to get container {name}: {exc}") from exc

    def _require_container(self, name: str) -> Container:
        container = self._get_container(name)
        if container is None:
            raise RuntimeError(f"container not found: {name}")
        return container

    @staticmethod
    def _is_name_conflict(exc: APIError) -> bool:
        status_code = getattr(getattr(exc, "response", None), "status_code", None)
        explanation = str(getattr(exc, "explanation", "") or exc)
        return status_code == 409 or "is already in use" in explanation

    @staticmethod
    def _text_file_archive(path: str, content: str) -> tuple[str, bytes]:
        target = PurePosixPath(path)
        if not target.is_absolute() or target.name in ("", ".", ".."):
            raise ValueError(f"container file path must be absolute: {path}")
        parts = target.parts[1:]
        if not parts or any(part in ("", ".", "..") for part in parts):
            raise ValueError(f"invalid container file path: {path}")
        if len(parts) == 1:
            archive_path = "/"
            archive_parts = parts
        else:
            archive_path = f"/{parts[0]}"
            archive_parts = parts[1:]

        payload = content.encode("utf-8")
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as archive:
            parent = ""
            for part in archive_parts[:-1]:
                parent = f"{parent}/{part}" if parent else part
                info = tarfile.TarInfo(parent)
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                archive.addfile(info)

            file_name = "/".join(archive_parts)
            info = tarfile.TarInfo(file_name)
            info.size = len(payload)
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(payload))
        return archive_path, stream.getvalue()
