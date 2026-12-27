from __future__ import annotations

import io
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from cairn.dispatcher.runtime.containers import ContainerManager


def test_text_file_archive_extracts_below_existing_top_level_directory() -> None:
    archive_path, payload = ContainerManager._text_file_archive(
        "/tmp/cairn-prompts/reason_execute-123/graph.yaml",
        "facts:\n- id: f001\n",
    )

    assert archive_path == "/tmp"
    with tarfile.open(fileobj=io.BytesIO(payload)) as archive:
        names = archive.getnames()
        assert names == [
            "cairn-prompts",
            "cairn-prompts/reason_execute-123",
            "cairn-prompts/reason_execute-123/graph.yaml",
        ]
        assert "tmp" not in names
        graph = archive.extractfile("cairn-prompts/reason_execute-123/graph.yaml")
        assert graph is not None
        assert graph.read() == b"facts:\n- id: f001\n"


@pytest.mark.parametrize("path", ["relative.txt", "/", "/tmp/../escape.txt"])
def test_text_file_archive_rejects_unsafe_paths(path: str) -> None:
    with pytest.raises(ValueError):
        ContainerManager._text_file_archive(path, "content")


def test_persistent_agent_workspace_is_isolated_by_project(tmp_path: Path) -> None:
    manager = object.__new__(ContainerManager)
    manager._persistence_local_root = tmp_path / "dispatcher-output"
    manager._persistence_host_root = tmp_path / "host-output"

    volumes = manager._workspace_volumes("p0001")

    workspace = tmp_path / "dispatcher-output" / "p0001" / "workspace"
    assert (workspace / "AGENTS.md").is_file()
    assert (tmp_path / "dispatcher-output" / "p0001" / "codex").is_dir()
    assert volumes[str(tmp_path / "host-output" / "p0001" / "workspace")]["bind"] == "/home/kali/workspace"
    assert volumes[str(tmp_path / "host-output" / "p0001" / "codex")]["bind"] == "/home/kali/.codex"
    with pytest.raises(ValueError):
        manager._workspace_volumes("../escape")


def test_existing_container_cannot_reuse_another_storage_root(tmp_path: Path) -> None:
    manager = object.__new__(ContainerManager)
    manager._persistence_local_root = tmp_path / "dispatcher-output"
    manager._persistence_host_root = tmp_path / "host-output"
    expected = manager._workspace_volumes("proj_001")
    mounts = [
        {"Type": "bind", "Destination": volume["bind"], "Source": source}
        for source, volume in expected.items()
    ]
    manager._require_container = lambda name: SimpleNamespace(attrs={"Mounts": mounts})
    manager._verify_workspace_mounts("cairn-dispatch-proj_001")
    mounts[0]["Source"] = str(tmp_path / "another-root")
    with pytest.raises(RuntimeError, match="different workspace"):
        manager._verify_workspace_mounts("cairn-dispatch-proj_001")



def test_authorized_local_directories_mount_read_only_and_update_instructions(tmp_path: Path) -> None:
    import json

    manager = object.__new__(ContainerManager)
    manager._persistence_local_root = tmp_path / "dispatcher-output"
    manager._persistence_host_root = tmp_path / "host-output"
    project = tmp_path / "dispatcher-output" / "p0002"
    project.mkdir(parents=True)
    first = tmp_path / "本机资料"
    first.mkdir()
    second = tmp_path / "notes"
    second.mkdir()
    (project / "authorized.json").write_text(
        json.dumps({"directories": [str(first), str(second)]}), encoding="utf-8"
    )

    volumes = manager._workspace_volumes("p0002")

    mounts = sorted(volume["bind"] for volume in volumes.values() if volume["mode"] == "ro")
    assert mounts == ["/home/kali/authorized/1-dir", "/home/kali/authorized/2-notes"]
    assert volumes[str(first)] == {"bind": "/home/kali/authorized/1-dir", "mode": "ro"}
    assert volumes[str(second)] == {"bind": "/home/kali/authorized/2-notes", "mode": "ro"}
    instructions = (project / "workspace" / "AGENTS.md").read_text(encoding="utf-8")
    assert "/home/kali/authorized/1-dir" in instructions
    assert instructions.count("cairn-desktop:authorized:start") == 1

    # Rebuilding with the same authorization keeps a single block.
    manager._workspace_volumes("p0002")
    assert (project / "workspace" / "AGENTS.md").read_text(encoding="utf-8") == instructions

    (project / "authorized.json").write_text(json.dumps({"directories": []}), encoding="utf-8")
    volumes = manager._workspace_volumes("p0002")
    assert all(volume["mode"] == "rw" for volume in volumes.values())
    assert "cairn-desktop:authorized:start" not in (project / "workspace" / "AGENTS.md").read_text(encoding="utf-8")


def test_authorized_dirs_note_is_prompted_to_workers(tmp_path: Path) -> None:
    from cairn.dispatcher.tasks.common import authorized_dirs_note

    manager = object.__new__(ContainerManager)
    manager._persistence_local_root = tmp_path / "dispatcher-output"
    manager._persistence_host_root = tmp_path / "host-output"
    project = tmp_path / "dispatcher-output" / "p0003"
    project.mkdir(parents=True)
    folder = tmp_path / "资料"
    folder.mkdir()
    (project / "authorized.json").write_text(
        '{"directories": ["' + str(folder).replace("\\", "\\\\") + '"]}', encoding="utf-8"
    )
    note = authorized_dirs_note(manager, "p0003")
    assert "本机授权文件目录" in note
    assert "/home/kali/authorized/1-dir" in note
    assert authorized_dirs_note(manager, "missing") == ""


def test_authorized_windows_directories_follow_docker_desktop_mount_root(tmp_path: Path) -> None:
    import json

    manager = object.__new__(ContainerManager)
    manager._persistence_local_root = tmp_path / "dispatcher-output"
    # Docker Desktop's Linux daemon reports Windows bind mounts below this root.
    manager._persistence_host_root = Path("/run/desktop/mnt/host/d/Project/Cairn/output")
    project = tmp_path / "dispatcher-output" / "p0004"
    project.mkdir(parents=True)
    (project / "authorized.json").write_text(
        json.dumps({"directories": ["E:\\资料\\notes", "F:/work/报告"]}), encoding="utf-8"
    )

    mounts = manager.authorized_directories("p0004")

    assert mounts == [
        ("/run/desktop/mnt/host/e/资料/notes", "/home/kali/authorized/1-notes"),
        ("/run/desktop/mnt/host/f/work/报告", "/home/kali/authorized/2-dir"),
    ]
    volumes = manager._workspace_volumes("p0004")
    assert volumes["/run/desktop/mnt/host/e/资料/notes"] == {
        "bind": "/home/kali/authorized/1-notes",
        "mode": "ro",
    }

    # A Windows-style daemon mount source keeps the original path format.
    manager._persistence_host_root = Path("D:/Project/Cairn/output")
    assert manager.authorized_directories("p0004")[0][0] == "E:\\资料\\notes"
