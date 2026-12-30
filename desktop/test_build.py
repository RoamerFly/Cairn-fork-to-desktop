"""Packaging metadata and portable-archive checks without running PyInstaller."""

import hashlib
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import build
import core


class PackagingTests(unittest.TestCase):
    def test_version_is_single_source_and_matches_exe_metadata(self):
        self.assertRegex(build.version(), r"^\d+\.\d+\.\d+$")
        self.assertEqual(build.verify_version_resources(), build.version())
        self.assertEqual(core.app_version(), build.version())

    def test_portable_archive_skips_caches_and_checksums_match(self):
        with tempfile.TemporaryDirectory() as root:
            dist = Path(root)
            (dist / "CairnDesktop.exe").write_bytes(b"exe")
            (dist / "capture_run.py").write_text("print('x')", encoding="utf-8")
            python = dist / "python"
            (python / "Lib" / "site-packages").mkdir(parents=True)
            (python / "python.exe").write_bytes(b"python")
            (python / "Lib" / "site-packages" / "module.py").write_text("x = 1", encoding="utf-8")
            (python / "__pycache__").mkdir()
            (python / "__pycache__" / "skip.pyc").write_bytes(b"pyc")
            (python / ".lock").write_text("", encoding="utf-8")
            archive = build.build_portable(dist, "9.9.9")
            self.assertEqual(archive.name, "CairnDesktop-9.9.9-便携版.zip")
            with ZipFile(archive) as package:
                names = set(package.namelist())
                self.assertIn("CairnDesktop.exe", names)
                self.assertIn("capture_run.py", names)
                self.assertIn("python/python.exe", names)
                self.assertIn("python/Lib/site-packages/module.py", names)
                self.assertFalse(any("__pycache__" in name or name.endswith((".pyc", ".lock")) for name in names))
                self.assertIsNone(package.testzip())
            checksums = build.write_checksums(dist, ["CairnDesktop.exe", archive.name])
            lines = checksums.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 2)
            digest, name = lines[0].split("  ", 1)
            self.assertEqual(digest, hashlib.sha256((dist / "CairnDesktop.exe").read_bytes()).hexdigest())
            self.assertTrue(any(line.endswith("  " + archive.name) for line in lines[1:]))

    def test_stale_portables_and_pyinstaller_intermediates_are_cleaned(self):
        with tempfile.TemporaryDirectory() as root:
            dist = Path(root) / "dist"
            build_dir = Path(root) / "build"
            dist.mkdir()
            build_dir.mkdir()
            (dist / "CairnDesktop-0.9.0-便携版.zip").write_bytes(b"old")
            (dist / "CairnDesktop-1.0.0-便携版.zip").write_bytes(b"new")
            (dist / "CairnDesktop.exe").write_bytes(b"exe")
            removed = build.remove_stale_portables(dist, "CairnDesktop-1.0.0-便携版.zip")
            self.assertEqual(removed, ["CairnDesktop-0.9.0-便携版.zip"])
            self.assertTrue((dist / "CairnDesktop-1.0.0-便携版.zip").exists())
            work = build_dir / "pyinstaller" / "sub"
            work.mkdir(parents=True)
            (build_dir / "CairnDesktop.spec").write_text("x", encoding="utf-8")
            self.assertEqual(sorted(build.clean_build_work(build_dir)), ["CairnDesktop.spec", "pyinstaller"])
            self.assertEqual(build.clean_build_work(build_dir), [])

    def test_portable_archive_requires_python_runtime(self):
        with tempfile.TemporaryDirectory() as root:
            dist = Path(root)
            (dist / "CairnDesktop.exe").write_bytes(b"exe")
            with self.assertRaises(SystemExit) as error:
                build.build_portable(dist, "9.9.9")
            self.assertIn("便携运行时缺失", str(error.exception))


if __name__ == "__main__":
    unittest.main()
