"""Resize the main window and switch tabs through the real title bar."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:  # pragma: no cover
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class ResponsiveWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_every_tab_can_be_reached_while_resizing(self):
        from picker_gui.main_window import MainWindow
        from picker_gui.store import Store

        with tempfile.TemporaryDirectory() as root:
            window = MainWindow(Store(root))
            try:
                window.set_theme("light")
                window.show()
                window.nav.tabs["snapshots"].set_badge(4199)
                for size in ((1440, 900), (720, 520), (1024, 768), (800, 600), (1440, 900)):
                    window.resize(*size)
                    self.settle()
                    with self.subTest(size=size):
                        self.assertEqual((window.width(), window.height()), size)
                        for key, tab in window.nav.tabs.items():
                            with self.subTest(tab=key):
                                self.assertEqual(tab.visibleRegion().boundingRect(), tab.rect())
                                self.assertGreaterEqual(tab.width(), tab.minimumSizeHint().width())
                                QTest.mouseClick(tab, Qt.LeftButton)
                                self.settle()
                                self.assertIs(window.pages.currentWidget(), window.page_widgets[key])
                                self.assertTrue(tab.isChecked())
                        for action in (window.scan_btn, window.theme_btn):
                            self.assertEqual(action.visibleRegion().boundingRect(), action.rect())
            finally:
                window.close()
                window._save_timer.stop()
                window.deleteLater()
                self.settle()

    def settle(self):
        for _ in range(5):
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
