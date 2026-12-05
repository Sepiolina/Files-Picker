"""Browse exports and reuse the settings from a selected run."""

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QGridLayout, QHeaderView,
                               QMessageBox, QScrollArea, QSizePolicy, QStackedWidget,
                               QTableView, QVBoxLayout, QWidget)

from . import options as O
from .delegates import PathDelegate, StatusDelegate
from .models import FilterProxy, HistoryModel
from .util import fmt_duration, fmt_int, fmt_size, open_file, reveal
from .widgets import EmptyState, Panel, button, hbox, label, search_field, set_tone


class _FilterEmptyState(EmptyState):
    BODY_W = 235


class HistoryPage(QWidget):
    load_requested = Signal(dict)
    rerun_requested = Signal(dict)
    count_changed = Signal(int)

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.setObjectName("Page")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.store = store

        self.model = HistoryModel(self)
        self.proxy = FilterProxy(self)
        self.proxy.setSourceModel(self.model)
        self.search = search_field("Search folders and outputs…", self._filter)
        self.search.setAccessibleName("Search history")
        self.status_filter = QComboBox()
        self.status_filter.setAccessibleName("Filter by status")
        self.status_filter.addItem("All statuses", None)
        for status, (name, _) in HistoryModel.STATUS.items():
            self.status_filter.addItem(name, status)
        self.status_filter.currentIndexChanged.connect(self._filter)
        self.clear_btn = button("Clear history", "trash", "Danger")
        self.clear_btn.clicked.connect(self._clear_all)

        v = self.view = QTableView()
        v.setModel(self.proxy)
        v.setSortingEnabled(True)
        v.sortByColumn(0, Qt.DescendingOrder)
        v.setSelectionBehavior(QAbstractItemView.SelectRows)
        v.setSelectionMode(QAbstractItemView.SingleSelection)
        v.setShowGrid(False)
        v.setWordWrap(False)
        v.setMouseTracking(True)
        v.setFrameShape(QFrame.NoFrame)
        v.verticalHeader().hide()
        v.verticalHeader().setDefaultSectionSize(44)
        v.setItemDelegateForColumn(1, PathDelegate(v))
        v.setItemDelegateForColumn(7, StatusDelegate(v))
        header = v.horizontalHeader()
        header.setFixedHeight(36)
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setHighlightSections(False)
        header.moveSection(header.visualIndex(1), 0)
        for column in (2, 4, 5, 6):
            v.hideColumn(column)
        for column in (0, 3, 7):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        v.doubleClicked.connect(self._load)
        v.selectionModel().selectionChanged.connect(self._update_details)

        self.results = label("", "Hint")
        self.table_panel = table = Panel(margins=(2, 14, 2, 4))
        table.lay.addLayout(hbox(label("Exports", "H2"), None, self.results, margins=(14, 0, 14, 6)))
        filters = hbox(self.search, self.status_filter, margins=(14, 6, 14, 12))
        filters.setStretch(0, 1)
        table.lay.addLayout(filters)
        self.table_stack = QStackedWidget()
        self.table_stack.addWidget(v)
        self.table_stack.addWidget(_FilterEmptyState("No matching exports", "Try another search or status.",
                                              "search", "Reset filters", self._reset_filters))
        table.lay.addWidget(self.table_stack, 1)
        self.details_btn = button("View details")
        self.details_btn.clicked.connect(lambda: self._show_details(True))
        table.lay.addLayout(hbox(None, self.details_btn, margins=(14, 8, 14, 4)))
        self.details_btn.hide()
        self._details_open = False

        self.details = Panel(margins=(16, 14, 16, 14))
        self.details.setMinimumWidth(345)
        self.details.setMaximumWidth(450)
        self.details.lay.setSpacing(12)
        self.d_status = label("", "Chip")
        self.d_status.setTextFormat(Qt.PlainText)
        self.back_btn = button("Back to exports", kind="Small")
        self.back_btn.clicked.connect(lambda: self._show_details(False))
        self.details.lay.addLayout(hbox(label("Export details", "H2"), None, self.d_status, self.back_btn))
        self.back_btn.hide()

        self.detail_stack = QStackedWidget()
        self.detail_stack.addWidget(QWidget())
        self.detail_stack.addWidget(self._detail_content())
        self.details.lay.addWidget(self.detail_stack, 1)
        self.d_empty = label("Select an export to view its details.", "Muted", wrap=True)
        self.d_empty.setAlignment(Qt.AlignCenter)
        empty_layout = QVBoxLayout(self.detail_stack.widget(0))
        empty_layout.addWidget(self.d_empty)

        content = QWidget()
        panes = hbox(table, self.details, spacing=12)
        panes.setStretch(0, 3)
        panes.setStretch(1, 2)
        content.setLayout(panes)

        self.stack = QStackedWidget()
        self.stack.addWidget(EmptyState("No exports yet", "Exports from the Run tab will appear here.", "history"))
        self.stack.addWidget(content)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(14)
        lay.addLayout(hbox(label("History", "H1"), None, self.clear_btn))
        lay.addWidget(self.stack, 1)
        self.refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = event.size().width() < 880
        margins = (16, 12, 16, 12) if compact else (28, 24, 28, 24)
        self.layout().setContentsMargins(*margins)
        self._sync_panes()

    def _show_details(self, opened):
        self._details_open = opened
        self._sync_panes()
        if opened:
            self.back_btn.setFocus()
        else:
            self.view.setFocus()

    def _sync_panes(self):
        compact = self.width() < 880
        self.table_panel.setVisible(not compact or not self._details_open)
        self.details.setVisible(not compact or self._details_open)
        self.details_btn.setVisible(compact)
        self.back_btn.setVisible(compact)
        self.details.setMaximumWidth(16777215 if compact else 450)

    def _detail_content(self):
        section = QWidget()
        section_layout = QVBoxLayout(section)
        section_layout.setContentsMargins(0, 0, 0, 0)
        section_layout.setSpacing(12)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        scroll.setWidget(body)
        body.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 6, 0)
        layout.setSpacing(10)
        self.d_time = label("", "Muted")
        layout.addWidget(self.d_time)

        fields = (("source", "Source folder"), ("output", "Output"), ("files", "Exported"),
                  ("names", "Matches"), ("rules", "Matching rules"), ("message", "Message"))
        self.d_fields = {}
        for key, name in fields:
            heading = label(name, "FieldLabel")
            value = label("", wrap=True)
            value.setTextFormat(Qt.PlainText)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            value.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            field = QWidget()
            field_layout = QVBoxLayout(field)
            field_layout.setContentsMargins(0, 0, 0, 0)
            field_layout.setSpacing(3)
            field_layout.addWidget(heading)
            field_layout.addWidget(value)
            self.d_fields[key] = (field, value)
            layout.addWidget(field)
        layout.addStretch(1)
        section_layout.addWidget(scroll, 1)

        self.btn_show = button("Show output", "folder")
        self.btn_report = button("Open report", "file-text")
        self.btn_load = button("Load settings", "sliders", tooltip="Copy this export's settings into Run")
        self.btn_rerun = button("Run again", "refresh", "Primary", tooltip="Load the settings and start exporting")
        self.btn_delete = button("Delete run", "trash", "Danger", tooltip="Remove this run from history")
        self.btn_show.clicked.connect(self._show_output)
        self.btn_report.clicked.connect(self._open_report)
        self.btn_load.clicked.connect(self._load)
        self.btn_rerun.clicked.connect(self._rerun)
        self.btn_delete.clicked.connect(self._delete)

        actions = QGridLayout()
        actions.setHorizontalSpacing(8)
        actions.setVerticalSpacing(8)
        actions.setColumnStretch(0, 1)
        actions.setColumnStretch(1, 1)
        for index, action in enumerate((self.btn_show, self.btn_report, self.btn_load, self.btn_rerun)):
            actions.addWidget(action, index // 2, index % 2)
        section_layout.addLayout(actions)
        section_layout.addWidget(self.btn_delete, 0, Qt.AlignLeft)
        return section

    def refresh(self):
        selected = self._selected()
        runs = self.store.history()
        self.model.set_rows(runs)
        self.stack.setCurrentIndex(1 if runs else 0)
        if not runs:
            self._details_open = False
        self._sync_panes()
        self.clear_btn.setVisible(bool(runs))
        if not runs:
            self._reset_filters()
        self._update_results(selected["id"] if selected else None)
        self.count_changed.emit(len(runs))

    def _filter(self, *_):
        selected = self._selected()
        status = self.status_filter.currentData()
        self.proxy.setFilterFixedString(self.search.text().strip())
        self.proxy.set_predicate((lambda run: run["status"] == status) if status else None)
        self._update_results(selected["id"] if selected else None)

    def _reset_filters(self):
        self.search.clear()
        self.status_filter.setCurrentIndex(0)

    def _update_results(self, selected_id):
        total = self.model.rowCount()
        shown = self.proxy.rowCount()
        count = fmt_int(shown) if shown == total else f"{fmt_int(shown)} of {fmt_int(total)}"
        self.results.setText(f"{count} export{'s' if total != 1 else ''}")
        self.table_stack.setCurrentIndex(0 if shown else 1)

        if shown:
            for row, run in enumerate(self.model.rows):
                if run["id"] == selected_id:
                    index = self.proxy.mapFromSource(self.model.index(row, 1))
                    if index.isValid():
                        self.view.setCurrentIndex(index)
                        self._update_details()
                        return
                    break
            self.view.setCurrentIndex(self.proxy.index(0, 1))
        self._update_details()

    def _selected(self):
        rows = self.view.selectionModel().selectedRows()
        return self.model.rows[self.proxy.mapToSource(rows[0]).row()] if rows else None

    def _update_details(self, *_):
        run = self._selected()
        self.details_btn.setEnabled(bool(run))
        self.d_status.setVisible(bool(run))
        self.detail_stack.setCurrentIndex(1 if run else 0)
        if not run:
            return
        job, summary = O.merged_job(run["job"]), run["summary"]
        output = job["output"]
        status, tone = HistoryModel.STATUS.get(run["status"], (run["status"], None))
        self.d_status.setText(status)
        set_tone(self.d_status, tone)
        self.d_time.setText(f"{datetime.fromtimestamp(run['time']):%d %B %Y, %H:%M}")

        fields = {
            "source": job["source"],
            "output": f"{output['path']}  ({O.label(O.OUTPUT_TYPES, output['type'])})" if output["path"] else "",
            "files": f"{fmt_int(summary.get('exported'))} files · {fmt_size(summary.get('bytes'))} · "
                     f"{fmt_duration(summary.get('elapsedMs'))}",
            "names": f"{fmt_int(summary.get('names'))} names · {fmt_int(summary.get('matched'))} matching files · "
                     f"{fmt_int(summary.get('notFound'))} not found",
            "rules": " · ".join(O.matching_tokens(job["match"])),
            "message": summary.get("message") or "",
        }
        self.d_fields["message"][0].setVisible(bool(fields["message"]))
        for key, value in fields.items():
            field = self.d_fields[key][1]
            field.setText(value or "–")
            field.setToolTip(value)

        self.btn_show.setEnabled(bool(output["path"]) and Path(output["path"]).exists())
        self.btn_report.setEnabled(any(Path(path).exists() for path in summary.get("reports") or []))

    def _load(self, *_):
        run = self._selected()
        if run:
            self.load_requested.emit(self.store.job_for(run))

    def _rerun(self):
        run = self._selected()
        if run:
            self.rerun_requested.emit(self.store.job_for(run))

    def _show_output(self):
        run = self._selected()
        if run:
            path = O.merged_job(run["job"])["output"]["path"]
            if path and Path(path).exists():
                reveal(path)

    def _open_report(self):
        run = self._selected()
        for path in reversed((run or {}).get("summary", {}).get("reports") or []):
            if Path(path).exists():
                open_file(path)
                return

    def _delete(self):
        run = self._selected()
        if run:
            self.store.remove_run(run["id"])
            self.refresh()

    def _clear_all(self):
        if QMessageBox.question(self, "Clear history", "Remove every run from history?\n"
                                "Your exported files are not touched.") == QMessageBox.Yes:
            self.store.clear_history()
            self.refresh()
