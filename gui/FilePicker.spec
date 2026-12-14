# -*- mode: python ; coding: utf-8 -*-
#
# PyInstaller recipe shared by package.ps1 (Windows) and package.sh (macOS / Linux).
#
# Why a spec file: PyInstaller bundles every Qt plugin and every library those plugins need, which is far more
# than this app uses. It only imports QtCore, QtGui, QtWidgets and QtSvg - and those four need nothing but
# each other. Qt Quick / Qml / Pdf / Network / VirtualKeyboard, the software OpenGL renderer, Qt's own
# translations and the exotic platform plugins only come along because some optional plugin links to them.
# They are filtered out below. The packaging scripts end with `FilePicker --check`, which builds the real
# main window off-screen, so a filter that removes too much fails the packaging step instead of shipping.
#
# Environment: PICKER_ONEDIR=1 builds a folder instead of a single file (macOS always uses a folder: .app).

import os
import re
import sys

GUI = os.path.abspath(SPECPATH)          # this file lives in gui/
WIN = sys.platform == "win32"
MAC = sys.platform == "darwin"
ONEDIR = MAC or os.environ.get("PICKER_ONEDIR") == "1"

ENGINE = os.path.join(GUI, "bin", "picker.exe" if WIN else "picker")
ICON = os.path.join(GUI, "assets", "icon.ico") if WIN else None
if not os.path.isfile(ENGINE):
    raise SystemExit(f"engine not found: {ENGINE} (run build.ps1 / build.sh first)")

# --- what to leave out -------------------------------------------------------------------------------------------
# Matched against the path inside the bundle, with "/" separators, case-insensitively.
_QT_UNUSED = ("Quick|QuickWidgets|QuickControls2|Qml|QmlMeta|QmlModels|QmlWorkerScript|QmlCore|Pdf|PdfWidgets|PdfQuick|"
              "Network|VirtualKeyboard|VirtualKeyboardQml|OpenGL|OpenGLWidgets|Designer|DesignerComponents|Help|"
              "Test|Sql|Multimedia|MultimediaWidgets|Positioning|Location|Sensors|WebChannel|WebEngineCore|"
              "WebEngineWidgets|WebSockets|Charts|DataVisualization|3DCore|3DRender|Bluetooth|Nfc|SerialPort|"
              "RemoteObjects|Scxml|StateMachine|TextToSpeech|SpatialAudio|ShaderTools|Concurrent|PrintSupport")
DROP = re.compile("|".join([
    # unused Qt libraries and their Python bindings (libQt6Quick.so.6, Qt6Quick.dll, QtQuick.framework, QtQuick.pyd)
    rf"(^|/)(lib)?Qt6?(?:{_QT_UNUSED})(?:[.\-_/]|$)",
    # software OpenGL / Direct3D shader compiler: the app draws with Qt's raster engine
    r"(^|/)(opengl32sw|d3dcompiler_47|dxcompiler|dxil)\.dll$",
    # Qt's own translated strings (the app's text is English) and QML modules
    r"(^|/)translations/[^/]*\.qm$",
    r"(^|/)qml/",
    # plugins nothing here loads
    r"(^|/)plugins/(generic|networkinformation|tls|egldeviceintegrations|xcbglintegrations|qmltooling|sqldrivers|"
    r"multimedia|printsupport|position|sensors|geoservices|texttospeech|webview|designer|scenegraph|renderers)/",
    r"(^|/)plugins/platforminputcontexts/[^/]*virtualkeyboard",
    r"(^|/)plugins/platforms/(lib)?q(?:eglfs|linuxfb|minimalegl|vkkhrdisplay|vnc|direct2d)(?:[.\-_]|$)",
    r"(^|/)plugins/imageformats/(lib)?q(?:pdf|tga|tiff|wbmp|icns)(?:\.|$)",
    # OpenSSL: the app makes no network calls and only hashes with md5/sha1/sha256,
    # which Python's hashlib already serves via built-in _md5/_sha1/_sha256 modules.
    r"(^|/)(libcrypto|libssl)[^/]*\.(dll|so(\.\d+)*|dylib)$",
    r"(^|/)_(hashlib|ssl)\.(pyd|so)$",
]), re.IGNORECASE)

_VCREDIST = {
    "msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "msvcp140_codecvt_ids.dll",
    "vcruntime140.dll", "vcruntime140_1.dll",
}


def keep(entry):
    return not DROP.search(entry[0].replace("\\", "/"))


def dedupe_vcredist(binaries):
    """Keep a single root-level copy of each VC++ runtime DLL instead of duplicates in PySide6/ and shiboken6/."""
    if not WIN:
        return binaries
    # Prefer any copy already at the bundle root (e.g. Python's VCRUNTIME140*.dll).
    root_dlls = {}
    for dest, src, kind in binaries:
        norm = dest.replace("\\", "/")
        base = norm.lower()
        if "/" not in norm and base in _VCREDIST:
            root_dlls[base] = (dest, src, kind)
    out = []
    seen = set(root_dlls)
    for dest, src, kind in binaries:
        norm = dest.replace("\\", "/")
        base = norm.rsplit("/", 1)[-1].lower()
        if base in _VCREDIST:
            if "/" not in norm:
                out.append((dest, src, kind))
            elif base not in seen:
                seen.add(base)
                # Hoist one copy (e.g. MSVCP140.dll) to bundle root so both PySide6 and shiboken6 share it.
                out.append((norm.rsplit("/", 1)[-1], src, kind))
            continue
        out.append((dest, src, kind))
    return out


# Standard-library pieces the app never uses (kept small: anything imported lazily would only show up at run time).
EXCLUDES = [
    "tkinter", "unittest", "pydoc", "doctest", "lib2to3", "distutils", "setuptools", "pkg_resources",
    "test", "xmlrpc", "curses", "sqlite3",
    # OpenSSL / networking / email (hashlib falls back to built-in _md5/_sha1/_sha256;
    # keep urllib.parse + ipaddress because pathlib imports them at startup)
    "_hashlib", "_ssl", "ssl", "email", "http", "urllib.request", "urllib.error", "urllib.response",
    "urllib.robotparser", "ftplib", "smtplib", "imaplib", "poplib", "socketserver",
    # Unused compression & archive formats (app/xlsxwriter only use zlib/gzip/zipfile)
    "_lzma", "lzma", "_bz2", "bz2", "tarfile",
    # Unused pure-Python fallback (xlsxwriter uses the C _decimal extension) & process pool (app uses threads)
    "_pydecimal", "multiprocessing", "_multiprocessing", "concurrent.futures.process",
    # Unused debugging / stats helpers (keep argparse: shibokensupport imports it)
    "statistics", "pdb", "bdb", "difflib",
]
# Python bindings for the Qt modules above; the hook would otherwise bundle them with their libraries.
EXCLUDES += [f"PySide6.Qt{m}" for m in
             ("Network", "Qml", "Quick", "QuickWidgets", "Pdf", "PdfWidgets", "OpenGL", "OpenGLWidgets", "Sql",
              "Multimedia", "MultimediaWidgets", "WebEngineCore", "WebEngineWidgets", "PrintSupport", "Test",
              "Concurrent", "Designer", "Help", "Charts", "Bluetooth", "Positioning", "Sensors", "WebSockets")]

a = Analysis(
    [os.path.join(GUI, "run_gui.py")],
    pathex=[GUI],
    binaries=[(ENGINE, "bin")],                                       # -> <bundle>/bin/picker(.exe)
    datas=[(os.path.join(GUI, "assets", "icon.png"), "assets")],      # -> <bundle>/assets/icon.png
    excludes=EXCLUDES,
    noarchive=False,
)
removed = [e[0] for e in a.binaries + a.datas if not keep(e)]
a.binaries = dedupe_vcredist([e for e in a.binaries if keep(e)])
a.datas = [e for e in a.datas if keep(e)]
print(f"FilePicker.spec: left out {len(removed)} unused files")

pyz = PYZ(a.pure)

if ONEDIR:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="FilePicker", console=False, icon=ICON, upx=False)
    coll = COLLECT(exe, a.binaries, a.datas, name="FilePicker", upx=False)
    if MAC:
        app = BUNDLE(coll, name="FilePicker.app", icon=None, bundle_identifier=None)
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="FilePicker", console=False, icon=ICON, upx=False)
