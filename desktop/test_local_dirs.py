"""Validation checks for user-authorized local directories."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import local_dirs


@unittest.skipUnless(os.name == "nt", "Windows drive validation")
class LocalDirectoryTests(unittest.TestCase):
    def test_normalizes_deduplicates_and_bounds_directories(self):
        with TemporaryDirectory() as root:
            first = Path(root) / "资料"
            second = Path(root) / "notes"
            first.mkdir(); second.mkdir()
            result = local_dirs.normalize_directories([str(first), str(second), str(first).upper()])
            self.assertEqual(len(result), 2)
            self.assertEqual(local_dirs.normalize_directories(None), [])
            self.assertIn("/home/kali/authorized/1-", local_dirs.container_path(1, str(first)))
            with self.assertRaises(ValueError):
                local_dirs.normalize_directories([str(Path(root) / "missing")])
            file = Path(root) / "file.txt"
            file.write_text("x", encoding="utf-8")
            with self.assertRaises(ValueError):
                local_dirs.normalize_directories([str(file)])
            with self.assertRaises(ValueError):
                local_dirs.normalize_directories("D://data")
            with self.assertRaises(ValueError):
                local_dirs.normalize_directories(["{}\\x".format(root[:2])])
            many = []
            for index in range(17):
                extra = Path(root) / f"dir{index}"
                extra.mkdir()
                many.append(str(extra))
            with self.assertRaises(ValueError):
                local_dirs.normalize_directories(many)

    def test_reads_and_writes_project_sidecar(self):
        with TemporaryDirectory() as root:
            os.environ["CAIRN_DESKTOP_STORAGE_ROOT"] = root
            try:
                folder = Path(root) / "docs"
                folder.mkdir()
                self.assertEqual(local_dirs.read_authorized("p1"), [])
                self.assertEqual(local_dirs.write_authorized("p1", [str(folder)]), [str(folder)])
                described = local_dirs.describe("p1")
                self.assertEqual(described["directories"][0]["path"], str(folder))
                self.assertTrue(described["directories"][0]["exists"])
                self.assertEqual(local_dirs.read_authorized("p1"), [str(folder)])
                folder.rmdir()
                self.assertFalse(local_dirs.describe("p1")["directories"][0]["exists"])
                self.assertEqual(local_dirs.read_authorized("p1"), [str(folder)])
                with self.assertRaises(ValueError):
                    local_dirs.authorized_path("../escape")
            finally:
                os.environ.pop("CAIRN_DESKTOP_STORAGE_ROOT", None)


if __name__ == "__main__":
    unittest.main()
