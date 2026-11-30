"""
Application entry point.

    python gui/run_gui.py            start the app
    FilePicker.exe --check           print where the engine is and exit (diagnostics)
"""

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import theme
from .engine import app_dir, find_engine
from .main_window import MainWindow
from .store import Store


def _say(text):
    # A windowed .exe has no console (sys.stdout is None) - the exit code still tells.
    if sys.stdout:
        print(text)


def check():
    """
    Self-test used by the packaging scripts and CI. Exit code 0 = everything works:
      * the bundled/built engine is found and runs,
      * it has the tree/hash commands the analysis tabs use (and gives the same answers as the Python fallback),
      * the Qt pieces needed for reports (SVG + PDF) are present in the bundle.
    """
    import os
    import tempfile

    from . import fscore

    path = find_engine()
    if not path:
        _say("engine: NOT FOUND")
        return 1
    try:
        version = subprocess.run([path, "version"], capture_output=True, text=True, timeout=20).stdout.strip()
    except OSError as e:
        _say(f"engine: {path}\nerror:  {e}")
        return 1
    _say(f"engine:  {path}\nversion: {version}")
    if not version:
        return 1

    ok, _version, _path = fscore.engine_status(refresh=True)
    if not ok:
        _say("analysis: engine is too old for the Compare / Snapshots / Duplicates / Space / Find tabs (needs 2.1+)")
        return 2
    with tempfile.TemporaryDirectory() as d:
        for rel, data in (("a.txt", b"hello"), ("sub/b.txt", b"hello"), ("sub/c.bin", b"x" * 70000)):
            os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
            with open(os.path.join(d, rel), "wb") as f:
                f.write(data)
        fast = fscore.walk(d, use_engine=True)
        slow = fscore.walk(d, use_engine=False)
        rels = sorted(fscore.flatten(slow["dirs"]))
        same_tree = fast["engine"] and fscore.flatten(fast["dirs"]) == fscore.flatten(slow["dirs"])
        same_hash = (fscore.hash_many(d, rels, use_engine=True) == fscore.hash_many(d, rels, use_engine=False)
                     and fscore.hash_many(d, rels, partial=1000, use_engine=True)
                     == fscore.hash_many(d, rels, partial=1000, use_engine=False))
        dupes = fscore.find_duplicates(d)["stats"]["groups"]
    _say(f"analysis: tree {'ok' if same_tree else 'MISMATCH'}, hash {'ok' if same_hash else 'MISMATCH'}, "
         f"duplicates {'ok' if dupes == 1 else 'WRONG'}")
    if not (same_tree and same_hash and dupes == 1):
        return 3
    try:
        from PySide6 import QtSvg  # noqa: F401  (report charts)
        from PySide6.QtGui import QPdfWriter  # noqa: F401  (PDF reports)
    except ImportError as e:
        _say(f"reports: missing Qt module ({e})")
        return 4
    _say("reports:  ok")
    return _check_window()


def _check_window():
    """
    Build the real main window off-screen and draw it. A trimmed bundle that is missing a Qt plugin or library
    (SVG icons, fonts, widgets...) fails here, at packaging time, instead of on a customer's computer.
    """
    import tempfile

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    try:
        app = QApplication(sys.argv[:1])
        app.setWindowIcon(QIcon(str(app_dir() / "assets" / "icon.png")))
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d))
            theme.apply(app, "light")
            window = MainWindow(store)
            window.resize(1100, 700)
            window.show()
            app.processEvents()
            image = window.grab().toImage()
            ok = not image.isNull() and image.width() > 0
            window.close()
            app.processEvents()
    except Exception as e:  # noqa: BLE001 - any failure here means the bundle is broken
        _say(f"window:   FAILED ({type(e).__name__}: {e})")
        return 5
    _say(f"window:   {'ok' if ok else 'FAILED (blank)'}")
    return 0 if ok else 5


def main():
    if "--check" in sys.argv:
        return check()
    # Heavy background work (parsing 600,000 files) is Python code too and competes with the window for the
    # interpreter lock. Switching more often keeps scrolling and buttons responsive while a scan runs.
    sys.setswitchinterval(0.001)
    app = QApplication(sys.argv)
    app.setOrganizationName("FilePicker")
    app.setApplicationName("FilePicker")  # decides where settings/history are stored
    app.setWindowIcon(QIcon(str(app_dir() / "assets" / "icon.png")))
    store = Store()
    theme.apply(app, store.load_settings()["ui"].get("theme", "system"))
    window = MainWindow(store)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
