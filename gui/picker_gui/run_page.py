"""
The Run page: form on the left, results on the right, actions at the bottom.

The action bar always says what the primary button will do
("4 names → matched_files.zip") and the button is named after the action
("Export zip", "Copy to folder").

Shortcuts:  Ctrl+Enter = Export · Ctrl+P = Preview · Esc = Cancel
"""

import os
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QTemporaryDir, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QBoxLayout, QDialog, QDialogButtonBox, QFileDialog, QFrame, QMessageBox, QScrollArea,
                               QSplitter, QVBoxLayout, QWidget)

from . import options as O
from .engine import EngineProcess
from .file_list import export_file_list
from .form_panel import FormPanel, combo, form_layout, set_combo
from .jobs import Worker
from .results_panel import ResultsPanel
from .util import fmt_duration, fmt_int, open_file, reveal
from .widgets import ElidedLabel, button, hbox, label


FILE_LIST_FORMATS = {"xlsx": "Excel workbook", "csv": "CSV", "txt": "Plain text"}
FILE_LIST_PATHS = [("name", "Filename only"), ("relative", "Relative path"), ("full", "Full path")]


@dataclass(frozen=True)
class ScannedFileList:
    directory: QTemporaryDir  # keep the scan's temporary CSV alive
    path: str
    source: str
    count: int


class FileListExportDialog(QDialog):
    def __init__(self, file_list, parent):
        super().__init__(parent)
        self.setWindowTitle("Export file list")
        self.setMinimumWidth(400)
        self.file_format = combo([(ext, f"{name} (.{ext})") for ext, name in FILE_LIST_FORMATS.items()])
        set_combo(self.file_format, "csv")
        self.path_style = combo(FILE_LIST_PATHS)
        set_combo(self.path_style, "relative")

        fields = QWidget()
        form = form_layout(fields)
        for title, field in (("Format", self.file_format), ("Path style", self.path_style)):
            heading = label(title, "FieldLabel")
            heading.setBuddy(field)
            field.setAccessibleName(title)
            form.addRow(heading, field)

        count = fmt_int(file_list.count)
        source = ElidedLabel(file_list.source, Qt.ElideMiddle, "Hint")
        source.setTextFormat(Qt.PlainText)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        save_as = buttons.addButton("Save as…", QDialogButtonBox.AcceptRole)
        save_as.setObjectName("Primary")
        save_as.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        files = "file" if file_list.count == 1 else "files"
        layout.addWidget(label(f"{count} matching {files} from the last preview", "SectionTitle"))
        layout.addWidget(source)
        layout.addWidget(fields)
        layout.addWidget(buttons)


class RunPage(QWidget):
    run_recorded = Signal(dict, str, dict)  # job, status, summary -> saved to history
    settings_changed = Signal()
    file_list_finished = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Page")
        self.engine = EngineProcess(self)
        self.engine.event.connect(self._on_event)
        self.engine.finished.connect(self._on_finished)
        self._command = self._job = self._preview = self._final = None
        self._pending_file_list_dir = None
        self._file_list = None
        self._file_list_worker = None
        self._file_list_succeeded = False
        self._sidebar_target = None
        self._compact_sidebar = None

        # Left: scrollable form + sticky action bar
        self.form = FormPanel()
        self.form.changed.connect(self.settings_changed)
        self.form.changed.connect(self._refresh_context)
        self.form.stats_changed.connect(self._refresh_context)
        scroll = QScrollArea()
        scroll.setObjectName("Scroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(self.form)

        # Action bar: what will happen (left) · Preview · Export (primary, largest)
        self.context_title = label("", "SectionTitle")
        self.context = ElidedLabel("", Qt.ElideRight, "Hint")
        self._action_context = QBoxLayout(QBoxLayout.TopToBottom)
        self._action_context.addWidget(self.context_title)
        self._action_context.addWidget(self.context)
        self.preview_btn = button("Preview", "eye", tooltip="See what matches — nothing is copied  (Ctrl+P)")
        self.export_btn = button("Export", "download", "Primary",
                                 tooltip="Find and export the matching files  (Ctrl+Enter)")
        for b in (self.preview_btn, self.export_btn):
            b.setProperty("large", True)
        self.preview_btn.clicked.connect(lambda: self.start("scan"))
        self.export_btn.clicked.connect(lambda: self.start("export"))
        bar = QFrame()
        bar.setObjectName("ActionBar")
        self._action_buttons = hbox(self.preview_btn, self.export_btn, spacing=10)
        self._action_layout = QBoxLayout(QBoxLayout.LeftToRight, bar)
        self._action_layout.addLayout(self._action_context, 1)
        self._action_layout.addLayout(self._action_buttons)

        left = QWidget()
        left.setObjectName("Sidebar")
        left.setAttribute(Qt.WA_StyledBackground, True)
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(0)
        ll.addWidget(scroll, 1)
        ll.addWidget(bar)
        left.setMinimumWidth(320)

        # Right: results
        self.results = ResultsPanel()
        self.results.setMinimumWidth(392)
        self.results.cancel_btn.clicked.connect(self.cancel)
        self.results.file_list_btn.clicked.connect(self._export_file_list)

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setHandleWidth(1)
        self.splitter.addWidget(left)
        self.splitter.addWidget(self.results)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([480, 800])
        self.splitter.setChildrenCollapsible(False)
        self.splitter.splitterMoved.connect(self._layout_sidebar)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.splitter)

        QShortcut(QKeySequence("Ctrl+Return"), self, lambda: self.start("export"))
        QShortcut(QKeySequence("Ctrl+Enter"), self, lambda: self.start("export"))
        QShortcut(QKeySequence("Ctrl+P"), self, lambda: self.start("scan"))
        QShortcut(QKeySequence("Esc"), self, self.cancel)
        self._refresh_context()
        self._layout_sidebar()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = event.size().width()
        target = 322 if width < 780 else 350 if width < 930 else 390 if width < 1100 else 480
        if target != self._sidebar_target:
            self._sidebar_target = target
            self.splitter.setSizes([target, width - target])
        self._layout_sidebar()

    def _layout_sidebar(self, *_):
        compact = self.splitter.widget(0).width() < 435
        if compact == self._compact_sidebar:
            return
        self._compact_sidebar = compact
        self.form.set_compact(compact)
        self._action_layout.setDirection(QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight)
        self._action_layout.setContentsMargins(*((12, 8, 12, 8) if compact else (20, 14, 20, 14)))
        self._action_layout.setSpacing(6 if compact else 18)
        self._action_layout.setStretch(0, 0 if compact else 1)
        self._action_context.setSpacing(8 if compact else 1)
        self._action_context.setDirection(QBoxLayout.LeftToRight if compact else QBoxLayout.TopToBottom)
        self._action_context.setStretch(1, 1 if compact else 0)
        self.export_btn.setMinimumWidth(0 if compact else 150)
        for i in range(2):
            self._action_buttons.setStretch(i, 1 if compact else 0)

    # ---- public -------------------------------------------------------------------

    def job(self):
        return self.form.job()

    def set_job(self, job):
        self.form.set_job(job)

    def is_running(self):
        return self.engine.is_running()

    def is_saving_file_list(self):
        return self._file_list_worker is not None

    def start(self, command):
        if self.is_running() or self.is_saving_file_list():
            return
        if not self._validate(command, self.form.job()):
            return
        job = self.form.job()  # re-read: _validate may have asked for the output path
        file_list_dir = QTemporaryDir() if command == "scan" else None
        if command == "scan":
            job["source"] = os.path.abspath(job["source"])
        if file_list_dir is not None and file_list_dir.isValid():
            job["fileListPath"] = file_list_dir.filePath("matched_files.csv")
        try:
            self.engine.start(command, job)
        except FileNotFoundError as e:
            self.results.banner.show_message("danger", "The search engine isn't built yet", str(e))
            return
        self._command, self._job, self._preview, self._final = command, job, None, None
        self._pending_file_list_dir = file_list_dir
        self._set_busy(True)
        self.results.begin(command)

    def cancel(self):
        if self.is_running():
            self.results.status.setText("Cancelling…")
            self.results.cancel_btn.setEnabled(False)
            self.engine.cancel()

    # ---- context: action bar + checklist ------------------------------------------

    def _refresh_context(self):
        o = self.form.output_settings()
        n = self.form.unique_count
        if not self.form.has_source():
            title, text = "Not ready yet", "Choose a folder first"
        elif not n:
            title, text = "Almost ready", "Add the names to find"
        else:
            names = f"{fmt_int(n)} {'name' if n == 1 else 'names'}"
            title = "Ready"
            text = f"{names} → {Path(o['path']).name if o['path'] else 'you pick where to save'}"
        self.context_title.setText(title)
        self.context.setText(text)
        self.export_btn.setText(O.EXPORT_VERB[o["type"]])
        self.results.set_checklist(self.form.has_source(), n > 0)

    def _set_busy(self, busy):
        self.form.set_enabled(not busy)
        self.preview_btn.setEnabled(not busy)
        self.export_btn.setEnabled(not busy)

    # ---- validation: catch problems before starting, with a clear next step --------

    def _validate(self, command, job):
        def problem(title, body):
            self.results.banner.show_message("warn", title, body)
            return False

        if not job["source"]:
            self.form.source.edit.setFocus()
            return problem("Choose a folder to search", "Use Browse…, paste a path, or drop a folder onto the field.")
        if not Path(job["source"]).is_dir():
            return problem("That folder doesn't exist", job["source"])
        if not job["list"]["text"].strip():
            self.form.list_edit.setFocus()
            return problem("Add the names to find", "Paste them one per line, or import a .txt / .csv file.")
        if command == "scan":
            return True

        out = job["output"]
        if not out["path"]:
            if not self.form.out_path.browse():  # ask right away instead of showing an error
                return False
            out["path"] = self.form.out_path.text()
        if out["type"] == "folder":
            if os.path.abspath(out["path"]) == os.path.abspath(job["source"]):
                return problem("Pick a different output folder", "It can't be the folder being searched.")
        else:
            parent = Path(out["path"]).parent
            if not parent.is_dir():
                return problem("The output folder doesn't exist", str(parent))
            if Path(out["path"]).exists():
                answer = QMessageBox.question(self, "Replace file?",
                                              f"“{Path(out['path']).name}” already exists.\nDo you want to replace it?",
                                              QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
                if answer != QMessageBox.Yes:
                    return False
        return True

    # ---- engine events ----------------------------------------------------------------

    def _on_event(self, ev):
        kind = ev["type"]
        if kind == "progress":
            self.results.on_progress(ev)
        elif kind == "preview":
            self._preview = ev
            self.results.on_preview(ev)
        elif kind in ("done", "error", "cancelled"):
            self._final = ev

    def _on_finished(self):
        self.results.end()
        self._set_busy(False)
        ev = self._final or {"type": "error", "message": "The engine stopped unexpectedly."}
        self._show_outcome(ev)
        self._pending_file_list_dir = None
        self.results.file_list_btn.setVisible(self._file_list is not None)
        if self._command == "export":
            status = {"done": "done", "cancelled": "cancelled"}.get(ev["type"], "error")
            self.run_recorded.emit(self._job, status, self._summary(ev))

    def _show_outcome(self, ev):
        """The banner says what happened and what to do next; the tiles hold the numbers."""
        b = self.results.banner
        if ev["type"] == "cancelled":
            b.show_message("warn", "Stopped", "Nothing was left half-written.")
            return
        if ev["type"] == "error":
            b.show_message("danger", "Couldn't finish", ev["message"])
            return

        warnings = ev.get("warnings") or []
        skipped = (f"{len(warnings)} file(s) couldn't be read and were skipped — see the report."
                   if warnings else "")
        took = fmt_duration(ev.get("elapsedMs"))
        p = self._preview or {}

        if self._command == "scan":
            self._file_list = None
            if not p.get("matched"):
                b.show_message("warn", "No files match",
                               "Try “Anywhere” matching, check “Compare with”, or choose another folder.")
            else:
                nf = p.get("notFound", 0)
                missing = f" {fmt_int(nf)} {'name' if nf == 1 else 'names'} found nothing." if nf else ""
                list_path = self._job.get("fileListPath")
                if list_path and list_path in (ev.get("reports") or []):
                    self._file_list = ScannedFileList(self._pending_file_list_dir, list_path, self._job["source"], p["matched"])
                else:
                    detail = ev.get("fileListError")
                    skipped += f" Could not prepare the file list. {detail or ''}"
                b.show_message(None, "Preview ready",
                               f"Searched in {took}.{missing} {skipped}".strip(),
                               [(self.export_btn.text(), lambda: self.start("export"))])
            return

        if not ev.get("exported"):
            b.show_message("warn", "No files match — nothing was exported", skipped)
            return
        actions = [("Show in folder", lambda p=ev["output"]: reveal(p))]
        reports = ev.get("reports") or []
        if reports:
            actions.append(("Open report", lambda p=reports[-1]: open_file(p)))
        b.show_message("warn" if warnings else "success",
                       "Export complete" + (" with skipped files" if warnings else ""),
                       f"{Path(ev['output']).name}  ·  in {Path(ev['output']).parent}  ·  {took}  {skipped}".strip(),
                       actions)

    def _export_file_list(self):
        file_list = self._file_list
        if file_list is None or self.is_running() or self.is_saving_file_list():
            return
        options = FileListExportDialog(file_list, self)
        if not options.exec():
            options.deleteLater()
            return
        file_format = options.file_format.currentData()
        path_style = options.path_style.currentData()
        options.deleteLater()
        dialog = QFileDialog(self, "Save matched file list", "", f"{FILE_LIST_FORMATS[file_format]} (*.{file_format})")
        dialog.setAcceptMode(QFileDialog.AcceptSave)
        dialog.setDefaultSuffix(file_format)
        dialog.selectFile(f"matched_files.{file_format}")
        if not dialog.exec():
            dialog.deleteLater()
            return
        path = dialog.selectedFiles()[0]
        dialog.deleteLater()
        if not path.lower().endswith(f".{file_format}"):
            self.results.banner.show_message("warn", "Check the file extension", f"Choose a .{file_format} file to save this list.")
            return

        def save(_cancel, _progress):
            export_file_list(file_list.path, path, file_format, path_style, file_list.source)
            return path

        self._file_list_worker = Worker(save, self)
        self._file_list_worker.done.connect(self._on_file_list_saved)
        self._file_list_worker.failed.connect(self._on_file_list_failed)
        self._file_list_worker.finished.connect(self._on_file_list_finished)
        self._set_file_list_busy(True)
        self._file_list_worker.start()

    def _set_file_list_busy(self, busy):
        self._set_busy(busy)
        self.results.file_list_btn.setEnabled(not busy)
        self.results.file_list_btn.setText("Saving file list…" if busy else "Export file list")
        if busy:
            self.results.banner.hide()

    def _on_file_list_saved(self, path):
        self._file_list_succeeded = True
        self.results.banner.show_message("success", "File list exported", path, [("Open", lambda: open_file(path))])

    def _on_file_list_failed(self, message):
        self.results.banner.show_message("danger", "Could not save the file list", message)

    def _on_file_list_finished(self):
        succeeded = self._file_list_succeeded
        self._file_list_succeeded = False
        self._file_list_worker.deleteLater()
        self._file_list_worker = None
        self._set_file_list_busy(False)
        self.file_list_finished.emit(succeeded)

    def _summary(self, ev):
        p = self._preview or {}
        return {
            "names": len(p.get("names", [])),
            "matched": p.get("matched", 0),
            "notFound": p.get("notFound", 0),
            "checked": p.get("checked", 0),
            "exported": ev.get("exported", 0),
            "bytes": ev.get("bytes", 0),
            "elapsedMs": ev.get("elapsedMs", 0),
            "reports": ev.get("reports", []),
            "warnings": len(ev.get("warnings") or []),
            "message": ev.get("message", ""),
        }
