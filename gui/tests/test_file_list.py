import csv
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree
from zipfile import ZipFile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from picker_gui.file_list import export_file_list


class FileListTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.scan_root = self.directory / "Scanned folder"
        self.source = self.directory / "source.csv"
        self.rows = [
            ("nested/=SUM(1,2) café.txt", "17", "=match", "=assigned"),
            ("nested/deep/report.txt", "200", "report", "report"),
        ]
        with self.source.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["relative_path", "size_bytes", "matched_names", "assigned_to"])
            writer.writerows(self.rows)

    def test_all_formats_and_path_styles(self):
        for style, column in (("name", "file_name"), ("relative", "relative_path"), ("full", "full_path")):
            expected = [r[0] for r in self.rows]
            if style == "name":
                expected = [p.rsplit("/", 1)[-1] for p in expected]
            elif style == "full":
                expected = [str(self.scan_root / p) for p in expected]

            for ext in ("xlsx", "csv", "txt"):
                with self.subTest(style=style, ext=ext):
                    output = self.directory / f"matches.{ext}"
                    export_file_list(self.source, output, ext, style, self.scan_root)
                    if ext == "txt":
                        self.assertEqual(output.read_text(encoding="utf-8").splitlines(), expected)
                        continue
                    if ext == "csv":
                        with output.open(newline="", encoding="utf-8-sig") as f:
                            rows = list(csv.reader(f))
                    else:
                        rows = self.excel_rows(output, 1)
                    self.assertEqual(rows[0], [column, "size_bytes", "matched_names", "assigned_to"])
                    self.assertEqual(rows[1:], [[p, *r[1:]] for p, r in zip(expected, self.rows)])

    def test_excel_continues_on_a_new_sheet_when_a_sheet_is_full(self):
        output = self.directory / "matches.xlsx"
        with patch("picker_gui.file_list.EXCEL_DATA_ROWS", 1):
            export_file_list(self.source, output, "xlsx", "relative", self.scan_root)
        for sheet, row in enumerate(self.rows, 1):
            self.assertEqual(self.excel_rows(output, sheet)[1], list(row))

    def test_failed_write_keeps_existing_destination(self):
        with self.source.open("a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(["malformed row"])
        output = self.directory / "matches.csv"
        output.write_bytes(b"previous contents")
        with self.assertRaises(ValueError):
            export_file_list(self.source, output, "csv", "relative", self.scan_root)
        self.assertEqual(output.read_bytes(), b"previous contents")
        self.assertEqual(sorted(p.name for p in self.directory.iterdir()), ["matches.csv", "source.csv"])

    def test_large_match_field_passes_through_csv_and_txt(self):
        large_field = " | ".join(f"match{i:06}" for i in range(12_000))
        with self.source.open("a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(["large.txt", "0", large_field, "first"])

        csv_output = self.directory / "matches.csv"
        export_file_list(self.source, csv_output, "csv", "relative", self.scan_root)
        with csv_output.open(newline="", encoding="utf-8-sig") as f:
            self.assertEqual(list(csv.reader(f))[-1], ["large.txt", "0", large_field, "first"])

        txt_output = self.directory / "matches.txt"
        export_file_list(self.source, txt_output, "txt", "relative", self.scan_root)
        self.assertEqual(txt_output.read_text(encoding="utf-8").splitlines()[-1], "large.txt")

        excel_output = self.directory / "matches.xlsx"
        with self.assertRaisesRegex(ValueError, "32,767-character cell limit"):
            export_file_list(self.source, excel_output, "xlsx", "relative", self.scan_root)
        self.assertFalse(excel_output.exists())

    def excel_rows(self, path, sheet):
        ns = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        with ZipFile(path) as archive:
            xml = ElementTree.fromstring(archive.read(f"xl/worksheets/sheet{sheet}.xml"))
        self.assertIsNone(xml.find(".//x:f", ns), "A user-supplied field was emitted as an Excel formula")
        return [[cell.findtext("x:is/x:t", cell.findtext("x:v", namespaces=ns), ns) for cell in row]
                for row in xml.findall("x:sheetData/x:row", ns)]
