"""Exercise Run's populated layout at the supported minimum window size."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:  # pragma: no cover
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class RunLayoutTests(unittest.TestCase):
    def test_results_and_sticky_actions_fit_on_resize(self):
        from picker_gui.main_window import MainWindow
        from picker_gui.store import Store

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as root:
            window = MainWindow(Store(root))
            run = window.run_page
            results = run.results
            try:
                window.set_theme("light")
                window.resize(720, 520)
                window.show()
                app.processEvents()
                self.assertTrue(results.checklist.isVisible())

                results.on_preview({
                    "matched": 10_001, "notFound": 1, "totalBytes": 312, "checked": 10_002,
                    "truncated": True,
                    "files": [{"path": f"reports/report_2024_{i}.txt", "size": 13,
                               "matched": ["report", "2024"], "assigned": ["report"]}
                              for i in range(24)],
                    "names": [{"name": "report", "count": 24}, {"name": "missing", "count": 0}],
                })
                results.file_list_btn.show()
                results.banner.show_message(None, "Preview ready", "Searched in 0.0s. 1 name found nothing.",
                                            [("Export zip", lambda: None)])
                for width, height in ((720, 520), (800, 600), (1024, 768), (1440, 900), (720, 520)):
                    window.resize(width, height)
                    for i in range(results.tabs.count()):
                        with self.subTest(width=width, tab=i):
                            results.tabs.setCurrentIndex(i)
                            app.processEvents()
                            self.assertEqual(window.size().toTuple(), (width, height))
                            view = results.tables.currentWidget()
                            for widget in (run.preview_btn, run.export_btn, results.file_list_btn,
                                           results.tabs, results.filter, view):
                                self.assertTrue(widget.isVisible())
                                rect = QRect(widget.mapTo(window, QPoint()), widget.size())
                                self.assertTrue(window.rect().contains(rect), rect)
                            self.assertGreaterEqual(view.viewport().height(), view.verticalHeader().defaultSectionSize())
                            self.assertEqual(results.only_missing.isVisible(), i == 1)
            finally:
                window.close()
                window.deleteLater()
                app.processEvents()
