"""Save the complete file list produced by a completed Run scan."""

import csv
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from xlsxwriter import Workbook
from xlsxwriter.exceptions import XlsxWriterException


PATH_HEADERS = {"name": "file_name", "relative": "relative_path", "full": "full_path"}
DETAIL_HEADERS = ["size_bytes", "matched_names", "assigned_to"]
EXCEL_DATA_ROWS = 1_048_575

# With overlapping matches enabled, a scan can exceed csv's default 128 KiB field limit.
# Keep the limit representable as a C long on Windows as well as macOS/Linux.
csv.field_size_limit(max(csv.field_size_limit(), 2**31 - 1))


def export_file_list(source_csv, destination, file_format, path_style, scan_root):
    if file_format not in ("xlsx", "csv", "txt"):
        raise ValueError(f"Unsupported file list format: {file_format}")
    if path_style not in PATH_HEADERS:
        raise ValueError(f"Unsupported file list path style: {path_style}")

    destination = Path(destination)
    headers = [PATH_HEADERS[path_style], *DETAIL_HEADERS]
    with TemporaryDirectory(dir=destination.parent, prefix=".file-picker-") as directory:
        staging = Path(directory) / destination.name
        with open(source_csv, encoding="utf-8-sig", errors="surrogateescape", newline="") as source:
            reader = csv.reader(source)
            if next(reader, None) != [PATH_HEADERS["relative"], *DETAIL_HEADERS]:
                raise ValueError("The scan file list has an invalid header.")
            rows = _rows(reader, path_style, os.path.abspath(scan_root))
            if file_format == "xlsx":
                _write_workbook(staging, headers, rows)
            else:
                encoding = "utf-8-sig" if file_format == "csv" else "utf-8"
                with staging.open("w", encoding=encoding, errors="surrogateescape", newline="") as output:
                    if file_format == "csv":
                        writer = csv.writer(output)
                        writer.writerow(headers)
                        writer.writerows(rows)
                    else:
                        for path, *_ in rows:
                            output.write(path.replace("\r", r"\r").replace("\n", r"\n") + "\n")
        os.replace(staging, destination)


def _rows(reader, path_style, root):
    for relative, size, matched, assigned in reader:
        path = relative
        if path_style == "name":
            path = relative.rsplit("/", 1)[-1]
        elif path_style == "full":
            path = os.path.join(root, relative.replace("/", os.sep))
        yield path, size, matched, assigned


def _write_workbook(staging, headers, rows):
    try:
        with Workbook(str(staging), {"constant_memory": True, "tmpdir": str(staging.parent),
                                     "use_zip64": True}) as workbook:
            for index, (path, size, matched, assigned) in enumerate(rows):
                sheet, offset = divmod(index, EXCEL_DATA_ROWS)
                if offset == 0:
                    worksheet = workbook.add_worksheet("Files" if sheet == 0 else f"Files {sheet + 1}")
                    worksheet.write_row(0, 0, headers)
                row = offset + 1
                for column, value in ((0, path), (2, matched), (3, assigned)):
                    # Workbook strings must be Unicode. Replace any undecodable filename bytes.
                    value = value.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
                    if worksheet.write_string(row, column, value) != 0:
                        raise ValueError("A file list field exceeds Excel's 32,767-character cell limit.")
                if len(size) <= 15:
                    worksheet.write_number(row, 1, int(size))
                else:
                    worksheet.write_string(row, 1, size)
            if not workbook.worksheets():
                workbook.add_worksheet("Files").write_row(0, 0, headers)
    except XlsxWriterException as e:
        raise OSError(str(e)) from e
