from __future__ import annotations

import stat
import tempfile
import unittest
import zipfile
from pathlib import Path

from application.sleep_study_input import prepare_sleep_study_input


class SleepStudyInputTests(unittest.TestCase):
    def test_html_is_used_directly(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "report.html"
            source.write_text("test", encoding="utf-8")
            self.assertEqual(prepare_sleep_study_input(source, root / "extract"), source)
            self.assertFalse((root / "extract").exists())

    def test_zip_selects_named_report_and_preserves_driver_files(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "report.zip"
            with zipfile.ZipFile(source, "w") as archive:
                archive.writestr("capture/other.html", "other")
                archive.writestr("capture/sleep-study.html", "report")
                archive.writestr("capture/logs/test.log", "log")
            report = prepare_sleep_study_input(source, root / "extract")
            self.assertEqual(report.read_text(), "report")
            self.assertTrue((report.parent / "logs" / "test.log").is_file())

    def test_ambiguous_html_is_rejected(self) -> None:
        for filenames in (["one.html", "two.html"], ["sleepstudy.html", "sleep-study.html"]):
            with self.subTest(filenames=filenames), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                source = root / "report.zip"
                with zipfile.ZipFile(source, "w") as archive:
                    for filename in filenames:
                        archive.writestr(filename, "report")
                with self.assertRaisesRegex(ValueError, "uniquely identifiable"):
                    prepare_sleep_study_input(source, root / "extract")
                self.assertFalse((root / "extract").exists())

    def test_unsafe_paths_and_symlinks_are_rejected(self) -> None:
        for name in ("../escape.txt", "C:/escape.txt", "folder\\..\\escape.txt", "link"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                source = root / "report.zip"
                with zipfile.ZipFile(source, "w") as archive:
                    archive.writestr("report.html", "report")
                    entry = zipfile.ZipInfo(name)
                    if name == "link":
                        entry.create_system = 3
                        entry.external_attr = (stat.S_IFLNK | 0o777) << 16
                    archive.writestr(entry, "unsafe")
                with self.assertRaisesRegex(ValueError, "unsafe"):
                    prepare_sleep_study_input(source, root / "extract")
                self.assertFalse((root / "extract").exists())


if __name__ == "__main__":
    unittest.main()
