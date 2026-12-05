"""The compared file list and its folder labels stay usable in the desktop window."""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:  # pragma: no cover
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class CompareLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from picker_gui import theme
        cls.app = QApplication.instance() or QApplication([])
        theme.apply(cls.app, "light")

    def setUp(self):
        from picker_gui.main_window import MainWindow
        from picker_gui.store import Store

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.a, self.b = root / "Archive", root / "Working copy"
        self.a.mkdir()
        self.b.mkdir()
        (self.a / "removed.txt").write_text("Old notes", encoding="utf-8")
        (self.b / "added.txt").write_text("New notes", encoding="utf-8")
        self.window = MainWindow(Store(root / "settings"))
        self.window.resize(1040, 680)
        self.window.show_page("compare")
        self.window.show()
        self.page = self.window.compare_page
        self.page.path_a.setText(str(self.a))
        self.page.path_b.setText(str(self.b))
        self.compare()

    def tearDown(self):
        self.window._save_timer.stop()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def compare(self):
        self.page.compare_btn.click()
        deadline = time.monotonic() + 5
        while self.page.is_running() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertFalse(self.page.is_running(), "Comparison worker did not finish")
        self.assertIsNotNone(self.page.result)
        for _ in range(3):
            self.app.processEvents()

    def test_file_list_is_visible_at_minimum_size_and_tile_switches_from_charts(self):
        self.assertEqual(self.page.result_view.value(), "files")
        for widget in (self.page.table.search, self.page.table.view, self.page.report_btn, self.page.export_btn):
            self.assertTrue(widget.isVisibleTo(self.page))
            bottom_right = widget.mapTo(self.window, widget.rect().bottomRight())
            self.assertTrue(self.window.rect().contains(bottom_right), f"{type(widget).__name__} ends at {bottom_right}")
        self.assertGreaterEqual(self.page.table.view.viewport().height(), 72)

        self.page.result_view.buttons["charts"].click()
        self.assertTrue(self.page.donut.isVisibleTo(self.page))
        self.assertFalse(self.page.table.isVisibleTo(self.page))
        self.page.tiles["b_only"].clicked.emit()
        self.assertEqual(self.page.result_view.value(), "files")
        self.assertEqual([row.rel for row in self.page.table.visible_rows()], ["added.txt"])

    def test_swapping_paths_keeps_last_comparison_labels_until_rerun(self):
        self.assertFalse(self.page.input_note.isVisibleTo(self.page))
        self.page.swap_btn.click()
        self.assertEqual(self.page.path_a.text(), str(self.b))
        self.assertEqual(self.page.result_paths["A"].toolTip(), str(self.a))
        self.assertTrue(self.page.input_note.isVisibleTo(self.page))

        self.compare()
        self.assertEqual(self.page.result_paths["A"].toolTip(), str(self.b))
        self.assertEqual(self.page.result_paths["B"].toolTip(), str(self.a))
        self.assertFalse(self.page.input_note.isVisibleTo(self.page))

    def test_comparison_controls_remain_visible_while_resizing(self):
        for width, height in ((720, 520), (800, 600), (1024, 768), (1440, 900)):
            with self.subTest(width=width, height=height):
                self.window.resize(width, height)
                for _ in range(3):
                    self.app.processEvents()
                self.assertEqual((self.window.width(), self.window.height()), (width, height))
                collapsed = self.page.setup_btn.isVisibleTo(self.page)
                if collapsed:
                    self.assertFalse(self.page.controls.isVisibleTo(self.page))
                    self.page.setup_btn.click()
                    self.app.processEvents()
                for widget in (self.page.path_a, self.page.path_b, self.page.mode, self.page.by_name,
                               self.page.skip_hidden, self.page.compare_btn):
                    self.assertTrue(widget.isVisibleTo(self.page))
                    rect = self.window.rect()
                    self.assertTrue(rect.contains(widget.mapTo(self.window, widget.rect().topLeft())))
                    self.assertTrue(rect.contains(widget.mapTo(self.window, widget.rect().bottomRight())))
                if collapsed:
                    self.page.setup_btn.click()
                    self.app.processEvents()
                view = self.page.table.view
                self.assertGreaterEqual(view.columnWidth(1), 160)
                first_row = view.visualRect(self.page.table.proxy.index(0, 0))
                self.assertTrue(view.viewport().visibleRegion().contains(first_row.bottomRight()))


if __name__ == "__main__":
    unittest.main()
