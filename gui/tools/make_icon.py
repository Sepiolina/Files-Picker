"""
Regenerate the app icon (gui/assets/icon.png + icon.ico) from code, so it
matches the logo mark in the top bar. Run:  python gui/tools/make_icon.py
"""

from pathlib import Path
import struct

from PySide6.QtCore import QBuffer, QIODevice, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter

ACCENT = "#4F46E5"
OUT = Path(__file__).resolve().parent.parent / "assets"
ICO_SIZES = (16, 32, 48, 256)


def draw(size):
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(ACCENT))
    margin = size * 0.06
    rect = QRectF(margin, margin, size - 2 * margin, size - 2 * margin)
    p.drawRoundedRect(rect, size * 0.22, size * 0.22)
    font = QFont("Segoe UI, Inter, DejaVu Sans")
    font.setPixelSize(int(size * 0.58))
    font.setWeight(QFont.Bold)
    p.setFont(font)
    p.setPen(QColor("white"))
    p.drawText(rect, Qt.AlignCenter, "F")
    p.end()
    return img


def _png_bytes(img):
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def write_ico(path, sizes=ICO_SIZES):
    """Write a PNG-compressed multi-resolution ICO (Vista+ standard, ~10 KB vs ~270 KB BMP)."""
    frames = [(s, _png_bytes(draw(s))) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(frames))
    offset = 6 + 16 * len(frames)
    entries = []
    for size, data in frames:
        dim = 0 if size >= 256 else size
        entries.append(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset))
        offset += len(data)
    Path(path).write_bytes(header + b"".join(entries) + b"".join(data for _, data in frames))


if __name__ == "__main__":
    app = QGuiApplication([])
    OUT.mkdir(exist_ok=True)
    draw(256).save(str(OUT / "icon.png"))
    write_ico(OUT / "icon.ico")
    print("wrote", OUT / "icon.png", "and", OUT / "icon.ico")
