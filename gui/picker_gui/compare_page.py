"""
Compare tab: pick two folders (same drive or different drives) and see how they
differ - as tiles, a donut, stacked bars and a filterable table.

    Identical   same path (or name) and same size [/ date / content]
    Different   same path but the file differs
    Moved       same name + size, but in a different sub-folder
    Only in A / Only in B
"""

import csv
import os
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QFrame, QGridLayout, QProgressBar, QScrollArea, QSizePolicy,
                               QStackedWidget, QStyle, QStyleOptionViewItem, QVBoxLayout, QWidget)

from . import charts, fscore as F, report as R
from .delegates import PathDelegate
from .jobs import Worker, describe
from .models import TableModel
from .preview import PreviewPanel, attach_preview
from .result_table import ResultTable
from .util import fmt_duration, fmt_int, fmt_size, reveal, scan_note
from .widgets import (Banner, ElidedLabel, EmptyState, Panel, PathField, Segmented, StatTile, button, hbox, label)

# status -> (label, colour: theme key or #hex, sort rank)
STATUS = {
    "diff": ("Different", "warn", 0),
    "a_only": ("Only in A", "accent", 1),
    "b_only": ("Only in B", "#06B6D4", 2),
    "moved": ("Moved", "#8B5CF6", 3),
    "same": ("Identical", "success", 4),
}
MODES = [("size", "Size"), ("date", "Size + date"), ("content", "Content")]
MODE_HINT = {
    "size": "Treat equal-sized files as identical. Fastest.",
    "date": "Check size and modified time, within 2 seconds.",
    "content": "Verify equal-sized files by checksum. Reads file contents.",
}


def fmt_time(ns):
    return datetime.fromtimestamp(ns / 1e9).strftime("%d %b %Y %H:%M") if ns else ""


class CompareModel(TableModel):
    COLUMNS = ["Status", "File", "Size in A", "Size in B", "Modified in A", "Modified in B"]

    def cell(self, r, c):
        if c == 0:
            return STATUS[r.status][0]
        if c == 1:
            return r.rel
        if c == 2:
            return fmt_size(r.size_a) if r.size_a is not None else "–"
        if c == 3:
            return fmt_size(r.size_b) if r.size_b is not None else "–"
        return fmt_time(r.m_a if c == 4 else r.m_b) or "–"

    def sort_key(self, r, c):
        if c == 0:
            return STATUS[r.status][2]
        if c in (2, 3):
            return (r.size_a if c == 2 else r.size_b) or 0
        if c in (4, 5):
            return (r.m_a if c == 4 else r.m_b) or 0
        return r.rel.lower()

    def color(self, r, c):
        if c == 0:
            return STATUS[r.status][1]
        return "muted" if c >= 2 else None

    def is_numeric(self, c):
        return c in (2, 3)


class ComparePathDelegate(PathDelegate):
    def paint(self, painter, option, index):
        if index.siblingAtColumn(0).data() != STATUS["moved"][0]:
            return super().paint(painter, option, index)
        proxy = index.model()
        row = proxy.sourceModel().rows[proxy.mapToSource(index).row()]
        old, new = row.rel_a, row.rel_b
        old_folder, _, old_name = old.rpartition("/")
        new_folder, _, new_name = new.rpartition("/")
        styled = QStyleOptionViewItem(option)
        self.initStyleOption(styled, index)
        styled.text = (f"{new_name}   {old_folder or '.'} → {new_folder or '.'}" if old_name == new_name
                       else f"{old} → {new}")
        styled.widget.style().drawControl(QStyle.CE_ItemViewItem, styled, painter, styled.widget)


REPORT_COLORS = {"same": "#059669", "diff": "#D97706", "moved": "#8B5CF6", "a_only": "#5B54F0", "b_only": "#06B6D4"}


class ComparePage(QWidget):
    changed = Signal()
    settings_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Page")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.worker = None
        self.result = None
        self._running_inputs = None
        self._compared_inputs = None
        self._layout_mode = None
        self._controls_wrapped = None

        # ---- controls --------------------------------------------------------
        self.path_a = PathField(PathField.FOLDER, "Choose or enter Folder A")
        self.path_b = PathField(PathField.FOLDER, "Choose or enter Folder B")
        for side, field in (("A", self.path_a), ("B", self.path_b)):
            field.edit.setAccessibleName(f"Folder {side}")
            field.browse_btn.setAccessibleName(f"Browse for Folder {side}")
        self.swap_btn = button("", "swap", tooltip="Swap Folder A and Folder B")
        self.swap_btn.setAccessibleName("Swap folders")
        self.swap_btn.setFixedWidth(40)
        self.swap_btn.clicked.connect(self._swap)
        self.mode = Segmented(MODES)
        self.mode.setValue("size")
        for mode, hint in MODE_HINT.items():
            self.mode.buttons[mode].setToolTip(hint)
            self.mode.buttons[mode].setAccessibleDescription(hint)
        self.by_name = QCheckBox("Match by filename only")
        self.by_name.setToolTip("Ignore sub-folder paths when pairing files with the same name.")
        self.skip_hidden = QCheckBox("Skip hidden && system files")
        self.skip_hidden.setToolTip("Skip hidden and system files when scanning folders.")
        self.by_name.setAccessibleName("Match by filename only")
        self.skip_hidden.setAccessibleName("Skip hidden and system files")
        self.skip_hidden.setChecked(True)
        self.compare_btn = button("Compare", "compare", "Primary")
        self.compare_btn.setProperty("large", True)
        self.cancel_btn = button("Cancel", "x")
        self.cancel_btn.hide()
        self.export_btn = button("Export CSV", "download", tooltip="Save the file rows that match the current filters")
        self.export_btn.setEnabled(False)
        self.report_btn = button("Report", "file-text", tooltip="Save a shareable HTML or PDF report")
        self.report_btn.setEnabled(False)
        self.report_btn.clicked.connect(self._report)
        self.options_btn = button("Scan options…", kind="Link", tooltip="Ignore rules, cloud files, engine")
        self.options_btn.clicked.connect(self.settings_requested.emit)
        self.compare_btn.clicked.connect(self.start)
        self.cancel_btn.clicked.connect(lambda: self.worker and self.worker.cancel())
        self.export_btn.clicked.connect(self._export)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.status = label("", "Hint")
        self.banner = Banner()
        self.progress.hide()
        self.status.hide()

        controls = self.controls = Panel(margins=(16, 12, 16, 12))
        controls.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        cl = controls.lay
        cl.setSpacing(8)
        pick = hbox(spacing=8)
        col_a, col_b = QVBoxLayout(), QVBoxLayout()
        col_a.setSpacing(4)
        col_b.setSpacing(4)
        col_a.addWidget(label("Folder A", "FieldLabel"))
        col_a.addWidget(self.path_a)
        col_b.addWidget(label("Folder B", "FieldLabel"))
        col_b.addWidget(self.path_b)
        pick.addLayout(col_a, 1)
        pick.addWidget(self.swap_btn, 0, Qt.AlignBottom)
        pick.addLayout(col_b, 1)
        cl.addLayout(pick)
        self.method_controls = QWidget()
        self.method_controls.setLayout(hbox(label("Compare by", "FieldLabel"), self.mode))
        self.scan_flags = QWidget()
        self.scan_flags.setLayout(hbox(self.by_name, self.skip_hidden))
        self.run_controls = QWidget()
        self.run_controls.setLayout(hbox(self.cancel_btn, self.compare_btn))
        self.controls_grid = QGridLayout()
        self.controls_grid.setSpacing(8)
        self.controls_grid.setColumnStretch(1, 1)
        cl.addLayout(self.controls_grid)
        cl.addLayout(hbox(self.status, self.progress))

        # ---- results -----------------------------------------------------------
        self.tiles = {}
        tile_row = hbox(spacing=10)
        for key in ("same", "diff", "moved", "a_only", "b_only"):
            t = StatTile(STATUS[key][0], clickable=True)
            t.setToolTip(f"Filter the file list to {STATUS[key][0].lower()}")
            t.clicked.connect(lambda k=key: self._filter(k))
            self.tiles[key] = t
            tile_row.addWidget(t, 1)
        self.sim_tile = StatTile("Similarity", "compare")
        self.sim_tile.setToolTip("Percentage of comparison rows marked Identical")
        tile_row.addWidget(self.sim_tile, 1)

        self.donut = charts.DonutChart()
        self.legend = charts.Legend()
        donut_box = QVBoxLayout()
        donut_box.addWidget(label("Overview", "SectionTitle"))
        donut_box.addWidget(self.donut, 1)
        donut_box.addWidget(self.legend)
        self.group = Segmented([("type", "File type"), ("folder", "Top folder"), ("size", "Size")])
        self.group.setValue("type")
        self.group.changed.connect(lambda _: self._draw_bars())
        self.bars = charts.StackedBars()
        bars_box = QVBoxLayout()
        bars_box.addLayout(hbox(label("Group by", "SectionTitle"), None, self.group))
        bars_box.addSpacing(6)
        bars_box.addWidget(self.bars)
        bars_box.addStretch(1)
        chart_panel = Panel(margins=(18, 14, 18, 14))
        chart_panel.lay.addLayout(hbox(donut_box, 24, bars_box, spacing=0))
        chart_panel.lay.itemAt(0).layout().setStretch(0, 2)
        chart_panel.lay.itemAt(0).layout().setStretch(2, 5)

        self.table = ResultTable(CompareModel(), status_col=0, stretch_col=1,
                                 sort=(0, Qt.AscendingOrder), placeholder="Filter files…", min_height=100,
                                 min_stretch_width=160)
        self.table.view.setAccessibleName("Compared files")
        self.table.view.setItemDelegateForColumn(1, ComparePathDelegate(self.table.view))
        self.table.activated.connect(self._reveal)
        self.table.search.setMaximumWidth(220)
        self.prev_a, self.prev_b = PreviewPanel("Folder A"), PreviewPanel("Folder B")
        prev_box = QWidget()
        pl = QVBoxLayout(prev_box)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(10)
        pl.addWidget(self.prev_a)
        pl.addWidget(self.prev_b)
        self.split, self.preview_btn = attach_preview(self.table, self._scroll(prev_box))
        self.preview_btn.setToolTip("Show both versions of the selected file")
        self.table.selection_changed.connect(self._row_selected)

        self.result_view = Segmented([("files", "Files"), ("charts", "Charts")])
        self.result_view.setValue("files")
        self.result_view.changed.connect(self._set_result_view)
        self.views = QStackedWidget()
        self.views.addWidget(self.split)
        self.views.addWidget(self._scroll(chart_panel))

        result_header = self.result_header = Panel(margins=(16, 10, 16, 10))
        result_header.lay.setSpacing(8)
        result_header.lay.addLayout(hbox(label("Comparison results", "SectionTitle"), self.result_view, None,
                                          self.preview_btn, self.report_btn, self.export_btn))
        self.result_paths = {}
        self.result_counts = {}
        compared_folders = hbox(spacing=16)
        for side in ("A", "B"):
            path = self.result_paths[side] = ElidedLabel("", Qt.ElideLeft, "Muted")
            path.setTextFormat(Qt.PlainText)
            count = self.result_counts[side] = label("", "Hint")
            folder = hbox(label(f"Folder {side}", "FieldLabel"), path, count)
            folder.setStretch(1, 1)
            compared_folders.addLayout(folder, 1)
        result_header.lay.addLayout(compared_folders)
        self.summary = ElidedLabel("", Qt.ElideRight, "Hint")
        self.input_note = label("Folders or settings changed. Compare again to update these results.", "Hint")

        results = QWidget()
        rl = QVBoxLayout(results)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(8)
        rl.addWidget(result_header)
        rl.addWidget(self.summary)
        rl.addWidget(self.input_note)
        rl.addLayout(tile_row)
        rl.addWidget(self.views, 1)

        self.stack = QStackedWidget()
        self.empty = EmptyState(
            "Compare two folders",
            "Choose Folder A and Folder B to find matching, changed, moved and one-sided files.", "compare")
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self._scroll(results))
        self.mode.changed.connect(self._inputs_changed)
        self.path_a.changed.connect(self._inputs_changed)
        self.path_b.changed.connect(self._inputs_changed)
        self.by_name.toggled.connect(self._inputs_changed)
        self.skip_hidden.toggled.connect(self._inputs_changed)
        self.preview_btn.toggled.connect(self._preview_toggled)
        self._sync_inputs()

        lay = self.page_layout = QVBoxLayout(self)
        lay.setSpacing(12)
        heading = QVBoxLayout()
        heading.setSpacing(2)
        heading.addWidget(label("Compare", "H1"))
        self.subtitle = label("Compare files across two folders, on the same drive or different drives.", "Muted")
        heading.addWidget(self.subtitle)
        self.setup_btn = button("Edit comparison", "sliders")
        self.setup_btn.setCheckable(True)
        self.setup_btn.toggled.connect(self._sync_setup)
        lay.addLayout(hbox(heading, None, self.setup_btn, self.options_btn))
        lay.addWidget(controls)
        lay.addWidget(self.banner)
        lay.addWidget(self.stack, 1)
        self._reflow()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow()

    def _reflow(self):
        self._sync_setup()
        narrow = self.width() < 940
        compact = narrow or self.height() < 660
        layout_mode = (narrow, compact)
        if layout_mode != self._layout_mode:
            self._layout_mode = layout_mode
            margins = (16, 14, 16, 16) if compact else (28, 24, 28, 24)
            self.page_layout.setContentsMargins(*margins)
            self.subtitle.setVisible(not compact)
            header_padding = 6 if compact else 10
            self.result_header.lay.setContentsMargins(16, header_padding, 16, header_padding)
            self.by_name.setText("Filename only" if narrow else "Match by filename only")
            self.skip_hidden.setText("Skip hidden" if narrow else "Skip hidden && system files")
            padding = (13, 9, 13, 9) if compact else (17, 13, 17, 15)
            for tile in (*self.tiles.values(), self.sim_tile):
                tile.layout().setContentsMargins(*padding)

        groups = (self.method_controls, self.scan_flags, self.run_controls)
        page_margins = self.page_layout.contentsMargins()
        available = self.width() - page_margins.left() - page_margins.right() - 32
        needed = sum(group.minimumSizeHint().width() for group in groups) + 2 * self.controls_grid.spacing()
        wrapped = available < needed
        if wrapped == self._controls_wrapped:
            return
        self._controls_wrapped = wrapped
        for group in groups:
            self.controls_grid.removeWidget(group)
        self.controls_grid.addWidget(self.method_controls, 0, 0)
        self.controls_grid.addWidget(self.run_controls, 0, 2, Qt.AlignRight)
        if wrapped:
            self.controls_grid.addWidget(self.scan_flags, 1, 0, 1, 3, Qt.AlignLeft)
        else:
            self.controls_grid.addWidget(self.scan_flags, 0, 1, Qt.AlignLeft)

    def _sync_setup(self, *_):
        collapsible = self.result is not None and self.height() < 590
        editing = self.setup_btn.isChecked()
        self.setup_btn.setVisible(collapsible)
        self.setup_btn.setEnabled(not self.is_running())
        self.setup_btn.setText("Hide setup" if editing else "Edit comparison")
        self.controls.setVisible(not collapsible or editing or self.is_running())

    @staticmethod
    def _scroll(content):
        scroll = QScrollArea()
        scroll.setObjectName("Scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        scroll.setWidget(content)
        return scroll

    def _inputs(self):
        return (self.path_a.text(), self.path_b.text(), self.mode.value(), self.by_name.isChecked(),
                self.skip_hidden.isChecked())

    def _inputs_changed(self, *_):
        self._sync_inputs()
        self.changed.emit()

    def _sync_inputs(self):
        inputs = self._inputs()
        a, b, *_ = inputs
        ready_a, ready_b = os.path.isdir(a), os.path.isdir(b)
        ready = ready_a and ready_b
        busy = self.is_running()
        self.compare_btn.setEnabled(ready and not busy)
        self.compare_btn.setToolTip("" if ready else "Choose both folders first")
        self.empty.action.setEnabled(not busy)
        if not ready_a:
            self.empty.set_action("Choose folder A…", self.path_a.browse, "folder")
        elif not ready_b:
            self.empty.set_action("Choose folder B…", self.path_b.browse, "folder")
        else:
            self.empty.set_action("Compare the folders", self.start, "compare")
        self.input_note.setVisible(self.result is not None and self._compared_inputs != inputs)

    # ---- state ----------------------------------------------------------------

    def state(self):
        return {"a": self.path_a.text(), "b": self.path_b.text(), "mode": self.mode.value(),
                "by_name": self.by_name.isChecked(), "skip_hidden": self.skip_hidden.isChecked(),
                "preview": self.preview_btn.isChecked()}

    def restore(self, s):
        self.path_a.setText(s.get("a", ""))
        self.path_b.setText(s.get("b", ""))
        self.mode.setValue(s.get("mode", "size"))
        self.by_name.setChecked(s.get("by_name", False))
        self.skip_hidden.setChecked(s.get("skip_hidden", True))
        self.preview_btn.setChecked(s.get("preview", False))
        self._sync_inputs()

    def is_running(self):
        return self.worker is not None

    def stop_background_work(self):
        if self.worker:
            self.worker.stop()

    def _swap(self):
        a, b = self.path_a.text(), self.path_b.text()
        self.path_a.setText(b)
        self.path_b.setText(a)

    # ---- running ----------------------------------------------------------------

    def start(self):
        if self.is_running():
            return
        inputs = self._inputs()
        a, b, mode, by_name, hidden = inputs
        for name, p in (("A", a), ("B", b)):
            if not p or not os.path.isdir(p):
                self.banner.show_message("danger", f"Folder {name} isn't set or doesn't exist")
                return
        if os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b)):
            self.banner.show_message("warn", "Both folders are the same", "Choose two different folders to compare.")
            return
        self.banner.hide()
        self._running_inputs = inputs
        self.worker = Worker(lambda cancel, prog: F.compare_folders(a, b, mode, by_name, hidden, cancel, prog), self)
        self.worker.progress.connect(lambda p: self.status.setText(describe(p)))
        self.worker.done.connect(self._on_done)
        self.worker.failed.connect(lambda m: self.banner.show_message("danger", "Comparison failed", m))
        self.worker.cancelled.connect(lambda: self.banner.show_message("warn", "Comparison cancelled"))
        self.worker.finished.connect(self._on_finished)
        self._busy(True)
        self.worker.start()

    def _on_finished(self):
        self.worker.deleteLater()
        self.worker = None
        self._running_inputs = None
        self._busy(False)

    def _busy(self, busy):
        self.progress.setVisible(busy)
        self.status.setVisible(busy)
        self.cancel_btn.setVisible(busy)
        self._reflow()
        for field in (self.path_a, self.path_b, self.swap_btn, self.mode, self.by_name, self.skip_hidden, self.options_btn):
            field.setEnabled(not busy)
        self._sync_inputs()
        if busy:
            self.status.setText("Starting…")

    def _on_done(self, result):
        self.result = result
        self.setup_btn.setChecked(False)
        self._compared_inputs = self._running_inputs
        s = result["stats"]
        counts = s["counts"]
        for key, tile in self.tiles.items():
            tile.set(fmt_int(counts.get(key, 0)))
        self.sim_tile.set(f"{s['similarity']:.0f}%", "success" if s["similarity"] >= 99.5 else None)
        segs = [(STATUS[k][0], counts.get(k, 0), STATUS[k][1]) for k in ("same", "diff", "moved", "a_only", "b_only")]
        self.donut.set_data(segs, fmt_int(s["total"]), "comparison rows")
        self.legend.set_items([(f"{STATUS[k][0]} {fmt_int(counts.get(k, 0))}", STATUS[k][1])
                               for k in ("same", "diff", "moved", "a_only", "b_only") if counts.get(k)])
        self._draw_bars()
        mode_text = {m: t for m, t in MODES}[s["mode"]].lower()
        for side in ("A", "B"):
            key = side.lower()
            self.result_paths[side].setText(s[key])
            self.result_paths[side].setAccessibleName(f"Compared Folder {side}: {s[key]}")
            files = s[f"files_{key}"]
            self.result_counts[side].setText(f"{fmt_int(files)} {'file' if files == 1 else 'files'} · {fmt_size(s[f'bytes_{key}'])}")
        self.summary.setText(
            f"Compared by {mode_text} in {fmt_duration(s['elapsed'] * 1000)}"
            f"   ·   {'Paired by filename' if s['by_name'] else 'Paired by relative path'}"
            + (f"   ·   {fmt_int(s['errors'])} unreadable folders skipped" if s["errors"] else "")
            + ("   ·   " + scan_note(s["cloud"], s["ignored"]) if s["cloud"] or s["ignored"] else "")
        )
        self.table.set_rows(result["rows"], status_of=lambda r: r.status)
        self.export_btn.setEnabled(bool(result["rows"]))
        self.report_btn.setEnabled(True)
        self.prev_a.clear()
        self.prev_b.clear()
        self.stack.setCurrentIndex(1)
        if not result["rows"]:
            self.banner.show_message("warn", "No files were compared")
        elif counts.get("same") == s["total"]:
            self.banner.show_message("success", "The folders are identical")

    def _filter(self, key):
        self.table.set_status(key, STATUS[key][0])
        self._set_result_view("files")

    def _set_result_view(self, view):
        self.result_view.setValue(view)
        self.views.setCurrentIndex(0 if view == "files" else 1)
        self.preview_btn.setVisible(view == "files")

    # ---- charts -------------------------------------------------------------------

    def _draw_bars(self):
        if not self.result:
            return
        s = self.result["stats"]
        kind = self.group.value()
        data = {"type": s["by_ext"], "folder": s["by_top"], "size": s["by_size"]}[kind]
        order = ("diff", "a_only", "b_only", "moved", "same")

        def total(counts):
            return sum(counts.values())

        if kind == "size":
            names = [b for b, _ in F.SIZE_BUCKETS if b in data]
        else:
            names = sorted(data, key=lambda k: -total(data[k]))[:8]
        rows = [(("." + n if kind == "type" and n != "(none)" else n),
                 [(data[n].get(k, 0), STATUS[k][1], STATUS[k][0]) for k in order]) for n in names]
        if kind != "size" and len(data) > 8:
            rest = {k: sum(data[n].get(k, 0) for n in data if n not in names) for k in order}
            rows.append((f"{len(data) - 8} others", [(rest[k], STATUS[k][1], STATUS[k][0]) for k in order]))
        self.bars.set_data(rows)

    # ---- actions --------------------------------------------------------------------

    def _reveal(self, row):
        for root, rel in ((self.result["stats"]["a"], row.rel_a), (self.result["stats"]["b"], row.rel_b)):
            if rel:
                path = os.path.join(root, rel.replace("/", os.sep))
                if os.path.exists(path):
                    reveal(path)
                    return

    def _preview_toggled(self, shown):
        if shown:
            self._row_selected()
        self.changed.emit()

    def _row_selected(self):
        if not self.preview_btn.isChecked():
            return
        row = self.table.selected()
        if row is None or not self.result:
            self.prev_a.clear()
            self.prev_b.clear()
            return
        s = self.result["stats"]
        for panel, root, rel, name in ((self.prev_a, s["a"], row.rel_a, "A"), (self.prev_b, s["b"], row.rel_b, "B")):
            if rel:
                panel.show_path(os.path.join(root, rel.replace("/", os.sep)), caption=rel)
            else:
                panel.clear(f"Not in folder {name}")

    def _report(self):
        if not self.result:
            return
        s, counts = self.result["stats"], self.result["stats"]["counts"]
        order = ("same", "diff", "moved", "a_only", "b_only")
        rep = R.Report("Folder comparison", f"A: {s['a']}   ↔   B: {s['b']}")
        rep.tiles([(STATUS[k][0], fmt_int(counts.get(k, 0))) for k in order] + [("Similarity", f"{s['similarity']:.0f}%")])
        mode_text = {m: t for m, t in MODES}[s["mode"]].lower()
        rep.text(f"A: {fmt_int(s['files_a'])} files, {fmt_size(s['bytes_a'])}.   B: {fmt_int(s['files_b'])} files, "
                 f"{fmt_size(s['bytes_b'])}.   Compared by {mode_text}{' (names only)' if s['by_name'] else ''}.")
        rep.heading("Overview")
        rep.svg(R.svg_donut([(STATUS[k][0], counts.get(k, 0), REPORT_COLORS[k]) for k in order],
                            fmt_int(s["total"]), "files compared"), 560)
        rep.heading("Where the differences are (by file type)")
        by_ext = sorted(s["by_ext"].items(), key=lambda kv: -sum(kv[1].values()))[:10]
        rep.svg(R.svg_bars([(("." + e) if e != "(none)" else e, [(c.get(k, 0), REPORT_COLORS[k], STATUS[k][0]) for k in
                                                                 ("diff", "a_only", "b_only", "moved", "same")])
                            for e, c in by_ext], legend=[(STATUS[k][0], REPORT_COLORS[k]) for k in order]), 640)
        rows = sorted((r for r in self.result["rows"] if r.status != "same"),
                      key=lambda r: (STATUS[r.status][2], r.rel.lower()))
        rep.heading("Differences")
        rep.table(["Status", "File", "Size in A", "Size in B"],
                  [[STATUS[r.status][0], r.rel, fmt_size(r.size_a) if r.size_a is not None else "–",
                    fmt_size(r.size_b) if r.size_b is not None else "–"] for r in rows], ["l", "l", "r", "r"],
                  note=("Identical files are not listed. " + scan_note(s["cloud"], s["ignored"])).strip())
        try:
            path = R.ask_and_save(self, rep, "comparison-report")
        except OSError as e:
            self.banner.show_message("danger", "Could not save the report", str(e))
            return
        if path:
            from .util import open_file
            self.banner.show_message("success", "Report saved", path, [("Open", lambda: open_file(path))])

    def _export(self):
        if not self.result:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export comparison", "comparison.csv", "CSV (*.csv)")
        if not path:
            return
        s = self.result["stats"]
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["Status", "Path in A", "Path in B", "Size in A", "Size in B", "Modified in A", "Modified in B"])
                for r in self.table.visible_rows():
                    w.writerow([STATUS[r.status][0], r.rel_a, r.rel_b, r.size_a if r.size_a is not None else "",
                                r.size_b if r.size_b is not None else "", fmt_time(r.m_a), fmt_time(r.m_b)])
        except OSError as e:
            self.banner.show_message("danger", "Could not save the file", str(e))
            return
        from .util import open_file
        self.banner.show_message("success", "Exported", f"{path}  (A = {s['a']},  B = {s['b']})",
                                 [("Open", lambda: open_file(path))])
