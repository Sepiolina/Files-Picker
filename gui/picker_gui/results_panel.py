"""
Right side of the Run page - the preview workspace.

    Idle      onboarding: intro + three steps that tick themselves off + shortcuts
    Running   "Exporting…" · live counts · Cancel, with a thin progress bar
    Finished  banner (what happened + next actions)
              stat tiles (the numbers)
              one results card: [Files | Names] tabs · search · table

The banner never repeats the numbers in the tiles - it says what happened and
what you can do next; the tiles carry the figures.
"""

import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QFrame, QGridLayout, QHeaderView, QProgressBar, QSizePolicy,
                               QStackedWidget, QTabBar, QTableView, QVBoxLayout, QWidget)

from .delegates import PathDelegate, TagsDelegate
from .models import FilesModel, FilterProxy, NamesModel
from .util import fmt_duration, fmt_int, fmt_size
from .widgets import Banner, Checklist, ElidedLabel, Panel, StatTile, button, hbox, label, search_field


def make_table(model):
    proxy = FilterProxy()
    proxy.setSourceModel(model)
    view = QTableView()
    view.setModel(proxy)
    # No sort column at first: rows keep the engine's order (files by path,
    # names in list order). Clicking a header sorts.
    view.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
    view.setSortingEnabled(True)
    view.setTextElideMode(Qt.ElideMiddle)
    view.setSelectionBehavior(QAbstractItemView.SelectRows)
    view.setShowGrid(False)
    view.setWordWrap(False)
    view.setMouseTracking(True)
    view.setFrameShape(QFrame.NoFrame)
    view.verticalHeader().hide()
    view.verticalHeader().setDefaultSectionSize(36)
    view.horizontalHeader().setHighlightSections(False)
    view.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    view.horizontalHeader().setFixedHeight(36)
    view.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    view.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    return view, proxy


class ResultsPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Workspace")
        self.setAttribute(Qt.WA_StyledBackground, True)
        lay = QVBoxLayout(self)
        self._compact = None
        self._tag_widths = [105, 105]

        # Header + progress
        self.title = label("Results", "H2")
        self.status = ElidedLabel("", Qt.ElideRight, "Muted")
        self.file_list_btn = button("Export file list", "download", tooltip="Save every match from the last completed preview")
        self.file_list_btn.hide()
        self.cancel_btn = button("Cancel", "x", tooltip="Stop now (Esc). Nothing is left half-written.")
        self.cancel_btn.hide()
        self.header = hbox(self.title, self.status, self.file_list_btn, self.cancel_btn)
        self.header.setStretch(1, 1)
        lay.addLayout(self.header)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.hide()
        lay.addWidget(self.progress)

        self.banner = Banner()
        lay.addWidget(self.banner)

        # Onboarding (idle) vs. results
        self.stack = QStackedWidget()
        self.checklist = Checklist(
            "Find files by name",
            "Search a folder for every file whose name contains one of your names, "
            "then export them with their folders intact.",
            [("Choose the folder to search", "Browse, paste a path, or drop a folder on the field"),
             ("Add the names to find", "Paste them, or import a .txt / .csv list"),
             ("Preview or export", "Preview shows what matches before anything is copied")])
        self.stack.addWidget(self.checklist)
        self.stack.addWidget(self._build_results())
        lay.addWidget(self.stack, 1)
        self.stack.currentChanged.connect(self._sync_header)
        self._sync_header()
        self._export_started = 0.0
        self._set_compact(True)

    def _build_results(self):
        w = QWidget()
        self._results_layout = QVBoxLayout(w)
        self._results_layout.setContentsMargins(0, 0, 0, 0)

        # Most important first: what matched, then what's missing.
        self.t_matched = StatTile("Matching files", "file", clickable=True)
        self.t_missing = StatTile("Names not found", "alert", clickable=True)
        self.t_size = StatTile("Total size", "archive")
        self.t_checked = StatTile("Files checked", "search")
        self.t_matched.clicked.connect(lambda: self.tabs.setCurrentIndex(0))
        self.t_missing.clicked.connect(self.show_missing)
        self.t_missing.setToolTip("Show the names that found no file")
        self._tiles = (self.t_matched, self.t_missing, self.t_size, self.t_checked)
        self._stats = QGridLayout()
        self._results_layout.addLayout(self._stats)

        # Files table: name first (what people look for), folder muted, matched names as tags.
        self.files_model = FilesModel()
        self.files_view, self.files_proxy = make_table(self.files_model)
        self.files_view.setItemDelegateForColumn(0, PathDelegate(self.files_view))
        self.files_view.setItemDelegateForColumn(2, TagsDelegate(self.files_view))
        self.files_view.setItemDelegateForColumn(3, TagsDelegate(self.files_view))
        h = self.files_view.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        for c in (2, 3):
            h.setSectionResizeMode(c, QHeaderView.Fixed)

        # Names table
        self.names_model = NamesModel()
        self.names_view, self.names_proxy = make_table(self.names_model)
        h = self.names_view.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.Stretch)

        # One card: toolbar (tabs · note · filters) + the active table
        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.addTab("Files")
        self.tabs.addTab("Names")
        self.files_note = label("", "Hint")
        self.only_missing = QCheckBox("Only not found")
        self.only_missing.toggled.connect(
            lambda on: self.names_proxy.set_predicate((lambda r: r["count"] == 0) if on else None))
        self.filter = search_field("Filter…", self._apply_filter)
        self._toolbar = QGridLayout()
        self._toolbar.setColumnStretch(1, 1)

        self.tables = QStackedWidget()
        self.tables.addWidget(self.files_view)
        self.tables.addWidget(self.names_view)
        self.tabs.currentChanged.connect(self._on_tab)

        card = Panel(margins=(0, 0, 0, 8))  # bottom gap keeps the table inside the rounded corners
        card.lay.addLayout(self._toolbar)
        card.lay.addWidget(self.tables, 1)
        self._results_layout.addWidget(card, 1)
        self._on_tab(0)
        return w

    def _set_compact(self, compact):
        if self._compact == compact:
            return
        self._compact = compact
        self.layout().setContentsMargins(*((14, 12, 14, 12) if compact else (24, 22, 24, 22)))
        self.layout().setSpacing(8 if compact else 14)
        self._results_layout.setSpacing(8 if compact else 14)
        columns = 2 if compact else 4
        self._stats.setSpacing(6 if compact else 12)
        for i, (tile, caption) in enumerate(zip(self._tiles, ("Matches", "Missing", "Total size", "Checked"))):
            self._stats.removeWidget(tile)
            tile.set_compact(compact, caption)
            self._stats.addWidget(tile, *divmod(i, columns))
            self._stats.setColumnStretch(i, 1 if i < columns else 0)
        self.banner.set_compact(compact)

        self._toolbar.setContentsMargins(*((10, 6, 10, 6) if compact else (12, 10, 12, 10)))
        self._toolbar.setSpacing(6 if compact else 10)
        for widget in (self.tabs, self.files_note, self.only_missing, self.filter):
            self._toolbar.removeWidget(widget)
        self._toolbar.addWidget(self.tabs, 0, 0)
        self._toolbar.addWidget(self.files_note, 0, 1)
        self._toolbar.addWidget(self.only_missing, 0, 1, Qt.AlignRight)
        if compact:
            self.filter.setMinimumWidth(0)
            self.filter.setMaximumWidth(16_777_215)
            self._toolbar.addWidget(self.filter, 1, 0, 1, 2)
        else:
            self.filter.setFixedWidth(220)
            self._toolbar.addWidget(self.filter, 0, 2)
        for view in (self.files_view, self.names_view):
            view.verticalHeader().setDefaultSectionSize(31 if compact else 36)
            view.horizontalHeader().setFixedHeight(31 if compact else 36)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._set_compact(event.size().width() < 620)
        self.checklist.set_compact(event.size().width() < 455)
        self._fit_tag_columns()

    def _fit_tag_columns(self):
        available = self.width() - 2 * self.layout().contentsMargins().left()
        fraction = 0.34 if self.files_view.isColumnHidden(3) else 0.25
        limit = max(90, int(available * fraction))
        for column, hint in enumerate(self._tag_widths, 2):
            self.files_view.setColumnWidth(column, min(hint, limit))

    def _on_tab(self, index):
        self.tables.setCurrentIndex(index)
        self.only_missing.setVisible(index == 1)
        self.files_note.setVisible(index == 0 and bool(self.files_note.text()))
        self.filter.setPlaceholderText("Filter files…" if index == 0 else "Filter names…")
        self._apply_filter(self.filter.text())

    def _apply_filter(self, text):
        (self.files_proxy if self.tabs.currentIndex() == 0 else self.names_proxy).setFilterFixedString(text)

    def _sync_header(self, *_):
        # The onboarding has its own title; "Results" only makes sense once there are some.
        visible = self.stack.currentIndex() == 1 or self.progress.isVisible()
        for w in (self.title, self.status):
            w.setVisible(visible)
        for i in range(self.stack.count()):
            policy = QSizePolicy.Expanding if i == self.stack.currentIndex() else QSizePolicy.Ignored
            self.stack.widget(i).setSizePolicy(policy, policy)

    # ---- idle state ----------------------------------------------------------------

    def set_checklist(self, has_folder, has_names):
        self.checklist.set_done([has_folder, has_names, False])

    # ---- run lifecycle ----------------------------------------------------------------

    def begin(self, command):
        self.banner.hide()
        self.file_list_btn.hide()
        self.title.setText("Previewing…" if command == "scan" else "Exporting…")
        self.status.setText("Starting")
        self.progress.setRange(0, 0)  # indeterminate while scanning
        self.progress.show()
        self.cancel_btn.show()
        self.cancel_btn.setEnabled(True)
        self._sync_header()

    def on_progress(self, ev):
        if ev["phase"] == "scan":
            self.status.setText(f"{fmt_int(ev.get('checked'))} files checked · "
                                f"{fmt_int(ev.get('matched'))} matching")
            return
        if not self._export_started:
            self._export_started = time.monotonic()
        done, total = ev.get("bytes", 0), max(ev.get("totalBytes", 0), 1)
        self.progress.setRange(0, 1000)
        self.progress.setValue(int(done * 1000 / total))
        text = (f"{fmt_int(ev.get('files'))} of {fmt_int(ev.get('totalFiles'))} files · "
                f"{fmt_size(done)} of {fmt_size(total)}")
        elapsed = time.monotonic() - self._export_started
        if done and elapsed > 2:
            remaining = (total - done) / (done / elapsed)
            text += f" · about {fmt_duration(remaining * 1000)} left"
        self.status.setText(text)

    def on_preview(self, ev):
        self.stack.setCurrentIndex(1)
        self.t_matched.set(fmt_int(ev["matched"]), None if ev["matched"] else "danger")
        self.t_missing.set(fmt_int(ev["notFound"]), "danger" if ev["notFound"] else None)
        self.t_size.set(fmt_size(ev["totalBytes"]))
        self.t_checked.set(fmt_int(ev["checked"]))
        self.files_model.set_rows(ev["files"])
        self.names_model.set_rows(ev["names"])
        # "Assigned to" only adds information when a file matched several names.
        multi = any(len(f["matched"]) > 1 for f in ev["files"])
        self.files_view.setColumnHidden(3, not multi)
        self._tag_widths = [max(90, self.files_view.sizeHintForColumn(c)) for c in (2, 3)]
        self._fit_tag_columns()
        self.files_note.setText(f"First {fmt_int(len(ev['files']))} shown" if ev["truncated"] else "")
        self.files_note.setVisible(self.tabs.currentIndex() == 0 and ev["truncated"])
        self.tabs.setTabText(0, f"Files  {fmt_int(ev['matched'])}")
        self.tabs.setTabText(1, f"Names  {fmt_int(len(ev['names']))}")

    def end(self):
        self.progress.hide()
        self.cancel_btn.hide()
        self.title.setText("Results")
        self.status.setText("")
        self._export_started = 0.0
        self._sync_header()

    def show_missing(self):
        self.tabs.setCurrentIndex(1)
        self.only_missing.setChecked(True)
