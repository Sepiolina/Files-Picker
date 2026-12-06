"""
Reusable building blocks: surfaces, cards, path pickers, segmented controls,
navigation tabs, banners, empty states...

Colours always come from theme.current / the stylesheet, icons from icons.bind
(so both follow light/dark switching without rebuilding widgets).
"""

from pathlib import Path

from PySide6.QtCore import QEvent, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QBoxLayout, QButtonGroup, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout, QLineEdit,
                               QPlainTextEdit, QPushButton, QSizePolicy, QStackedWidget,
                               QToolButton, QVBoxLayout, QWidget)

from . import icons, theme

# --------------------------------------------------------------------------- #
#  Small helpers                                                                #
# --------------------------------------------------------------------------- #


def label(text, name=None, wrap=False):
    w = QLabel(text)
    if name:
        w.setObjectName(name)
    w.setWordWrap(wrap)
    return w


def set_prop(widget, name, value):
    """Change a style property (e.g. tone="danger") and refresh the stylesheet."""
    widget.setProperty(name, value)
    for w in [widget] + widget.findChildren(QWidget):
        w.style().unpolish(w)
        w.style().polish(w)


def set_tone(widget, tone):
    set_prop(widget, "tone", tone or "")


def hbox(*items, spacing=8, margins=(0, 0, 0, 0)):
    """Row layout. None = stretch, int = fixed gap."""
    lay = QHBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    for it in items:
        if it is None:
            lay.addStretch(1)
        elif isinstance(it, int):
            lay.addSpacing(it)
        elif isinstance(it, QWidget):
            lay.addWidget(it)
        else:
            lay.addLayout(it)
    return lay


def button(text, icon_name=None, kind=None, tooltip=""):
    """QPushButton with an optional theme-aware icon. kind: Primary | Small | Danger | Link."""
    b = QPushButton(text)
    if kind:
        b.setObjectName(kind)
    if icon_name:
        color = {"Primary": "on_accent", "Danger": "danger", "Link": "accent"}.get(kind, "text")
        icons.bind(b, icon_name, color, size=14 if kind == "Small" else 16)
    if tooltip:
        b.setToolTip(tooltip)
    b.setCursor(Qt.PointingHandCursor)
    return b


def search_field(placeholder, on_change):
    """QLineEdit with a leading search icon."""
    box = QLineEdit()
    box.setObjectName("Search")
    box.setPlaceholderText(placeholder)
    box.setClearButtonEnabled(True)
    action = QAction(box)
    icons.bind(action, "search", "faint", size=16)
    box.addAction(action, QLineEdit.LeadingPosition)
    box.textChanged.connect(on_change)
    return box


def icon_label(name, color="muted", size=16):
    w = QLabel()
    w.setFixedSize(size, size)
    icons.bind(w, name, color, size)
    return w


def paint_surface(widget, radius=theme.CARD_RADIUS, shadow=True, fill="surface", hover=False):
    """
    A card surface: soft elevation shadow, fill and 1px hairline border.
    Painted in code (cheap) instead of QGraphicsDropShadowEffect, which would
    re-render the whole card - including a 180k-line editor - on every change.
    """
    p = QPainter(widget)
    p.setRenderHint(QPainter.Antialiasing)
    r = QRectF(widget.rect()).adjusted(1, 1, -1, -3)
    if shadow:
        strength = 2.2 if theme.mode_is_dark else 1.0
        p.setPen(Qt.NoPen)
        for dy, alpha in ((3, 0.020), (2, 0.035), (1, 0.05)):
            p.setBrush(theme.qcolor("shadow", alpha * strength))
            p.drawRoundedRect(r.translated(0, dy), radius, radius)
    p.setBrush(theme.qcolor(fill))
    p.setPen(QPen(theme.qcolor("accent_ring" if hover else "border"), 1))
    p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
    p.end()


# --------------------------------------------------------------------------- #
#  Surfaces                                                                     #
# --------------------------------------------------------------------------- #

class Panel(QFrame):
    """A plain card surface to put any content on (tables, details...)."""

    def __init__(self, margins=(0, 0, 0, 0), shadow=True, parent=None):
        super().__init__(parent)
        self.setObjectName("Panel")
        self._shadow = shadow
        self.lay = QVBoxLayout(self)
        # +2 / +4: keep content inside the painted 1px border and the shadow below it
        self.lay.setContentsMargins(margins[0] + 2, margins[1] + 2, margins[2] + 2, margins[3] + 4)
        self.lay.setSpacing(0)

    def paintEvent(self, _):
        paint_surface(self, shadow=self._shadow)


class ElidedLabel(QLabel):
    """A label that shortens long text with … instead of growing the layout."""

    def __init__(self, text="", mode=Qt.ElideMiddle, name=None):
        super().__init__()
        self._full, self._mode = text, mode
        if name:
            self.setObjectName(name)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(text)

    def setText(self, text):
        self._full = text or ""
        self.setToolTip(self._full)
        self._refresh()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._refresh()

    def _refresh(self):
        super().setText(self.fontMetrics().elidedText(self._full, self._mode, max(self.width(), 20)))


class Card(QFrame):
    """A numbered step: (1) Title ·········· [header widgets]  + body."""

    def __init__(self, step, title, parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(17, 15, 17, 18)  # 16/16 + room for the painted shadow
        outer.setSpacing(12)
        self._step = str(step)
        self.num = label(self._step, "StepNumber")
        self.num.setAlignment(Qt.AlignCenter)
        self.title = label(title, "SectionTitle")
        self.header = hbox(self.num, 2, self.title, None, spacing=8)
        outer.addLayout(self.header)
        self.body = QVBoxLayout()
        self.body.setSpacing(10)
        outer.addLayout(self.body)

    def paintEvent(self, _):
        paint_surface(self)

    def add_to_header(self, widget):
        self.header.addWidget(widget)

    def set_done(self, done):
        """The step number turns into a check mark once the step is complete."""
        self.num.setText("✓" if done else self._step)
        set_prop(self.num, "done", bool(done))


# --------------------------------------------------------------------------- #
#  Inputs                                                                       #
# --------------------------------------------------------------------------- #

class PathField(QWidget):
    """
    Choose a folder or file.

    Empty → a text field with a Browse button (type, paste or drop a path).
    Set   → a compact card: [icon] **name**  parent/path  [Change]
            Click the card to edit the path as text.
    """

    changed = Signal(str)
    FOLDER, SAVE_FILE = "folder", "save"

    def __init__(self, mode, placeholder="", parent=None):
        super().__init__(parent)
        self.setObjectName("PathField")
        self.mode = mode
        self.file_filter = "All files (*)"
        self.default_name = ""
        self.setAcceptDrops(True)

        # Edit mode
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        self.edit.setClearButtonEnabled(True)
        self.edit.textChanged.connect(self.changed)
        self.edit.editingFinished.connect(self._show_display)
        self.browse_btn = button("Browse", "folder")
        self.browse_btn.clicked.connect(self.browse)
        edit_row = QWidget()
        edit_row.setLayout(hbox(self.edit, self.browse_btn))
        edit_row.layout().setStretch(0, 1)

        # Display mode
        self.card = QFrame()
        self.card.setObjectName("PathCard")
        self.card.setCursor(Qt.IBeamCursor)
        self.icon = QLabel()
        self.icon.setFixedSize(16, 16)
        self.name = ElidedLabel("", Qt.ElideRight, "PathName")
        self.name.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.parent_path = ElidedLabel("", Qt.ElideLeft, "Hint")
        change = button("Change", kind="Small")
        change.clicked.connect(self.browse)
        card_lay = hbox(self.icon, 2, self.name, 6, self.parent_path, change, margins=(11, 0, 4, 0))
        card_lay.setStretch(4, 1)  # the parent path takes the spare room, not the button
        self.card.setLayout(card_lay)
        self.card.mouseReleaseEvent = lambda e: self._show_edit()

        self.stack = QStackedWidget()
        self.stack.addWidget(edit_row)
        self.stack.addWidget(self.card)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.stack)
        self.stack.setFixedHeight(theme.CONTROL_H)

    def text(self):
        return self.edit.text().strip()

    def setText(self, t):
        self.edit.setText(t or "")
        self._show_display()

    def browse(self):
        start = self.text() or str(Path.home())
        if self.mode == self.FOLDER:
            path = QFileDialog.getExistingDirectory(self, "Choose folder", start)
        else:
            if not self.text() and self.default_name:
                start = str(Path.home() / self.default_name)
            path, _ = QFileDialog.getSaveFileName(self, "Save as", start, self.file_filter)
        if path:
            self.setText(path)
        return path

    def _show_edit(self):
        self.stack.setCurrentIndex(0)
        self.edit.setFocus()
        self.edit.selectAll()

    def _show_display(self):
        path = self.text()
        if not path:
            self.stack.setCurrentIndex(0)
            return
        p = Path(path)
        is_folder = self.mode == self.FOLDER
        missing = is_folder and not p.is_dir()
        icons.bind(self.icon, "folder" if is_folder else "archive", "danger" if missing else "accent")
        self.name.setText(p.name or path)
        self._fit_name(p.name or path)
        self.parent_path.setText(("Folder not found · " if missing else "") + (str(p.parent) if p.name else ""))
        self.card.setToolTip(path + "\n\nClick to edit")
        set_tone(self.card, "danger" if missing else None)
        self.stack.setCurrentIndex(1)

    def refresh(self):
        if self.stack.currentIndex() == 1:
            self._show_display()

    def _fit_name(self, text):
        # Reserve room for Change as the field gets narrower.
        available = max(0, self.width() - 120)
        self.name.setMinimumWidth(min(self.name.fontMetrics().horizontalAdvance(text) + 6,
                                      int(self.width() * 0.6), available))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.stack.currentIndex() == 1:
            path = self.text()
            self._fit_name(Path(path).name or path)

    # drag & drop: highlight while hovering
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            set_prop(self, "drag", True)

    def dragLeaveEvent(self, e):
        set_prop(self, "drag", False)

    def dropEvent(self, e):
        set_prop(self, "drag", False)
        urls = e.mimeData().urls()
        if urls:
            self.setText(urls[0].toLocalFile())


class Segmented(QFrame):
    """Segmented control. options = [(value, label), ...]"""

    changed = Signal(str)

    def __init__(self, options, parent=None):
        super().__init__(parent)
        self.setObjectName("Segmented")
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        lay = hbox(spacing=2, margins=(3, 3, 3, 3))
        self.buttons = {}
        for value, text in options:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, v=value: self.changed.emit(v))
            self.group.addButton(b)
            self.buttons[value] = b
            lay.addWidget(b)
        self.setLayout(lay)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)

    def value(self):
        for v, b in self.buttons.items():
            if b.isChecked():
                return v
        return next(iter(self.buttons))

    def setValue(self, v):
        if v in self.buttons:
            self.buttons[v].setChecked(True)


class TokenLayout(QLayout):
    """Flow layout for the matching and output summaries."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(6)
        self._items = []

    def addItem(self, item):
        self._items.append(item)
        self.invalidate()

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        if 0 <= i < len(self._items):
            item = self._items.pop(i)
            self.invalidate()
            return item
        return None

    def minimumSize(self):
        return QSize(0, max((item.sizeHint().height() for item in self._items), default=0))

    def sizeHint(self):
        width = sum(item.widget().sizeHint().width() + self.spacing() for item in self._items)
        return QSize(max(0, width - self.spacing()), self.minimumSize().height())

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, width, 0), False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, True)

    def _arrange(self, rect, place):
        x = y = line_height = 0
        for item in self._items:
            size = item.widget().sizeHint()
            width = min(rect.width(), size.width())
            if x and x + width > rect.width():
                x = 0
                y += line_height + self.spacing()
                line_height = 0
            if place:
                item.setGeometry(QRect(rect.x() + x, rect.y() + y, width, size.height()))
            x += width + self.spacing()
            line_height = max(line_height, size.height())
        return y + line_height


class TokenRow(QWidget):
    """Read-only chips summarising collapsed settings. Clickable."""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click to change")
        self.lay = TokenLayout(self)
        self._tokens = None

    def set_tokens(self, tokens):
        if tokens == self._tokens:
            return
        self._tokens = list(tokens)
        while self.lay.count():
            item = self.lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for t in tokens:
            token = label(t, "Token")
            token.setToolTip(t)
            token.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            self.lay.addWidget(token)
        self.updateGeometry()

    def mouseReleaseEvent(self, e):
        self.clicked.emit()


class ListEditor(QPlainTextEdit):
    """Plain-text editor for the name list; dropping a .txt/.csv imports it."""

    fileDropped = Signal(str)

    def canInsertFromMimeData(self, source):
        return source.hasUrls() or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        if source.hasUrls():
            path = source.urls()[0].toLocalFile()
            if path:
                self.fileDropped.emit(path)
                return
        super().insertFromMimeData(source)

    def dragEnterEvent(self, e):
        super().dragEnterEvent(e)
        if e.mimeData().hasUrls():
            set_prop(self, "drag", True)

    def dragLeaveEvent(self, e):
        super().dragLeaveEvent(e)
        set_prop(self, "drag", False)

    def dropEvent(self, e):
        set_prop(self, "drag", False)
        super().dropEvent(e)


# --------------------------------------------------------------------------- #
#  Navigation                                                                   #
# --------------------------------------------------------------------------- #

class NavTab(QPushButton):
    """Title-bar navigation tab: icon + text (+ optional count badge)."""

    def __init__(self, text, icon_name, parent=None):
        super().__init__(text, parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName(text)
        self._title = text
        self._compact = False
        self._icon_name = icon_name
        self._badge = ""
        self._badge_width = 0
        self.toggled.connect(self._recolor)
        self._recolor(False)

    def _recolor(self, checked):
        icons.bind(self, self._icon_name, "text" if checked else "muted", size=15)

    def set_badge(self, n):
        self._badge = (str(n) if n < 1000 else "999+") if n else ""
        self._badge_width = max(18, QFontMetrics(self._badge_font()).horizontalAdvance(self._badge) + 10)
        self.setAccessibleDescription(f"{n:,}" if n else "")
        self._update_badge_padding()
        self.updateGeometry()
        self.update()

    def set_compact(self, compact):
        if compact != self._compact:
            self._compact = compact
            self.setText("" if compact else self._title)
            self._update_badge_padding()

    def expanded_width(self):
        width = self.sizeHint().width()
        if self._compact:
            width += self.fontMetrics().size(Qt.TextShowMnemonic, self._title).width()
            if self._badge:
                width += self._badge_width + 6  # badge padding in excess of the normal 8 px inset
        return width

    def _update_badge_padding(self):
        self.setStyleSheet(f"padding-right: {self._badge_width + 14}px;" if self._badge and not self._compact else "")

    def _badge_font(self):
        font = QFont(self.font())
        font.setPixelSize(11)
        font.setBold(True)
        return font

    def paintEvent(self, e):
        super().paintEvent(e)
        if self._compact or not self._badge:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(self._badge_font())
        w = self._badge_width
        r = QRectF(self.width() - w - 10, (self.height() - 16) / 2, w, 16)
        p.setPen(Qt.NoPen)
        p.setBrush(theme.qcolor("border"))
        p.drawRoundedRect(r, 8, 8)
        p.setPen(theme.qcolor("muted"))
        p.drawText(r, Qt.AlignCenter, self._badge)


class NavTabs(QWidget):
    """Exclusive group of NavTabs. changed(value) when the user switches."""

    changed = Signal(str)

    def __init__(self, options, parent=None):  # options: [(value, text, icon_name)]
        super().__init__(parent)
        self.setObjectName("NavTabs")
        self.group = QButtonGroup(self)
        self.tabs = {}
        lay = hbox(spacing=2)
        for value, text, icon_name in options:
            t = NavTab(text, icon_name)
            t.clicked.connect(lambda _=False, v=value: self.changed.emit(v))
            self.group.addButton(t)
            self.tabs[value] = t
            lay.addWidget(t)
        self.setLayout(lay)

    def setValue(self, v):
        self.tabs[v].setChecked(True)

    def expanded_width(self):
        return sum(tab.expanded_width() for tab in self.tabs.values()) + self.layout().spacing() * (len(self.tabs) - 1)

    def set_compact(self, compact):
        for tab in self.tabs.values():
            tab.set_compact(compact)


# --------------------------------------------------------------------------- #
#  Results & feedback                                                           #
# --------------------------------------------------------------------------- #

class StatTile(QFrame):
    """Big number + caption on a card. Optionally clickable."""

    clicked = Signal()

    def __init__(self, caption, icon_name=None, clickable=False, parent=None):
        super().__init__(parent)
        self.setObjectName("StatTile")
        self._clickable = clickable
        self._hover = False
        self._caption = caption
        if clickable:
            self.setCursor(Qt.PointingHandCursor)
        self.value = ElidedLabel("–", Qt.ElideRight, "StatValue")
        self.value.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.caption = label(caption, "StatCaption")
        top = hbox(self.caption, None, spacing=6)
        self._icon = icon_label(icon_name, "faint", 15) if icon_name else None
        if self._icon:
            top.addWidget(self._icon)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(17, 13, 17, 15)
        lay.setSpacing(4)
        lay.addLayout(top)
        lay.addWidget(self.value)

    def set_compact(self, compact, short_caption):
        lay = self.layout()
        lay.setDirection(QBoxLayout.LeftToRight if compact else QBoxLayout.TopToBottom)
        lay.setContentsMargins(*((10, 7, 10, 9) if compact else (14, 13, 14, 15)))
        lay.setSpacing(6 if compact else 4)
        lay.setStretch(1, 1 if compact else 0)
        self.caption.setText(short_caption if compact else self._caption)
        self.caption.setToolTip(self._caption if compact else "")
        self.value.setSizePolicy(QSizePolicy.Ignored if compact else QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.value.setStyleSheet("font-size: 18px;" if compact else "")
        self.value.setAlignment(Qt.AlignRight | Qt.AlignVCenter if compact else Qt.AlignLeft | Qt.AlignVCenter)
        if self._icon:
            self._icon.setVisible(not compact)

    def paintEvent(self, _):
        paint_surface(self, radius=10, hover=self._hover)

    def set(self, value, tone=None):
        self.value.setText(value)
        self.value.setAccessibleName(value)
        set_tone(self.value, tone)

    def enterEvent(self, e):
        self._hover = self._clickable
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def mouseReleaseEvent(self, e):
        if self._clickable:
            self.clicked.emit()


class Banner(QFrame):
    """Inline message with optional action buttons. tone: success|warn|danger|None."""

    ICONS = {"success": "check", "warn": "alert", "danger": "x"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Banner")
        self.icon = QLabel()
        self.icon.setObjectName("BannerIcon")
        self.icon.setAlignment(Qt.AlignCenter)
        self.title = label("", "BannerTitle", wrap=True)
        self.body = label("", "Muted", wrap=True)
        self.body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(6)
        dismiss = QToolButton()
        dismiss.setObjectName("Ghost")
        dismiss.setToolTip("Dismiss")
        icons.bind(dismiss, "x", "muted", 14)
        dismiss.clicked.connect(self.hide)
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addWidget(self.title)
        text.addWidget(self.body)
        lay = QGridLayout(self)
        lay.setSpacing(12)
        lay.addWidget(self.icon, 0, 0, Qt.AlignTop)
        lay.addLayout(text, 0, 1)
        lay.setColumnStretch(1, 1)
        lay.addWidget(dismiss, 0, 3, Qt.AlignTop)
        self.set_compact(False)
        self.hide()

    def set_compact(self, compact):
        self._compact = compact
        lay = self.layout()
        lay.removeItem(self.actions)
        lay.setContentsMargins(*((10, 8, 6, 8) if compact else (14, 12, 8, 12)))
        below_text = compact and self.actions.count() > 1
        lay.setVerticalSpacing(6 if below_text else 0)
        if below_text:
            lay.addLayout(self.actions, 1, 1, 1, 3, Qt.AlignLeft)
        else:
            lay.addLayout(self.actions, 0, 2, Qt.AlignVCenter)

    def show_message(self, tone, title, body="", actions=()):
        while self.actions.count():
            w = self.actions.takeAt(0).widget()
            if w:
                w.deleteLater()
        for i, (text, fn) in enumerate(actions):
            b = button(text, kind="Small")
            # clicked() passes a "checked" bool; never let it reach the action
            # (lambda p=path: ... would otherwise receive False instead of the path).
            b.clicked.connect(lambda _checked=False, action=fn: action())
            self.actions.addWidget(b, 0, Qt.AlignVCenter)
        self.set_compact(self._compact)
        icons.bind(self.icon, self.ICONS.get(tone, "info"), "surface" if tone else "accent", size=14, stroke=2.2)
        self.title.setText(title)
        self.body.setText(body)
        self.body.setVisible(bool(body))
        set_tone(self, tone)
        self.show()


class Chip(QLabel):
    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setObjectName("Chip")

    def set(self, text, tone=None, tooltip=""):
        self.setText(text)
        self.setToolTip(tooltip)
        set_tone(self, tone)


class Checklist(QWidget):
    """
    Empty state that doubles as onboarding: a short intro, then the steps as
    rows that tick themselves off as the user completes them, then shortcuts.
    """

    def __init__(self, title, subtitle, steps, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.addStretch(2)
        box = QWidget()
        box.setMaximumWidth(440)
        box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        hero = QLabel()
        hero.setObjectName("HeroIcon")
        hero.setAlignment(Qt.AlignCenter)
        icons.bind(hero, "search", "accent", size=26, stroke=2)
        lay.addWidget(hero, 0, Qt.AlignHCenter)
        lay.addSpacing(18)
        t = label(title, "H1")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)
        lay.addSpacing(6)
        s = label(subtitle, "Muted", wrap=True)
        s.setAlignment(Qt.AlignCenter)
        lay.addWidget(s)
        lay.addSpacing(24)

        self.rows = []
        for step_title, step_hint in steps:
            row = QFrame()
            row.setObjectName("CheckRow")
            dot = label("", "CheckDot")
            dot.setAlignment(Qt.AlignCenter)
            text = QVBoxLayout()
            text.setSpacing(1)
            st = label(step_title, "CheckTitle")
            text.addWidget(st)
            text.addWidget(label(step_hint, "Hint", wrap=True))
            row.setLayout(hbox(dot, 4, text, spacing=8, margins=(14, 10, 14, 10)))
            lay.addWidget(row)
            lay.addSpacing(8)
            self.rows.append((row, dot, st))

        self.keys = QWidget()
        keys = hbox(None, spacing=6, margins=(0, 12, 0, 0))
        for k, what in (("Ctrl", None), ("Enter", "Export"), ("Ctrl", None), ("P", "Preview"), ("Esc", "Cancel")):
            keys.addWidget(label(k, "Kbd"))
            if what:
                keys.addWidget(label(what, "Faint"))
                keys.addSpacing(10)
        keys.addStretch(1)
        self.keys.setLayout(keys)
        lay.addWidget(self.keys)

        outer.addWidget(box, 0, Qt.AlignHCenter)
        outer.addStretch(3)
        self.set_done([False] * len(steps))

    def set_compact(self, compact):
        self.layout().setContentsMargins(*((0, 0, 0, 0) if compact else (9, 9, 9, 9)))
        self.keys.setVisible(not compact)

    def set_done(self, flags):
        for i, ((row, dot, title), done) in enumerate(zip(self.rows, flags)):
            dot.setText("✓" if done else str(i + 1))
            for w in (row, dot, title):
                set_prop(w, "done", bool(done))


class EmptyState(QWidget):
    """
    Centered placeholder for a tab that has nothing to show yet: icon, title, a short description and an
    optional action button. The button can change as the user progresses (see set_action).
    """
    BODY_W = 400

    def __init__(self, title, body, icon_name="history", action_text="", on_action=None, action_icon=None, parent=None):
        super().__init__(parent)
        self._callback = on_action
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 12, 24, 12)
        lay.addStretch(1)
        self.hero = QLabel()
        self.hero.setObjectName("HeroIcon")
        self.hero.setAlignment(Qt.AlignCenter)
        icons.bind(self.hero, icon_name, "accent", size=26, stroke=2)
        lay.addWidget(self.hero, 0, Qt.AlignHCenter)
        lay.addSpacing(16)
        self.title = label(title, "H2")
        self.body = label(body, "Muted", wrap=True)
        self.body.setMaximumWidth(self.BODY_W)
        self.body.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.title.setAlignment(Qt.AlignCenter)
        self.body.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.title)
        lay.addSpacing(6)
        body_row = QHBoxLayout()
        body_row.setSpacing(0)
        body_row.addStretch()
        body_row.addWidget(self.body, 1)
        body_row.addStretch()
        lay.addLayout(body_row)
        self.action = button("", action_icon, "Primary")
        self.action.setMinimumWidth(190)
        self.action.clicked.connect(lambda: self._callback and self._callback())
        lay.addSpacing(18)
        lay.addWidget(self.action, 0, Qt.AlignHCenter)
        lay.addStretch(2)
        self.set_action(action_text, on_action, action_icon)

    def set_action(self, text, callback=None, icon_name=None):
        """Change the button (text and what it does); an empty text hides it."""
        self._callback = callback
        self.action.setText(text)
        self.action.setVisible(bool(text))
        if icon_name:
            icons.bind(self.action, icon_name, "on_accent", size=16)
        self._fit()

    def _fit(self):
        # A word-wrapped QLabel inside a box layout is given the height of one line when the layout measures it
        # at the page width. Fix the height from the real wrapped size instead (needs the final font, so this
        # also runs when the widget is shown and when the theme changes).
        margins = self.layout().contentsMargins()
        available = max(1, self.width() - margins.left() - margins.right())
        width = min(self.BODY_W, available)
        h = self.body.heightForWidth(width)
        if h > 0 and self.body.height() != h:
            self.body.setFixedHeight(h)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def showEvent(self, e):
        super().showEvent(e)
        self._fit()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() in (QEvent.StyleChange, QEvent.FontChange):
            QTimer.singleShot(0, self._fit)


def debounce(parent, ms, fn):
    """Call fn once, ms after the last trigger."""
    t = QTimer(parent, singleShot=True, interval=ms)
    t.timeout.connect(fn)
    return t
