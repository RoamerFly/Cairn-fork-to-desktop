"""Portable runtime updates are complete or leave the old runtime intact."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from zipfile import ZipFile

from core import ensure_runtime, find_docker_desktop, load_saved_settings


class DockerDesktopLocationTests(unittest.TestCase):
    def test_custom_install_location_from_registry(self):
        with tempfile.TemporaryDirectory() as root:
            executable = Path(root) / "Docker Desktop.exe"
            executable.touch()
            registry_key = MagicMock()
            registry_key.__enter__.return_value = registry_key
            with patch("core.sys.platform", "win32"), \
                 patch("winreg.OpenKey", return_value=registry_key), \
                 patch("winreg.QueryValueEx", return_value=(root, 1)):
                self.assertEqual(find_docker_desktop(), executable)

    def test_docker_cli_sibling_fallback(self):
        with tempfile.TemporaryDirectory() as root:
            install = Path(root)
            executable = install / "Docker Desktop.exe"
            executable.touch()
            cli = install / "resources" / "bin" / "docker.exe"
            cli.parent.mkdir(parents=True)
            cli.touch()
            with patch("core.sys.platform", "win32"), \
                 patch("winreg.OpenKey", side_effect=FileNotFoundError), \
                 patch("core.shutil.which", return_value=str(cli)):
                self.assertEqual(find_docker_desktop(), executable)


class SavedSettingsTests(unittest.TestCase):
    def test_damaged_fields_fall_back_without_crashing_startup(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "dispatch.yaml"
            path.write_text('OPENAI_API_KEY: "sk-valid"\nCODEX_MODEL: deepseek-unknown\nruntime: [\n',
                            encoding="utf-8")
            self.assertEqual(load_saved_settings(path), ("sk-valid", "deepseek-flash"))
            path.write_text('OPENAI_API_KEY: not-json\nCODEX_MODEL: "deepseek-v4-pro"\n', encoding="utf-8")
            self.assertEqual(load_saved_settings(path), ("", "deepseek-v4-pro"))
            path.write_bytes(b"\xff\xfe\x00broken")
            self.assertEqual(load_saved_settings(path), ("", "deepseek-flash"))
            self.assertEqual(load_saved_settings(Path(root) / "missing.yaml"), ("", "deepseek-flash"))


class RuntimeUpdateTests(unittest.TestCase):
    def test_upgrade_replaces_tree_and_removes_obsolete_files(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            payload = folder / "payload.zip"
            runtime = folder / "app"
            with ZipFile(payload, "w") as archive:
                archive.writestr("old.txt", "v1")
            ensure_runtime(payload, runtime)
            with ZipFile(payload, "w") as archive:
                archive.writestr("new.txt", "v2")
            ensure_runtime(payload, runtime)
            self.assertFalse((runtime / "old.txt").exists())
            self.assertEqual((runtime / "new.txt").read_text(), "v2")
            self.assertEqual(list(folder.glob(".app.*")), [])

    def test_damaged_stamp_re_extracts_cleanly(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            payload = folder / "payload.zip"
            runtime = folder / "app"
            with ZipFile(payload, "w") as archive:
                archive.writestr("a.txt", "v1")
            ensure_runtime(payload, runtime)
            (runtime / ".payload-sha256").write_bytes("非ASCII".encode("utf-8"))
            ensure_runtime(payload, runtime)
            self.assertEqual((runtime / "a.txt").read_text(), "v1")
            self.assertEqual(list(folder.glob(".app.*")), [])

    def test_bad_archive_preserves_existing_runtime(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            runtime = folder / "app"
            runtime.mkdir()
            (runtime / "safe.txt").write_text("keep")
            payload = folder / "payload.zip"
            with ZipFile(payload, "w") as archive:
                archive.writestr("../escape.txt", "bad")
            with self.assertRaises(ValueError):
                ensure_runtime(payload, runtime)
            self.assertEqual((runtime / "safe.txt").read_text(), "keep")
            self.assertFalse((folder / "escape.txt").exists())
            self.assertEqual(list(folder.glob(".app.*")), [])

    def test_failed_swap_restores_old_runtime(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            runtime = folder / "app"
            runtime.mkdir()
            (runtime / "safe.txt").write_text("old")
            payload = folder / "payload.zip"
            with ZipFile(payload, "w") as archive:
                archive.writestr("new.txt", "new")
            original_replace = Path.replace
            def fail_stage(path, target):
                if ".stage-" in path.name:
                    raise OSError("simulated swap failure")
                return original_replace(path, target)
            with patch.object(Path, "replace", fail_stage):
                with self.assertRaisesRegex(OSError, "simulated swap failure"):
                    ensure_runtime(payload, runtime)
            self.assertEqual((runtime / "safe.txt").read_text(), "old")
            self.assertFalse((runtime / "new.txt").exists())
            self.assertEqual(list(folder.glob(".app.*")), [])
