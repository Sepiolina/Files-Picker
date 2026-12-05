"""
Snapshots tab: scan a folder (and every sub-folder) and keep the result as a log.
Scan the same folder again later and see exactly what was added, removed,
modified or moved since the previous scan - or since any older one.
"""

import csv
import os
import threading
from collections import namedtuple
from datetime import datetime

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFrame, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QProgressBar, QScrollArea, QSizePolicy, QSplitter,
                               QStackedWidget, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QVBoxLayout, QWidget)

from . import charts, fscore as F, report as R, theme
from .delegates import PathDelegate
from .jobs import Worker, describe
from .models import TableModel
from .preview import PreviewPanel, attach_preview
from .result_table import ResultTable
from .util import fmt_int, fmt_size, open_file, reveal, scan_note
from .widgets import Banner, ElidedLabel, EmptyState, Panel, PathField, Segmented, StatTile, button, hbox, label

Change = namedtuple("Change", "kind rel size mtime detail")
KIND = {"added": ("Added", "success"), "removed": ("Removed", "danger"), "modified": ("Modified", "warn"),
        "moved": ("Moved", "#8B5CF6")}
KIND_RANK = {"added": 0, "removed": 1, "modified": 2, "moved": 3}


def when(t, fmt="%d %b %Y, %H:%M"):
    return datetime.fromtimestamp(t).strftime(fmt)


def when_short(t):
    """'25 Nov, 12:38' for this year, '25 Nov 2025, 12:38' otherwise - short enough for a narrow combo box."""
    same_year = datetime.fromtimestamp(t).year == datetime.now().year
    return when(t, "%d %b, %H:%M" if same_year else "%d %b %Y, %H:%M")


def fmt_mtime(ns):
    return datetime.fromtimestamp(ns / 1e9).strftime("%d %b %Y %H:%M") if ns else ""


def _color(key):
    return QColor(theme.current.get(key, key))


def folder_name(root):
    return os.path.basename(root.rstrip("/\\")) or root


def scan_summary(meta):
    summary = meta.get("summary")
    if summary is None:
        return "First scan"
    return " · ".join(f"{fmt_int(summary[k])} {title.lower()}" for k, (title, _) in KIND.items()
                      if summary[k]) or "No changes"


class ScanDelegate(QStyledItemDelegate):
    """Folder, scan date, and changes since the preceding scan."""
    ROW_H = 68

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), self.ROW_H)

    def paint(self, p, option, index):
        m = index.data(Qt.UserRole)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(option.rect).adjusted(4, 3, -4, -3)
        if option.state & QStyle.State_Selected:
            p.setPen(QPen(_color("accent_ring"), 1))
            p.setBrush(_color("accent_soft"))
            p.drawRoundedRect(r, 9, 9)
            p.setPen(QPen(_color("accent"), 2.5, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(r.left() + 1, r.top() + 15), QPointF(r.left() + 1, r.bottom() - 15))
        elif option.state & QStyle.State_MouseOver:
            p.setPen(Qt.NoPen)
            p.setBrush(_color("surface2"))
            p.drawRoundedRect(r, 9, 9)
        x, w = r.left() + 12, r.width() - 24
        bold = QFont(option.font)
        bold.setPixelSize(13)
        bold.setBold(True)
        p.setFont(bold)
        p.setPen(_color("text"))
        p.drawText(QRectF(x, r.top() + 6, w, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(bold).elidedText(folder_name(m["root"]), Qt.ElideRight, int(w)))
        small = QFont(option.font)
        small.setPixelSize(12)
        p.setFont(small)
        p.setPen(_color("muted"))
        info = f"{when_short(m['time'])}  ·  {fmt_int(m['files'])} files  ·  {fmt_size(m['bytes'])}"
        p.drawText(QRectF(x, r.top() + 25, w, 16), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(small).elidedText(info, Qt.ElideRight, int(w)))
        if any((m.get("summary") or {}).get(k) for k in KIND):
            p.setPen(_color("text"))
        p.drawText(QRectF(x, r.top() + 41, w, 16), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(small).elidedText(scan_summary(m), Qt.ElideRight, int(w)))
        p.restore()


class ChangeModel(TableModel):
    COLUMNS = ["Change", "File", "Size", "Details", "Modified"]

    def cell(self, r, c):
        return [KIND[r.kind][0], r.rel, fmt_size(r.size) if r.size is not None else "–", r.detail,
                fmt_mtime(r.mtime) or "–"][c]

    def sort_key(self, r, c):
        # Called ~2 x N log N times when sorting: must be cheap (never format sizes or dates here).
        if c == 0:
            return KIND_RANK[r.kind]
        if c == 2:
            return r.size or 0
        if c == 4:
            return r.mtime or 0
        return (r.rel if c == 1 else r.detail).lower()

    def color(self, r, c):
        return KIND[r.kind][1] if c == 0 else ("muted" if c in (2, 3, 4) else None)

    def is_numeric(self, c):
        return c == 2


class ChangePathDelegate(PathDelegate):
    def paint(self, painter, option, index):
        if index.siblingAtColumn(0).data() != KIND["moved"][0]:
            return super().paint(painter, option, index)

        old, _, new = index.data().partition("  →  ")
        old_folder, _, old_name = old.rpartition("/")
        new_folder, _, new_name = new.rpartition("/")
        move = (f"{new_name}   {old_folder or '.'} → {new_folder or '.'}" if old_name == new_name
                else f"{old_name} → {new_name}")
        styled = QStyleOptionViewItem(option)
        self.initStyleOption(styled, index)
        styled.text = move
        styled.widget.style().drawControl(QStyle.CE_ItemViewItem, styled, painter, styled.widget)


MAX_ROWS = 50_000   # rows loaded into the table; the counts and the CSV exports always cover every change


def build_changes(changes, old, new, limit=None):
    """diff_files() output -> flat list of Change rows (at most `limit`, most interesting kinds first)."""
    rows = []

    def room():
        return limit is None or len(rows) < limit

    for rel in changes["modified"]:
        if not room():
            break
        (s1, _, h1), (s2, m2, h2) = old[rel], new[rel]
        if s1 != s2:
            d = f"{'+' if s2 > s1 else '−'}{fmt_size(abs(s2 - s1))}"
        else:
            d = "content changed" if (h1 and h2) else "date changed"
        rows.append(Change("modified", rel, s2, m2, d))
    for a, b in changes["moved"]:
        if not room():
            break
        s, m, _ = new[b]
        rows.append(Change("moved", f"{a}  →  {b}", s, m, "renamed or moved"))
    for rel in changes["removed"]:
        if not room():
            break
        s, m, _ = old[rel]
        rows.append(Change("removed", rel, s, m, ""))
    for rel in changes["added"]:
        if not room():
            break
        s, m, _ = new[rel]
        rows.append(Change("added", rel, s, m, ""))
    return rows


class SnapshotPage(QWidget):
    changed = Signal()
    settings_requested = Signal()
    count_changed = Signal(int)

    def __init__(self, store_root, parent=None):
        super().__init__(parent)
        self.setObjectName("Page")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.snaps = F.SnapshotStore(store_root)
        self.worker = self.diff_worker = None
        self._files = {}        # snapshot id -> files (small in-memory cache)
        self._files_lock = threading.Lock()   # two background loads must not load the same 600,000 files twice
        self._token = 0
        self._counts = {}       # kind -> number of changes (all of them, not just the rows in the table)
        self._last_diff = None  # (diff, old snapshot id, new snapshot id) behind the table
        self._compact = None
        self._desktop_sizes = [328, 840]

        # ================= left column: start a scan, browse the history =================
        self.path = PathField(PathField.FOLDER, "Folder to scan")
        self.path.changed.connect(lambda _=None: self.changed.emit())
        self.hashed = QCheckBox("Exact mode (read file contents)")
        self.hashed.setToolTip("Computes a checksum for every file, so edits and renames are detected exactly.\n"
                               "Slower the first time; unchanged files are not re-read on later scans.")
        self.skip_hidden = QCheckBox("Skip hidden && system files")
        self.skip_hidden.setChecked(True)
        self.options_btn = button("Scan options…", kind="Link", tooltip="Ignore rules, cloud files, engine")
        self.options_btn.clicked.connect(self.settings_requested.emit)
        self.scan_btn = button("Scan folder", "scan", "Primary")
        self.scan_btn.setProperty("large", True)
        self.scan_btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.cancel_btn = button("Cancel", "x")
        self.cancel_btn.hide()
        self.scan_btn.clicked.connect(self.start)
        self.cancel_btn.clicked.connect(lambda: self.worker and self.worker.cancel())
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.status = label("", "Hint", wrap=True)
        self.progress.hide()
        self.status.hide()

        new_card = Panel(margins=(16, 14, 16, 14))
        nl = new_card.lay
        nl.setSpacing(8)
        nl.addLayout(hbox(label("New scan", "SectionTitle"), None, self.options_btn))
        nl.addWidget(self.path)
        nl.addWidget(self.hashed)
        nl.addWidget(self.skip_hidden)
        nl.addSpacing(2)
        nl.addLayout(hbox(self.cancel_btn, self.scan_btn, spacing=8))
        nl.addWidget(self.progress)
        nl.addWidget(self.status)

        self.folder_filter = QComboBox()
        self.folder_filter.setToolTip("Show the scans of one folder")
        self.folder_filter.activated.connect(lambda _: self.refresh())
        self.history_count = label("", "Hint")
        self.list = QListWidget()
        self.list.setAccessibleName("Scan history")
        self.list.setItemDelegate(ScanDelegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setStyleSheet("QListWidget { background: transparent; border: none; outline: 0; }")
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._list_menu)
        self.list.currentItemChanged.connect(self._user_selected)
        self.list.itemClicked.connect(lambda _: self._show_compact_pane("changes"))
        self.list.itemActivated.connect(lambda _: self._show_compact_pane("changes"))
        self.history_hint = label("Your scans will appear here.", "Hint")
        self.history_hint.setAlignment(Qt.AlignCenter)

        hist_card = Panel(margins=(10, 14, 10, 10))
        hl = hist_card.lay
        hl.setSpacing(8)
        hl.addLayout(hbox(label("Scan history", "SectionTitle"), None, self.history_count, margins=(6, 0, 6, 0)))
        hl.addWidget(self.folder_filter)
        hl.addWidget(self.list, 1)
        hl.addWidget(self.history_hint)

        side = self.side = QWidget()
        side.setMinimumWidth(290)
        self._full_side_width = side.maximumWidth()
        sl = QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(12)
        sl.addWidget(new_card)
        sl.addWidget(hist_card, 1)

        # ================= right pane: what changed =================
        self.d_title = ElidedLabel("", Qt.ElideRight, "H2")
        self.d_path = ElidedLabel("", Qt.ElideMiddle, "Hint")
        self.d_stats = ElidedLabel("", Qt.ElideRight, "Hint")
        self.d_title.setTextFormat(Qt.PlainText)
        self.d_path.setTextFormat(Qt.PlainText)
        self.again_btn = button("Scan again", "refresh", "Primary",
                                tooltip="Scan this folder now and compare with the previous scan")
        self.reveal_btn = button("Open folder", "folder")
        self.delete_btn = button("", "trash", tooltip="Delete this scan")
        self.delete_btn.setAccessibleName("Delete this scan")
        self.delete_btn.setFixedWidth(42)
        self.file_list_btn = button("Export file list", "download", tooltip="Save every file in this scan as CSV")
        self.again_btn.clicked.connect(self._scan_again)
        self.reveal_btn.clicked.connect(lambda: self._sel() and reveal(self._sel()["root"]))
        self.delete_btn.clicked.connect(self._delete)
        self.file_list_btn.clicked.connect(self._export_log)

        self.baseline = QComboBox()
        self.baseline.setAccessibleName("Compare with")
        self.baseline.setMinimumWidth(168)
        self.baseline.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.baseline.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.baseline.currentTextChanged.connect(self.baseline.setToolTip)
        self.baseline.activated.connect(lambda _: self._load_diff())
        self.history_btn = button("", "history", tooltip="Chart this folder's file count and size over time")
        self.history_btn.setAccessibleName("Toggle scan history chart")
        self.history_btn.setFixedWidth(42)
        self.history_btn.setCheckable(True)
        self.history_btn.toggled.connect(lambda _: (self._draw_trend(), self.changed.emit()))
        self.report_btn = button("Report", "file-text", tooltip="Save a shareable HTML or PDF report")
        self.report_btn.clicked.connect(self._report)
        self.export_btn = button("Export changes", "download", tooltip="Save changes as CSV")
        export_menu = QMenu(self.export_btn)
        export_menu.addAction("Changes shown below (CSV)", self._export_changes)
        export_menu.addAction("All changes (CSV)", self._export_all_changes)
        self.export_btn.setMenu(export_menu)

        self.tiles = {}
        tile_row = hbox(spacing=10)
        for key in ("added", "removed", "modified", "moved"):
            t = StatTile(KIND[key][0], clickable=True)
            t.setToolTip(f"Show only {KIND[key][0].lower()} files")
            t.clicked.connect(lambda k=key: self._filter_changes(k))
            self.tiles[key] = t
            tile_row.addWidget(t, 1)
        self.tiles["unchanged"] = StatTile("Unchanged")
        tile_row.addWidget(self.tiles["unchanged"], 1)

        self.trend_mode = Segmented([("files", "Files"), ("bytes", "Size")])
        self.trend_mode.setValue("files")
        self.trend_mode.changed.connect(lambda _: self._draw_trend())
        self.trend = charts.TrendChart()
        self.trend.setMinimumHeight(86)
        self.trend_panel = Panel(margins=(16, 10, 16, 8))
        self.trend_panel.lay.addLayout(hbox(label("This folder over time", "SectionTitle"), None, self.trend_mode))
        self.trend_panel.lay.addWidget(self.trend)
        self.trend_panel.hide()

        self.changes = ResultTable(ChangeModel(), status_col=0, stretch_col=1, sort=(0, Qt.AscendingOrder),
                                   placeholder="Filter changes…", min_height=140, min_stretch_width=150)
        self.changes.view.setItemDelegateForColumn(1, ChangePathDelegate(self.changes.view))
        self.changes.activated.connect(self._reveal_change)
        self.preview = PreviewPanel()
        self.changes_split, self.preview_btn = attach_preview(self.changes, self.preview)
        self.changes.selection_changed.connect(self._change_selected)
        self.changes.layout().itemAt(0).layout().insertWidget(0, label("File changes", "SectionTitle"))
        self.changes.search.setMinimumWidth(120)
        self.changes.search.setMaximumWidth(220)
        self.note = ElidedLabel("", Qt.ElideRight, "Muted")
        self.diff_empty = EmptyState("", "", "compare")
        empty_panel = Panel()
        empty_panel.lay.addWidget(self.diff_empty)
        self.results = QStackedWidget()
        self.results.addWidget(self.changes_split)
        self.results.addWidget(empty_panel)

        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title_box.addWidget(self.d_title)
        title_box.addWidget(self.d_path)
        title_box.addWidget(self.d_stats)
        scan_details = Panel(margins=(14, 10, 14, 10))
        scan_header = hbox(title_box, self.reveal_btn, self.file_list_btn, self.again_btn, self.delete_btn)
        scan_header.setStretch(0, 1)
        scan_details.lay.addLayout(scan_header)
        details = self.details = QWidget()
        dl = QVBoxLayout(details)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(12)
        dl.addWidget(scan_details)
        self.preview_btn.setText("")
        self.preview_btn.setAccessibleName("Toggle file preview")
        self.preview_btn.setFixedWidth(42)
        toolbar = hbox(label("Compare with", "FieldLabel"), self.baseline, self.history_btn, self.preview_btn,
                       self.report_btn, self.export_btn, spacing=8)
        toolbar.setStretch(1, 1)
        dl.addLayout(toolbar)
        dl.addLayout(tile_row)
        dl.addWidget(self.note)
        dl.addWidget(self.trend_panel)
        dl.addWidget(self.results, 1)
        detail_scroll = QScrollArea()
        detail_scroll.setObjectName("Scroll")
        detail_scroll.setFrameShape(QFrame.NoFrame)
        detail_scroll.setWidgetResizable(True)
        detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        detail_scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        detail_scroll.setWidget(details)

        self.stack = QStackedWidget()
        self.empty = EmptyState(
            "No scans yet",
            "Scan a folder to log every file in it and its sub-folders. Scan it again any time to see what changed.",
            "camera")
        self.stack.addWidget(self.empty)
        self.stack.addWidget(detail_scroll)
        self.path.changed.connect(self._sync_empty)
        self._sync_empty()

        split = self.split = QSplitter(Qt.Horizontal)
        split.setObjectName("SnapshotSplit")
        split.setStyleSheet("QSplitter#SnapshotSplit::handle { background: transparent; }")
        split.setHandleWidth(12)
        split.setChildrenCollapsible(False)
        split.addWidget(side)
        split.addWidget(self.stack)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes(self._desktop_sizes)
        split.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)

        self.pane_switch = Segmented([("scans", "Scans"), ("changes", "Changes")])
        self.pane_switch.setValue("scans")
        self.pane_switch.changed.connect(self._show_compact_pane)

        self.banner = Banner()
        lay = self.page_layout = QVBoxLayout(self)
        lay.setSpacing(14)
        heading = QVBoxLayout()
        heading.setSpacing(2)
        heading.addWidget(label("Snapshots", "H1"))
        heading.addWidget(label("Save a folder’s file list and compare it with earlier scans.", "Muted"))
        lay.addLayout(hbox(heading, None, self.pane_switch))
        lay.addWidget(self.banner)
        lay.addWidget(split, 1)
        self.refresh()
        self._reflow()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow()

    def _reflow(self):
        detail_width = self.details.minimumSizeHint().width() + self.style().pixelMetric(QStyle.PM_ScrollBarExtent)
        desktop_width = 56 + self.side.minimumWidth() + self.split.handleWidth() + detail_width
        compact = self.width() < max(1000, desktop_width)
        if compact == self._compact:
            return
        if compact and self._compact is False:
            self._desktop_sizes = self.split.sizes()
        self._compact = compact
        margins = (16, 14, 16, 16) if compact else (28, 24, 28, 24)
        self.page_layout.setContentsMargins(*margins)
        self.pane_switch.setVisible(compact)
        self.side.setMaximumWidth(self._full_side_width if compact else 460)
        self.stack.setMinimumWidth(0 if compact else detail_width)
        padding = (13, 9, 13, 9) if compact else (17, 13, 17, 15)
        for tile in self.tiles.values():
            tile.layout().setContentsMargins(*padding)
        if compact:
            self._show_compact_pane(self.pane_switch.value())
        else:
            self.side.show()
            self.stack.show()
            self.split.setSizes(self._desktop_sizes)

    def _show_compact_pane(self, pane):
        if self._compact:
            self.pane_switch.setValue(pane)
            self.side.setVisible(pane == "scans")
            self.stack.setVisible(pane == "changes")

    def _sync_empty(self, *_):
        """The empty-state button first asks for a folder, then starts the scan."""
        ready = bool(self.path.text()) and os.path.isdir(self.path.text())
        self.scan_btn.setEnabled(ready and not self.is_running())
        self.scan_btn.setToolTip("" if ready else "Choose a folder first")
        if ready:
            self.empty.set_action("Scan this folder", self.start, "scan")
        else:
            self.empty.set_action("Choose a folder…", self.path.browse, "folder")

    # ---- state ----------------------------------------------------------------

    def state(self):
        return {"path": self.path.text(), "hashed": self.hashed.isChecked(), "skip_hidden": self.skip_hidden.isChecked(),
                "preview": self.preview_btn.isChecked(), "history_chart": self.history_btn.isChecked()}

    def restore(self, s):
        self.path.setText(s.get("path", ""))
        self.hashed.setChecked(s.get("hashed", False))
        self.skip_hidden.setChecked(s.get("skip_hidden", True))
        self.preview_btn.setChecked(s.get("preview", False))
        self.history_btn.setChecked(s.get("history_chart", False))

    def stop_background_work(self):
        for w in (self.worker, self.diff_worker):
            if w:
                w.stop()

    def is_running(self):
        return self.worker is not None and self.worker.isRunning()

    # ---- history list -----------------------------------------------------------

    def refresh(self, select_id=None):
        metas = sorted(self.snaps.list(), key=lambda m: -m["time"])
        self.count_changed.emit(len(metas))
        keep = (self._sel() or {}).get("id")

        # the "show scans of…" filter: every folder that has a scan
        roots = []
        for m in metas:
            if not any(F._same_path(m["root"], r) for r in roots):
                roots.append(m["root"])
        current = self.folder_filter.currentData()
        self.folder_filter.blockSignals(True)
        self.folder_filter.clear()
        self.folder_filter.addItem("All folders", None)
        for r in sorted(roots, key=str.lower):
            self.folder_filter.addItem(folder_name(r), r)
            self.folder_filter.setItemData(self.folder_filter.count() - 1, r, Qt.ToolTipRole)
        idx = self.folder_filter.findData(current) if current else 0
        self.folder_filter.setCurrentIndex(max(idx, 0))
        self.folder_filter.setVisible(len(roots) > 1)
        self.folder_filter.blockSignals(False)
        only = self.folder_filter.currentData()
        shown = [m for m in metas if only is None or F._same_path(m["root"], only)]

        self.list.blockSignals(True)
        self.list.clear()
        for m in shown:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, m)
            item.setSizeHint(QSize(0, ScanDelegate.ROW_H))
            description = (f"{m['root']}\n{when(m['time'], '%A %d %B %Y, %H:%M')}\n"
                           f"{fmt_int(m['files'])} files · {fmt_size(m['bytes'])}\n{scan_summary(m)}")
            item.setToolTip(description)
            item.setData(Qt.AccessibleTextRole, description)
            self.list.addItem(item)
        target = select_id or keep
        row = next((i for i, m in enumerate(shown) if m["id"] == target), 0 if shown else -1)
        self.list.setCurrentRow(row)
        self.list.blockSignals(False)
        self.history_count.setText(f"{fmt_int(len(shown))} scan{'s' if len(shown) != 1 else ''}" if shown else "")
        self.history_hint.setVisible(not shown)
        self.stack.setCurrentIndex(1 if metas else 0)
        self._selected_changed()

    def _user_selected(self, *_):
        self.banner.hide()   # a message about the last scan is stale once you look at another one
        self._selected_changed()

    def _sel(self):
        item = self.list.currentItem()
        return item.data(Qt.UserRole) if item is not None else None

    def _list_menu(self, pos):
        item = self.list.itemAt(pos)
        if item is None:
            return
        self.list.setCurrentItem(item)
        menu = QMenu(self)
        menu.addAction("Scan again", self._scan_again)
        menu.addAction("Open folder", lambda: reveal(self._sel()["root"]))
        menu.addAction("Export file list", self._export_log)
        menu.addSeparator()
        menu.addAction("Delete this scan", self._delete)
        menu.exec(self.list.viewport().mapToGlobal(pos))

    def _selected_changed(self):
        m = self._sel()
        for b in (self.again_btn, self.reveal_btn, self.delete_btn, self.file_list_btn):
            b.setEnabled(m is not None)
        if not m:
            self._token += 1
            return
        self.d_title.setText(folder_name(m["root"]))
        self.reveal_btn.setEnabled(os.path.isdir(m["root"]))
        self.again_btn.setEnabled(os.path.isdir(m["root"]) and not self.is_running())
        self.d_path.setText(m["root"])
        self.d_path.setToolTip(m["root"])
        stats = (f"{when(m['time'])}  ·  {fmt_int(m['files'])} files  ·  {fmt_int(m['dirs'])} folders"
                 f"  ·  {fmt_size(m['bytes'])}"
                 + (f"  ·  {fmt_int(m['errors'])} unreadable skipped" if m.get("errors") else ""))
        self.d_stats.setText(stats)
        self.d_stats.setToolTip(f"Scanned {when(m['time'], '%A %d %B %Y, %H:%M')}\n{fmt_int(m['files'])} files in "
                                f"{fmt_int(m['dirs'])} folders, {fmt_size(m['bytes'])}")
        same = sorted((x for x in self.snaps.list() if F._same_path(x["root"], m["root"]) and x["time"] < m["time"]),
                      key=lambda x: -x["time"])
        self.baseline.blockSignals(True)
        self.baseline.clear()
        for i, x in enumerate(same):
            self.baseline.addItem(("Previous scan · " if i == 0 else "") + when_short(x["time"]), x["id"])
        if not same:
            self.baseline.addItem("No earlier scan")
        self.baseline.setEnabled(bool(same))
        self.baseline.blockSignals(False)
        self.baseline.setToolTip(self.baseline.currentText())
        self._draw_trend()
        self._load_diff()

    def _draw_trend(self):
        m = self._sel()
        if not m:
            return
        key = self.trend_mode.value()
        same = sorted((x for x in self.snaps.list() if F._same_path(x["root"], m["root"])), key=lambda x: x["time"])
        self.history_btn.setEnabled(len(same) >= 2)
        self.history_btn.setToolTip("Chart this folder's file count and size over time" if len(same) >= 2
                                    else "Scan this folder at least twice to see its history")
        self.trend_panel.setVisible(self.history_btn.isChecked() and len(same) >= 2)
        self.trend.set_data([(when(x["time"], "%d %b %H:%M"), x[key]) for x in same],
                            fmt_int if key == "files" else fmt_size)

    # ---- diff -------------------------------------------------------------------

    def _filter_changes(self, kind):
        title = KIND[kind][0]
        self.changes.set_status(kind, title)
        self.changes.show_all.setText(f"{title} only ×")
        self.changes.show_all.setAccessibleName(f"Clear {title.lower()} filter")

    def _files_of(self, snap_id):
        with self._files_lock:
            if snap_id not in self._files:
                while len(self._files) >= 2:     # a big scan is hundreds of MB: keep only the two being compared
                    self._files.pop(next(iter(self._files)))
                self._files[snap_id] = self.snaps.load_files(snap_id)
            return self._files[snap_id]

    def _load_diff(self):
        m = self._sel()
        if not m:
            return
        base = self.baseline.currentData() if self.baseline.isEnabled() else None
        self._token += 1
        token = self._token
        if self.diff_worker is not None:
            self.diff_worker.cancel()
        self._counts = {}
        self._last_diff = None
        self.changes.set_rows([], status_of=lambda r: r.kind)
        self.preview.clear()
        self.preview_btn.setEnabled(False)
        self.export_btn.setEnabled(False)
        self.report_btn.setEnabled(base is None)
        self.note.hide()
        for t in self.tiles.values():
            t.set("–" if base is None else "…")
        if base is None:
            self._show_diff_status("First scan of this folder", "Scan the folder again to see what changed.")
            return
        self._show_diff_status("Comparing scans…", "Loading the files from both scans.")

        def job(cancel, progress):
            old = self._files_of(base)
            F._check(cancel)
            new = self._files_of(m["id"])
            F._check(cancel)
            changes = F.diff_files(old, new)
            F._check(cancel)
            return token, changes, build_changes(changes, old, new, MAX_ROWS), (base, m["id"])

        self.diff_worker = Worker(job, self)
        self.diff_worker.done.connect(self._diff_done)
        self.diff_worker.failed.connect(lambda msg: self._diff_failed(token, msg))
        self.diff_worker.start()

    def _show_diff_status(self, title, body):
        self.diff_empty.title.setText(title)
        self.diff_empty.body.setText(body)
        self.results.setCurrentIndex(1)

    def _diff_failed(self, token, message):
        if token == self._token:
            for tile in self.tiles.values():
                tile.set("–")
            self._show_diff_status("Could not compare these scans", "Try another scan from the history list.")
            self.banner.show_message("danger", "Could not read the scan", message)

    def _diff_done(self, res):
        token, changes, rows, ids = res
        if token != self._token:
            return  # the selection changed while this was loading
        self._counts = {k: len(changes[k]) for k in KIND}
        self._last_diff = (changes, *ids)
        for k in ("added", "removed", "modified", "moved"):
            self.tiles[k].set(fmt_int(len(changes[k])), None)
        self.tiles["unchanged"].set(fmt_int(changes["unchanged"]))
        self.changes.set_rows(rows, status_of=lambda r: r.kind)
        self.report_btn.setEnabled(True)
        self.export_btn.setEnabled(True)
        self.preview_btn.setEnabled(bool(rows))
        if rows:
            self.results.setCurrentIndex(0)
        else:
            self._show_diff_status("No file changes", "Both scans contain the same files.")
        total = sum(self._counts.values())
        if total > len(rows):
            self.note.setText(f"Showing the first {fmt_int(len(rows))} of {fmt_int(total)} changes so the window stays "
                              "responsive. Export changes → All changes saves the complete comparison.")
            self.note.show()

    # ---- scanning ----------------------------------------------------------------

    def start(self):
        if self.is_running():
            return
        folder = self.path.text()
        if not folder or not os.path.isdir(folder):
            self.banner.show_message("danger", "Choose a folder to scan first")
            return
        self.banner.hide()
        self._show_compact_pane("scans")
        hashed, hidden = self.hashed.isChecked(), self.skip_hidden.isChecked()
        self.worker = Worker(lambda cancel, prog: self.snaps.scan_and_save(folder, hashed, hidden, cancel, prog), self)
        self.worker.progress.connect(lambda p: self.status.setText(describe(p)))
        self.worker.done.connect(self._scan_done)
        self.worker.failed.connect(lambda m: (self._busy(False), self.banner.show_message("danger", "Scan failed", m)))
        self.worker.cancelled.connect(lambda: (self._busy(False), self.banner.show_message("warn", "Scan cancelled",
                                                                                               "Nothing was saved.")))
        self._busy(True)
        self.worker.start()

    def _scan_again(self):
        m = self._sel()
        if m:
            self.path.setText(m["root"])
            self.hashed.setChecked(bool(m.get("hashed")))
            self.start()

    def _busy(self, busy):
        self.progress.setVisible(busy)
        self.status.setVisible(busy)
        self.cancel_btn.setVisible(busy)
        self.scan_btn.setEnabled(not busy)
        self.again_btn.setEnabled(not busy and self._sel() is not None and os.path.isdir(self._sel()["root"]))
        if busy:
            self.status.setText("Starting…")

    def _scan_done(self, res):
        self._busy(False)
        meta = res["meta"]
        with self._files_lock:   # keep just the two scans being compared (see _files_of)
            self._files.clear()
            if res["prev_files"] is not None and meta["prev"]:
                self._files[meta["prev"]] = res["prev_files"]
            self._files[meta["id"]] = res["files"]
        self.refresh(select_id=meta["id"])
        self._show_compact_pane("changes")
        s = meta.get("summary")
        slow = (f"The fast scanner stopped ({meta['engine_error']}), so this scan used the slower built-in one. "
                if meta.get("engine_error") else "")
        skipped = scan_note(meta.get("cloud", 0), meta.get("ignored", 0))
        if s is None:
            self.banner.show_message("warn" if slow else "success", f"Saved — {fmt_int(meta['files'])} files logged",
                                     "This is the first scan of this folder. Scan it again later to see what changed. "
                                     + skipped + slow)
        else:
            total = s["added"] + s["removed"] + s["modified"] + s["moved"]
            self.banner.show_message(
                "warn" if (total or slow) else "success",
                f"{fmt_int(total)} changes since the previous scan" if total else "No changes since the previous scan",
                (f"{fmt_int(s['added'])} added · {fmt_int(s['removed'])} removed · {fmt_int(s['modified'])} modified · "
                 f"{fmt_int(s['moved'])} moved. " if total else "") + skipped + slow)

    # ---- actions --------------------------------------------------------------------

    def _delete(self):
        m = self._sel()
        if m and QMessageBox.question(self, "Delete scan", f"Delete the scan from {when(m['time'])}?\n"
                                      "Your files are not touched.") == QMessageBox.Yes:
            self.snaps.delete(m["id"])
            self._files.pop(m["id"], None)
            self.refresh()

    def _reveal_change(self, row):
        m = self._sel()
        if m:
            rel = row.rel.split("  →  ")[-1]
            path = os.path.join(m["root"], rel.replace("/", os.sep))
            if os.path.exists(path):
                reveal(path)

    def _change_selected(self):
        row, m = self.changes.selected(), self._sel()
        if row is None or m is None:
            self.preview.clear()
            return
        if row.kind == "removed":
            self.preview.clear("This file was removed — it is no longer on disk")
        else:
            rel = row.rel.split("  →  ")[-1]
            self.preview.show_path(os.path.join(m["root"], rel.replace("/", os.sep)))

    def _report(self):
        m = self._sel()
        if not m:
            return
        rows = self.changes.model.rows
        counts = dict(self._counts) or {k: sum(1 for r in rows if r.kind == k) for k in KIND}
        report_cap = 20_000   # a 600,000-row HTML/PDF report is unusable; the totals above stay complete
        shown_rows = sorted(rows, key=lambda r: (KIND_RANK[r.kind], r.rel.lower()))[:report_cap]
        capped = sum(counts.values()) > len(shown_rows)
        base = self.baseline.currentText() if self.baseline.isEnabled() else ""
        folder_name = os.path.basename(m["root"].rstrip("/\\")) or m["root"]   # (no backslash inside an f-string: Python < 3.12)
        rep = R.Report(f"Folder changes — {folder_name}", m["root"])
        rep.text(f"Scanned {when(m['time'], '%A %d %B %Y, %H:%M')}: {fmt_int(m['files'])} files in {fmt_int(m['dirs'])} "
                 f"folders, {fmt_size(m['bytes'])}." + (f"  Compared with: {base}." if base else ""))
        if base:
            rep.tiles([(KIND[k][0], fmt_int(counts[k])) for k in KIND])
        same = sorted((x for x in self.snaps.list() if F._same_path(x["root"], m["root"])), key=lambda x: x["time"])
        rep.heading("This folder over time")
        rep.svg(R.svg_trend([(when(x["time"], "%d %b %H:%M"), x["files"]) for x in same], fmt=fmt_int), 640)
        rep.svg(R.svg_trend([(when(x["time"], "%d %b %H:%M"), x["bytes"]) for x in same], fmt=fmt_size), 640)
        rep.heading("Changes")
        rep.table(["Change", "File", "Size", "Details"],
                  [[KIND[r.kind][0], r.rel, fmt_size(r.size) if r.size is not None else "–", r.detail] for r in
                   shown_rows], ["l", "l", "r", "l"],
                  note=((f"Showing the first {fmt_int(len(shown_rows))} of {fmt_int(sum(counts.values()))} changes — "
                         "export the CSV for the full list. " if capped else "")
                        + (scan_note(m.get("cloud", 0), m.get("ignored", 0)) or ("" if base else "First scan of this folder."))))
        try:
            path = R.ask_and_save(self, rep, f"changes_{when(m['time'], '%Y%m%d_%H%M')}")
        except OSError as e:
            self.banner.show_message("danger", "Could not save the report", str(e))
            return
        if path:
            self.banner.show_message("success", "Report saved", path, [("Open", lambda: open_file(path))])

    def _save_csv(self, default, header, rows):
        path, _ = QFileDialog.getSaveFileName(self, "Export", default, "CSV (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig", errors="backslashreplace") as f:
                w = csv.writer(f)
                w.writerow(header)
                w.writerows(rows)
        except OSError as e:
            self.banner.show_message("danger", "Could not save the file", str(e))
            return
        self.banner.show_message("success", "Exported", path, [("Open", lambda: open_file(path))])

    def _export_log(self):
        m = self._sel()
        if not m:
            return
        try:
            files = self._files_of(m["id"])
        except (OSError, ValueError) as e:
            self.banner.show_message("danger", "Could not read the scan", str(e))
            return
        self._save_csv(f"scan_{when(m['time'], '%Y%m%d_%H%M')}.csv",
                       ["Path", "Size (bytes)", "Modified", "Checksum"],
                       ([rel, s, fmt_mtime(mt), h or ""] for rel, (s, mt, h) in sorted(files.items())))

    def _export_changes(self):
        m = self._sel()
        if m:
            self._save_csv(f"changes_{when(m['time'], '%Y%m%d_%H%M')}.csv", ["Change", "Path", "Size (bytes)", "Details", "Modified"],
                           ([KIND[r.kind][0], r.rel, r.size if r.size is not None else "", r.detail, fmt_mtime(r.mtime)]
                            for r in self.changes.visible_rows()))

    def _export_all_changes(self):
        m = self._sel()
        if not m or not self._last_diff:
            return
        changes, base_id, new_id = self._last_diff
        try:
            old, new = self._files_of(base_id), self._files_of(new_id)
        except (OSError, ValueError) as e:
            self.banner.show_message("danger", "Could not read the scan", str(e))
            return
        rows = build_changes(changes, old, new)
        self._save_csv(f"all_changes_{when(m['time'], '%Y%m%d_%H%M')}.csv",
                       ["Change", "Path", "Size (bytes)", "Details", "Modified"],
                       ([KIND[r.kind][0], r.rel, r.size if r.size is not None else "", r.detail, fmt_mtime(r.mtime)]
                        for r in rows))
