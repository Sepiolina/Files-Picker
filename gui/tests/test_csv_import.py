import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from picker_gui.engine import find_engine
from picker_gui.util import guess_separator


class CsvImportTests(unittest.TestCase):
    def test_guess_separator_for_single_column_quoted_csv(self):
        text = '"serial_no"\n"122412341"\n"123123J2@DD"\n'
        self.assertEqual(guess_separator("serials.csv", text), "comma")
        self.assertEqual(guess_separator("serials.CSV", "\n\n" + text), "comma")

    def test_guess_separator_for_delimited_and_text_files(self):
        self.assertEqual(guess_separator("list.csv", "a;b\n1;2\n"), "semicolon")
        self.assertEqual(guess_separator("list.csv", "a|b\n1|2\n"), "pipe")
        self.assertEqual(guess_separator("list.tsv", "a\tb\n1\t2\n"), "tab")
        self.assertEqual(guess_separator("list.txt", '"122412341"\n"123123J2@DD"\n'), "newline")

    def test_engine_inspects_quoted_single_column_csv_and_pasted_lines(self):
        engine = find_engine()
        if not engine:
            self.skipTest("engine binary not built")
        text = '"serial_no"\n"122412341"\n"123123J2@DD"\n'
        for sep in ("comma", "newline"):
            for header, expected in ((False, 3), (True, 2)):
                with self.subTest(sep=sep, header=header):
                    job = {
                        "list": {"text": text, "separator": sep, "csvQuotes": True, "header": header, "trim": True},
                        "match": {"caseSensitive": False, "duplicates": "first"},
                    }
                    proc = subprocess.run(
                        [engine, "inspect"],
                        input=json.dumps(job) + "\n",
                        capture_output=True,
                        text=True,
                        timeout=15,
                        check=True,
                    )
                    events = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
                    list_ev = next(ev for ev in events if ev["type"] == "list")
                    self.assertEqual(list_ev["entries"], expected)
                    self.assertEqual(list_ev["unique"], expected)

    def test_engine_scan_matches_files_from_quoted_single_column_csv(self):
        engine = find_engine()
        if not engine:
            self.skipTest("engine binary not built")
        text = '"serial_no"\n"122412341"\n"123123J2@DD"\n'
        with tempfile.TemporaryDirectory() as d:
            for name in ("122412341.pdf", "doc_123123J2@DD.jpg", "unrelated.txt"):
                (Path(d) / name).write_bytes(b"x")
            for sep in ("comma", "newline"):
                with self.subTest(sep=sep):
                    job = {
                        "source": d,
                        "list": {"text": text, "separator": sep, "csvQuotes": True, "header": True, "trim": True},
                        "match": {"mode": "whole", "target": "stem", "caseSensitive": False},
                    }
                    proc = subprocess.run(
                        [engine, "scan"],
                        input=json.dumps(job) + "\n",
                        capture_output=True,
                        text=True,
                        timeout=15,
                        check=True,
                    )
                    events = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
                    preview = next(ev for ev in events if ev["type"] == "preview")
                    self.assertEqual(preview["matched"], 2)
                    self.assertEqual(preview["notFound"], 0)
                    matched_files = sorted(f["path"] for f in preview["files"])
                    self.assertEqual(matched_files, ["122412341.pdf", "doc_123123J2@DD.jpg"])


if __name__ == "__main__":
    unittest.main()
