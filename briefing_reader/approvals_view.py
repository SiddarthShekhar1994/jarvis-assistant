"""The Approvals screen in the hologram look (HOLOGRAM_SPEC 5, 7, 8, 16.2; round 2).

Public API
==========

``ApprovalsStage(cards)``
    The screen: four 18 px stage brackets; the NEEDS YOUR OK cards (``cards``, a ``hud.ActionList``) as
    the focal column (520-600 wide, centred while there is room, else pushed left so the queue fits) and,
    at its right, the queue (``queue``, an ``ApprovalQueue``, 240 wide behind a 40 px gap that holds the
    selected tile's tether). ``open_first()`` scrolls to the first undecided card and makes it the focal
    one (the screen opens on it: no overview first); ``select(action_id)`` does the same for any card (a
    queue tile's click). Under 760 px the queue gives way and the cards take the whole width.

``ApprovalQueue``
    ``NEEDS YOUR OK`` + the amber count badge + an amber hairline; one compact needs-you tile per card
    that waits (``QueueTile``: kind label with its dot and glyph, the title in two lines at most, a mono
    meta line; the selected one with all four brackets and a tether toward the card; dimmed to 45 % while
    another approval runs); then ``Decided today`` (collapsed; ``toggle_decided()``) with a row per card
    already decided (a 16 px ok disc or steel ring, the title, the stamp). The tiles and rows scroll when
    they need more height than the screen has (never squeezed on top of each other). ``sync(cards)``
    rebuilds it from the cards; ``tileClicked(action_id)``; ``set_selected(action_id)``; ``set_count(n)``.

``BatchBar`` (mail extras, part 1)
    A slim bar over the card column at any width: "Add all N to calendar" while at least two own-calendar cards
    could go together, "Adding 2 of 5..." with Stop while a batch runs, hidden else. ``ApprovalsStage.set_batch(count,
    state, text)`` sets it; ``batchRequested`` / ``batchStopRequested`` are its clicks. It only asks: the app starts the
    batch at once (no confirm dialog since the "less friction" work), and each card is still carried out on its own path. Beside it, "Mark N overdue to-dos done..."
    (the walkthrough of 2026-11-28) while two or more to-do hand-offs are overdue and no Add all runs:
    ``set_overdue(count)`` sets it, ``overdueDoneRequested`` is its click (the app's confirm, then each card's own Done).
    Also (less friction C2) "Send these N" while two or more Reply / Email cards are ready, with "1 waits for your tick"
    for a card whose NEW RECIPIENT is not ticked, and "Unsubscribe these N" while two or more Unsubscribe cards wait:
    ``set_group(send, unsubscribe, waiting)``; ``sendAllRequested`` / ``unsubscribeAllRequested`` are their clicks (one click
    each: every card starts its own hidden hold and keeps its own Undo; the app does the sending).
    Chief of staff E7: with the "needs you" digest on, "Yes to these N" beside them while two or more cards that only touch the
    owner's own things and can be undone wait: ``set_group(send, unsubscribe, waiting, yes)``; ``yesAllRequested`` is its click
    (the app carries each out through its own path, each with its own Undo; never a Reply, Email, RSVP, Cancel or Unsubscribe).

``Done on my own today`` / ``What I do on my own`` (the "less friction" work, part 5)
    Two quiet lists at the top of the queue, above the waiting tiles (the owner found them under the tiles; fixes of
    2026-12-03), each a toggle that opens on its rows: what Jarvis did by itself today (time, what, and Undo / Restore while
    it lasts; it opens by itself when it gets its first line of the day) and what it may do by itself (the [autonomy] switches that are on, each
    allowance with Stop, each kind it stopped suggesting with Suggest again, and the one question "Do these on your own
    from now?" with Yes, on my own / Keep asking, and, from the agent web firewall's "Always allow this site", a line
    "Open <site> during tasks" with Stop: ``site_items``; and each rule the owner taught in words, "Your rule: nothing on your
    calendar before 12 PM", with Remove: ``rule_items``). ``ApprovalsStage.set_own(done, rules)`` sets them from ``OwnItem``s;
    ``ownRequested(what, key)`` is a button's click (what: ``OWN_UNDO`` ...). Chief of staff E3: the morning inbox run
    is one line "Filed 23 emails" with Undo all (key ``INBOX_KEY`` + the run id) and "Morning inbox" with Stop
    (``switch_item("inbox", ...)``). The lists use the rows, fonts, colours and
    buttons of the rest of the screen and nothing moves or fades.

Nothing here decides or sends anything: the tiles only point at the cards, whose buttons decide.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import shiboken6
from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from . import holo, hud
from .batch import wait_line

STAGE_BRACKET = 18
CARD_MIN = 420
CARD_MAX = 600
QUEUE_WIDTH = 240
QUEUE_GAP = 40           # between the card column and the queue: the selected tile's tether lives here
TETHER = 33
QUEUE_MIN_STAGE = CARD_MIN + QUEUE_GAP + QUEUE_WIDTH + 2 * 8
QUEUE_TITLE = "NEEDS YOUR OK"
DECIDED_TITLE = "Decided today"
DONE_OWN_TITLE = "Done on my own today"
RULES_OWN_TITLE = "What I do on my own"
DONE_OWN_EMPTY = "Nothing yet today."
RULES_OWN_EMPTY = "Nothing on its own."
# The buttons of the two lists (``ownRequested`` says which was pressed).
OWN_UNDO, OWN_RESTORE, OWN_STOP, OWN_AGAIN, OWN_YES, OWN_KEEP = "undo", "restore", "stop", "again", "yes", "keep"
OWN_REMOVE = "remove"        # the Remove of one of the owner's own rules (``rule_items``)
SWITCH_KEY = "switch:"       # the key of a line of Jarvis's own work the owner can stop (``switch_item``): "switch:" + the key
SWITCH_STOP_TEXT = "Stop"
EMPTY_TEXT = "Nothing needs your OK, sir."
# Card statuses that still wait for the owner (a queue tile) and those already decided (Decided today).
WAITING = (hud.CARD_PENDING, hud.CARD_FAILED, hud.CARD_UNKNOWN, hud.CARD_WORKING, hud.CARD_SIGNIN)
DECIDED = (hud.CARD_ADDED, hud.CARD_EXISTS, hud.CARD_SENT, hud.CARD_DONE, hud.CARD_DENIED)


def _elide(text: str, font: Any, width: float) -> str:
    return QFontMetricsF(font).elidedText(text, Qt.TextElideMode.ElideRight, max(1.0, width))


def _wrap(text: str, font: Any, width: float, lines: int) -> list[str]:
    """``text`` in at most ``lines`` word-wrapped lines of ``width`` px, the last one elided."""
    words = text.split()
    metrics = QFontMetricsF(font)
    out: list[str] = []
    current = ""
    for index, word in enumerate(words):
        trial = f"{current} {word}".strip()
        if metrics.horizontalAdvance(trial) <= width or not current:
            current = trial
            continue
        out.append(current)
        current = word
        if len(out) == lines - 1:
            current = " ".join(words[index:])
            break
    if current:
        out.append(current)
    if len(out) > lines:
        out = out[:lines]
    if out:
        out[-1] = metrics.elidedText(out[-1], Qt.TextElideMode.ElideRight, max(1.0, width))
    return out or [""]


class QueueTile(QAbstractButton):
    """One card that waits, as a compact needs-you tile (HOLOGRAM_SPEC 5: padding 12 x 14)."""

    PAD_Y = 12
    PAD_X = 14

    def __init__(self, card: hud.ActionCard, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.action_id = card.action_id
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._label = ""
        self._title = ""
        self._meta = ""
        self._default = ""
        self._mail = False
        self._selected = False
        self._dimmed = False
        self._any_selected = False
        self._focus_visible = False
        self.update_from(card)

    def update_from(self, card: hud.ActionCard) -> None:
        self._label = card.kind_label.full_text()
        self._title = card.title()
        # A card with a default ("I'll do this at 5 PM unless you say no", act_default.py) says so in amber, in the meta line.
        default = card.default_line() if hasattr(card, "default_line") else ""
        self._default = default
        self._meta = default or card.detail_label.text().upper()
        self.setAccessibleDescription(default)
        self._mail = card.is_mail()
        # The kind's glyph: a message for a Reply / Email, an envelope for an Unsubscribe (mail extras), else the
        # calendar.
        self._glyph = "send" if self._mail else "mail" if "unsubscribe" in self._label.casefold() else "calendar"
        self._dimmed = card.is_locked()
        self.setAccessibleName(f"{self._label}: {self._title}")
        self.setToolTip(hud.plain_tooltip(self._title))
        self.updateGeometry()
        self.update()

    def set_selected(self, selected: bool, any_selected: bool) -> None:
        if (bool(selected), bool(any_selected)) != (self._selected, self._any_selected):
            self._selected, self._any_selected = bool(selected), bool(any_selected)
            self.update()

    def is_selected(self) -> bool:
        return self._selected

    def title_lines(self, width: int | None = None) -> list[str]:
        width = self.width() if width is None else width
        return _wrap(self._title, holo.font("tile_title"), width - 2 * self.PAD_X, 2)

    def heightForWidth(self, width: int) -> int:  # noqa: N802 - Qt override
        lines = len(self.title_lines(width))
        return self.PAD_Y + 14 + 6 + 22 * lines + 4 + 16 + 13

    def hasHeightForWidth(self) -> bool:  # noqa: N802 - Qt override
        return True

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return QSize(QUEUE_WIDTH, self.heightForWidth(max(self.width(), QUEUE_WIDTH)))

    def resizeEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self.setFixedHeight(self.heightForWidth(event.size().width()))

    def focusInEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        self._focus_visible = holo.keyboard_focus(event.reason(), self._focus_visible)
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().focusOutEvent(event)
        self.update()

    def keyPressEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.animateClick()
            return
        super().keyPressEvent(event)

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            if self._dimmed:
                painter.setOpacity(0.45)
            rect = QRectF(self.rect())
            state = holo.TILE_NEEDS_SELECTED if self._selected else holo.TILE_NEEDS
            holo.paint_tile(painter, rect, state)
            x, y = self.PAD_X, self.PAD_Y
            label_font = holo.font("label")
            dot = QPointF(x + 3.5, y + 7)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(holo.AMBER))
            painter.drawEllipse(dot, 3.5, 3.5)
            glyph = QRectF(rect.right() - self.PAD_X - 16, y - 1, 16, 16)
            holo.paint_icon(painter, glyph, self._glyph, holo.AMBER, stroke=1.8)
            painter.setFont(label_font)
            painter.setPen(QColor(holo.AMBER))
            label_rect = QRectF(x + 15, y, glyph.left() - x - 23, 14)
            painter.drawText(label_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                             _elide(self._label, label_font, label_rect.width()))
            y += 14 + 6
            title_font = holo.font("tile_title")
            painter.setFont(title_font)
            bright = self._selected or not self._any_selected
            painter.setPen(QColor(holo.AMBER_TX if bright else holo.AMBER_TX2))
            for line in self.title_lines():
                painter.drawText(QRectF(x, y, rect.width() - 2 * x, 22),
                                 int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), line)
                y += 22
            y += 4
            meta_font = hud.mono_font(11, 500, 0.12)
            painter.setFont(meta_font)
            painter.setPen(QColor(holo.AMBER if self._default else holo.INK_KICKER))
            painter.drawText(QRectF(x, y, rect.width() - 2 * x, 16),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                             _elide(self._meta, meta_font, rect.width() - 2 * x))
            if self.hasFocus() and self._focus_visible:
                painter.setOpacity(1.0)
                holo.paint_focus_ring(painter, rect.adjusted(1, 1, -1, -1), holo.RADIUS_TILE_AMBER)
        finally:
            painter.end()


class _DecidedToggle(QAbstractButton):
    """``Decided today`` and its count (Chakra 13 / 500, ink-4, 34 high): opens and closes the list. Canvas part 5B
    (the walk's 13): a chevron says open or closed, and while nothing was decided today it is no button at all (not
    enabled, no pointer, no hover, not reached by Tab) - a click never shows nothing."""

    def __init__(self, parent: QWidget | None = None, *, title: str = DECIDED_TITLE, always: bool = False) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(34)
        self.setText(title)
        self._title = title
        self._always = bool(always)       # a list with an empty line of its own: the toggle opens it even when empty
        self._count = 0
        self._focus_visible = False

    def set_count(self, count: int) -> None:
        self._count = max(0, int(count))
        self.setAccessibleName(self._title if self._always else f"{self._title}, {self._count}")
        works = self._count > 0 or self._always
        if works != self.isEnabled():
            self.setEnabled(works)
            self.setFocusPolicy(Qt.FocusPolicy.TabFocus if works else Qt.FocusPolicy.NoFocus)
            self.setCursor(Qt.CursorShape.PointingHandCursor if works else Qt.CursorShape.ArrowCursor)
        self.update()

    def count(self) -> int:
        return self._count

    def focusInEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        self._focus_visible = holo.keyboard_focus(event.reason(), self._focus_visible)
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().focusOutEvent(event)
        self.update()

    def enterEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = QRectF(self.rect())
            hot = self.underMouse() and self.isEnabled()
            if hot:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(holo.alpha(holo.INK_1, 0.06))
                painter.drawRoundedRect(rect, holo.RADIUS_BUTTON_SM, holo.RADIUS_BUTTON_SM)
            ink = holo.INK_1 if hot else holo.INK_4
            inner = rect.adjusted(8, 0, -8, 0)
            if self.isEnabled():                 # the chevron: right while closed, down while open
                box = QRectF(inner.left(), rect.center().y() - 6, 12, 12)
                painter.save()
                painter.translate(box.center())
                painter.rotate(90 if self.isChecked() else 0)
                painter.translate(-box.center())
                holo.paint_icon(painter, box, "chevron", QColor(ink), stroke=2.0)
                painter.restore()
                inner = inner.adjusted(18, 0, 0, 0)
            painter.setPen(QColor(ink))
            painter.setFont(hud.display_font(13, 500, 0.04))
            painter.drawText(inner, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), self.text())
            if not self._always:
                painter.setFont(hud.mono_font(11, 400, 0.12))
                painter.drawText(inner, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                                 str(self._count))
            if self.hasFocus() and self._focus_visible:
                holo.paint_focus_ring(painter, rect.adjusted(2, 2, -2, -2), holo.RADIUS_BUTTON_SM)
        finally:
            painter.end()


class DecidedRow(QWidget):
    """A card decided today: a 16 px stamp disc, its title (Chakra 13, ink-3) and its stamp (mono 11)."""

    def __init__(self, title: str, stamp: str, ok: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title, self.stamp, self.ok = title, stamp, bool(ok)
        self.setFixedHeight(46)
        self.setAccessibleName(f"{title}, {stamp}")
        self.setToolTip(hud.plain_tooltip(title))

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            holo.paint_stamp(painter, QPointF(8 + 8, 6 + 2 + 8), holo.STAMP_OK if self.ok else holo.STAMP_STEEL,
                             size=16)
            x = 8 + 16 + 10
            width = self.width() - x - 8
            title_font = hud.display_font(13, 400, 0.02)
            painter.setFont(title_font)
            painter.setPen(QColor(holo.INK_3))
            painter.drawText(QRectF(x, 6, width, 20), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                             _elide(self.title, title_font, width))
            stamp_font = hud.mono_font(11, 500, 0.12)
            painter.setFont(stamp_font)
            painter.setPen(QColor(holo.OK if self.ok else holo.INK_4))
            painter.drawText(QRectF(x, 26, width, 14), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                             _elide(self.stamp, stamp_font, width))
        finally:
            painter.end()


@dataclass(frozen=True)
class OwnButton:
    what: str          # OWN_UNDO ...
    text: str          # a verb and an object: "Undo", "Stop", "Suggest again"
    name: str          # its accessible name (it says which line it is for)


@dataclass(frozen=True)
class OwnItem:
    """One line of the "on my own" lists: what it says, its time (or ""), and its buttons (none, one or two)."""

    key: str
    text: str
    stamp: str = ""
    buttons: tuple[OwnButton, ...] = ()
    tip: str = ""            # the full words for a tooltip and a screen reader, when the line shows less (a file's path)


SITE_KEY = "site:"           # the key of a site a task may open with no card (agent.sites): "site:" + the site
SITE_STOP_TEXT = "Stop"


def site_items(sites: Sequence[str]) -> list[OwnItem]:
    """"What I do on my own": one line for each site the owner chose "Always allow this site" for, with the Stop of the
    allowances above it (an ordinary row and button: the click is ``ownRequested(OWN_STOP, SITE_KEY + site)``)."""
    return [OwnItem(f"{SITE_KEY}{site}", f"Open {site} during tasks", "", (
        OwnButton(OWN_STOP, SITE_STOP_TEXT, f"Stop opening {site} during tasks"),)) for site in sites]


def switch_item(key: str, text: str) -> OwnItem:
    """"What I do on my own": a line for one of Jarvis's own jobs, with a Stop (an ordinary row and button: the click is
    ``ownRequested(OWN_STOP, SWITCH_KEY + key)``; the app turns that ``[autonomy]`` switch off)."""
    return OwnItem(f"{SWITCH_KEY}{key}", text, "", (OwnButton(OWN_STOP, SWITCH_STOP_TEXT, f"Stop: {text}"),))


INBOX_KEY = "inbox:"         # the key of a "Filed N emails" line of the morning inbox run (its Undo all): "inbox:" + the run id
RULE_KEY = "rule:"           # the key of one of the owner's own rules (owner_rules.py): "rule:" + its id
RULE_REMOVE_TEXT = "Remove"


def rule_items(rules: Sequence[Any]) -> list[OwnItem]:
    """"What I do on my own": one line for each rule the owner taught ("Your rule: nothing on your calendar before 12 PM"),
    with a Remove (an ordinary row and button: the click is ``ownRequested(OWN_REMOVE, RULE_KEY + id)``)."""
    return [OwnItem(f"{RULE_KEY}{rule.id}", f"Your rule: {rule.short}", "", (
        OwnButton(OWN_REMOVE, RULE_REMOVE_TEXT, f"Remove your rule: {rule.short}"),)) for rule in rules]


class OwnRow(QWidget):
    """A line of the "on my own" lists: the words (Chakra 13, ink-3), then its time (mono 11) and its buttons."""

    pressed = Signal(str, str)         # (what, key)

    def __init__(self, item: OwnItem, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.item = item
        self.buttons: list[holo.HoloButton] = []
        self.setAccessibleName(f"{item.text}, {item.stamp}" if item.stamp else item.text)
        column = QVBoxLayout(self)
        column.setContentsMargins(8, 6, 8, 6)
        column.setSpacing(2)
        label = hud.make_label(item.text, hud.display_font(13, 400, 0.02), holo.INK_3, wrap=True)
        label.setToolTip(hud.plain_tooltip(item.tip or item.text))
        if item.tip:
            self.setAccessibleDescription(item.tip)
        column.addWidget(label)
        if item.stamp:
            column.addWidget(hud.make_label(item.stamp, hud.mono_font(11, 500, 0.12), holo.INK_4))
        for button in item.buttons:        # one under the other: the column is narrow
            widget = holo.HoloButton(button.text, holo.GHOST, size=holo.SIZE_SM)
            widget.setAccessibleName(button.name)
            widget.clicked.connect(lambda _checked=False, what=button.what: self.pressed.emit(what, item.key))
            column.addWidget(widget, 0, Qt.AlignmentFlag.AlignLeft)
            self.buttons.append(widget)


class ApprovalQueue(QWidget):
    """The queue at the right of the Approvals screen; see the module docstring."""

    tileClicked = Signal(str)
    ownRequested = Signal(str, str)    # (what, key): a button of the "on my own" lists
    HEADER = 20

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._count = 0
        self._selected = ""
        self._tiles: list[QueueTile] = []
        self._rows: list[DecidedRow] = []
        self._own: tuple[tuple[OwnItem, ...], tuple[OwnItem, ...]] = ((), ())
        self._own_rows: dict[str, list[OwnRow]] = {"done": [], "rules": []}
        self.setAccessibleName(QUEUE_TITLE)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(QUEUE_GAP, self.HEADER + 12, 0, 0)
        outer.setSpacing(0)
        # The tiles and Decided today scroll (a plain content widget: its layout's minimum makes the area
        # scroll instead of squeezing the fixed-height tiles together).
        self.scroll = QScrollArea(self)
        content = hud._transparent_scroll(self.scroll, QWidget())
        self.scroll.verticalScrollBar().valueChanged.connect(self.update)   # the tether follows its tile
        outer.addWidget(self.scroll, 1)
        self._column = QVBoxLayout(content)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(12)
        # The two "on my own" lists (part 5): a toggle that always opens, and the rows under it. At the top of the
        # column, above the waiting tiles, so they are found (the fixes of 2026-12-03); a hairline under them.
        self.done_toggle = _DecidedToggle(title=DONE_OWN_TITLE, always=True)
        self.rules_toggle = _DecidedToggle(title=RULES_OWN_TITLE, always=True)
        self._own_boxes = {"done": QVBoxLayout(), "rules": QVBoxLayout()}
        for kind, toggle in (("done", self.done_toggle), ("rules", self.rules_toggle)):
            box = self._own_boxes[kind]
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(2)
            toggle.set_count(0)
            toggle.toggled.connect(lambda checked, which=kind: self._on_own_toggle(which, checked))
            self._column.addWidget(toggle)
            self._column.addLayout(box)
        self._own_rule = QWidget()
        self._own_rule.setFixedHeight(1)
        self._column.addWidget(self._own_rule)
        self._tile_box = QVBoxLayout()
        self._tile_box.setContentsMargins(0, 0, 0, 0)
        self._tile_box.setSpacing(12)
        self._column.addLayout(self._tile_box)
        self.decided_toggle = _DecidedToggle()
        self.decided_toggle.toggled.connect(self._on_toggle)
        self._decided_box = QVBoxLayout()
        self._decided_box.setContentsMargins(0, 0, 0, 0)
        self._decided_box.setSpacing(2)
        self._rule = QWidget()
        self._rule.setFixedHeight(1)
        self._column.addWidget(self._rule)
        self._column.addWidget(self.decided_toggle)
        self._column.addLayout(self._decided_box)
        self._column.addStretch(1)

    # ---- content ---------------------------------------------------------------------------

    def set_count(self, count: int) -> None:
        self._count = max(0, int(count))
        self.setAccessibleName(f"{QUEUE_TITLE}, {self._count}")
        self.update()

    def count(self) -> int:
        return self._count

    def sync(self, cards: Sequence[hud.ActionCard]) -> None:
        """One tile per card that waits, one row per card decided (same order as the cards)."""
        waiting = [card for card in cards if card.actionable and card.status() in WAITING]
        decided = [card for card in cards if card.actionable and card.status() in DECIDED]
        if [tile.action_id for tile in self._tiles] != [card.action_id for card in waiting]:
            focus_was = any(tile.hasFocus() for tile in self._tiles)
            for tile in self._tiles:
                self._tile_box.removeWidget(tile)
                tile.hide()
                tile.deleteLater()
            self._tiles = []
            for card in waiting:
                tile = QueueTile(card)
                tile.clicked.connect(self._on_tile)
                self._tile_box.addWidget(tile)
                self._tiles.append(tile)
            if focus_was:
                self.decided_toggle.setFocus(Qt.FocusReason.OtherFocusReason)   # never another tile by itself
        else:
            for tile, card in zip(self._tiles, waiting):
                tile.update_from(card)
        for row in self._rows:
            self._decided_box.removeWidget(row)
            row.hide()
            row.deleteLater()
        self._rows = []
        for card in decided:
            row = DecidedRow(card.title(), card.result_text(), card.status() != hud.CARD_DENIED)
            row.setVisible(self.decided_toggle.isChecked())
            self._decided_box.addWidget(row)
            self._rows.append(row)
        self.decided_toggle.set_count(len(decided))
        self._sync_selection()
        self.update()

    def set_own(self, done: Sequence[OwnItem], rules: Sequence[OwnItem]) -> None:
        """Rebuild "Done on my own today" and "What I do on my own" from ``done`` and ``rules`` (when they changed). The
        rules list opens by itself when a question is new in it; an empty list says so in one plain line."""
        state = (tuple(done), tuple(rules))
        if state == self._own:
            return
        asked_before = {item.key for item in self._own[1] if any(b.what == OWN_YES for b in item.buttons)}
        had_done = bool(self._own[0])
        self._own = state
        for kind, items, empty in (("done", state[0], DONE_OWN_EMPTY), ("rules", state[1], RULES_OWN_EMPTY)):
            toggle = self.done_toggle if kind == "done" else self.rules_toggle
            box = self._own_boxes[kind]
            focus_was = any(button.hasFocus() for row in self._own_rows[kind] for button in row.buttons)
            for row in self._own_rows[kind]:
                box.removeWidget(row)
                row.hide()
                row.deleteLater()
            rows = [OwnRow(item) for item in items or (OwnItem("", empty),)]
            for row in rows:
                row.pressed.connect(self.ownRequested)
                row.setVisible(toggle.isChecked())
                box.addWidget(row)
            self._own_rows[kind] = rows
            if focus_was:
                toggle.setFocus(Qt.FocusReason.OtherFocusReason)    # never another button by itself
        asked = {item.key for item in state[1] if any(b.what == OWN_YES for b in item.buttons)}
        if asked - asked_before:
            self.rules_toggle.setChecked(True)
        if state[0] and not had_done:
            self.done_toggle.setChecked(True)    # open by default once it has something today (a close then holds)
        self.update()

    def own_rows(self, which: str) -> list[OwnRow]:
        """The rows of the "done" or "rules" list (tests and screenshots)."""
        return list(self._own_rows.get(which, ()))

    def _on_own_toggle(self, which: str, checked: bool) -> None:
        toggle = self.done_toggle if which == "done" else self.rules_toggle
        toggle.setAccessibleDescription("open" if checked else "closed")
        for row in self._own_rows[which]:
            row.setVisible(bool(checked))

    def tiles(self) -> list[QueueTile]:
        return list(self._tiles)

    def tile(self, action_id: str) -> QueueTile | None:
        return next((tile for tile in self._tiles if tile.action_id == action_id), None)

    def decided_rows(self) -> list[DecidedRow]:
        return list(self._rows)

    def set_selected(self, action_id: str) -> None:
        self._selected = action_id or ""
        self._sync_selection()
        tile = self.tile(self._selected)
        if tile is not None and self.isVisible():
            self.scroll.ensureWidgetVisible(tile, 0, 12)   # the selected tile in sight (its tether too)
        self.update()

    def selected(self) -> str:
        return self._selected

    def toggle_decided(self) -> None:
        self.decided_toggle.toggle()

    def decided_open(self) -> bool:
        return self.decided_toggle.isChecked()

    def _sync_selection(self) -> None:
        present = any(tile.action_id == self._selected for tile in self._tiles)
        for tile in self._tiles:
            tile.set_selected(tile.action_id == self._selected, present)

    def _on_toggle(self, checked: bool) -> None:
        self.decided_toggle.setAccessibleDescription("open" if checked else "closed")
        for row in self._rows:
            row.setVisible(bool(checked))

    def _on_tile(self) -> None:
        tile = self.sender()
        if isinstance(tile, QueueTile):
            self.tileClicked.emit(tile.action_id)

    # ---- painting --------------------------------------------------------------------------

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            x = QUEUE_GAP + 2
            label_font = holo.font("label")
            painter.setFont(label_font)
            painter.setPen(QColor(holo.INK_KICKER))
            title_w = QFontMetricsF(label_font).horizontalAdvance(QUEUE_TITLE)
            painter.drawText(QRectF(x, 0, title_w + 4, self.HEADER),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), QUEUE_TITLE)
            x += title_w + 10
            if self._count:
                rect = holo.count_badge_rect(QPointF(0, 0), self._count)
                rect = holo.paint_count_badge(painter, QPointF(x + rect.width(), (self.HEADER - 16) / 2),
                                              self._count, ring=holo.VOID)
                x = rect.right() + 10
            right = self.width()
            if right - x > 16:
                y = self.HEADER / 2
                for i in range(24):   # a hairline fading from amber 0.3 to nothing
                    a = 0.3 * (1 - i / 24)
                    x0 = x + (right - x) * i / 24
                    x1 = x + (right - x) * (i + 1) / 24
                    painter.setPen(QPen(holo.alpha(holo.AMBER, a), 1))
                    painter.drawLine(QPointF(x0, y), QPointF(x1, y))
            for rule in (self._own_rule, self._rule):
                if rule.isVisible():
                    rule_y = rule.mapTo(self, QPoint(0, 0)).y()
                    view = self.scroll.geometry()
                    if view.top() <= rule_y <= view.bottom():
                        painter.setPen(QPen(holo.LINE_FAINT, 1))
                        painter.drawLine(QPointF(QUEUE_GAP, rule_y + 0.5), QPointF(self.width(), rule_y + 0.5))
            selected = self.tile(self._selected)
            if selected is not None and selected.isVisible():
                top_left = selected.mapTo(self, QPoint(0, 0))
                geo = selected.geometry().translated(top_left - selected.geometry().topLeft())
                view = self.scroll.viewport()
                shown = view.geometry().translated(self.scroll.geometry().topLeft())
                if not shown.contains(QPoint(shown.left() + 1, geo.center().y())):
                    return   # scrolled out of sight: no tether
                cy = geo.center().y() + 0.5
                painter.setPen(QPen(holo.alpha(holo.AMBER, 0.6), 1))
                painter.drawLine(QPointF(geo.left() - TETHER, cy), QPointF(geo.left(), cy))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(holo.AMBER))
                painter.drawEllipse(QPointF(geo.left() - TETHER - 2.5, cy), 2.5, 2.5)
        finally:
            painter.end()


BATCH_IDLE = "idle"          # "Add all N to calendar"
BATCH_RUNNING = "running"    # "Adding 2 of 5..." and Stop
BATCH_HIDDEN = "hidden"
BATCH_ADD_TEXT = "Add all {count} to calendar"
BATCH_STOP_TEXT = "Stop"
BATCH_STOPPING_TEXT = "Stopping..."
BATCH_TIP = "Adds them one at a time; each keeps its own Undo, and Stop ends it"
DONE_ALL_TEXT = "Mark {count} overdue to-dos done..."
DONE_ALL_TIP = "Lists them first; Done only records that you handled them - nothing is sent or changed"
SEND_ALL_TEXT = "Send these {count}"
SEND_ALL_TIP = "Sends each one; each keeps its own Undo"
UNSUBSCRIBE_ALL_TEXT = "Unsubscribe these {count}"
YES_ALL_TEXT = "Yes to these {count}"
YES_ALL_TIP = "Does each one on your own things; each keeps its own Undo"
UNSUBSCRIBE_ALL_TIP = "Each one's own link is checked first; each keeps its own Undo until it goes"


class BatchBar(QWidget):
    """The batch bar over the card column (see the module docstring): a status line at its left and one button at
    its right, over a hairline."""

    requested = Signal()
    stopRequested = Signal()
    doneRequested = Signal()       # "Mark N overdue to-dos done..."
    sendRequested = Signal()       # "Send these N" (less friction C2)
    unsubscribeRequested = Signal()   # "Unsubscribe these N"
    yesRequested = Signal()           # "Yes to these N" (chief of staff E7)
    HEIGHT = 40

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = BATCH_HIDDEN
        self._count = 0
        self._overdue = 0
        self._send = 0
        self._send_waiting = 0
        self._unsub = 0
        self._yes = 0
        self._run_text = ""
        self.setAccessibleName("Add all")
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 0, 0, 4)
        row.setSpacing(12)
        self.label = hud.make_label("", hud.mono_font(10, 600, 0.06), hud.TEXT_SOFT)
        row.addWidget(self.label, 1)
        # Reply / Email cards that are ready, and Unsubscribe cards: one click each, with each card's own hold and Undo.
        self.send_button = holo.HoloButton("", holo.AMBER_GHOST, size=holo.SIZE_SM)
        self.send_button.setToolTip(SEND_ALL_TIP)
        self.send_button.clicked.connect(self.sendRequested)
        self.send_button.hide()
        self.unsub_button = holo.HoloButton("", holo.GHOST, size=holo.SIZE_SM)
        self.unsub_button.setToolTip(UNSUBSCRIBE_ALL_TIP)
        self.unsub_button.clicked.connect(self.unsubscribeRequested)
        self.unsub_button.hide()
        self.yes_button = holo.HoloButton("", holo.AMBER_GHOST, size=holo.SIZE_SM)
        self.yes_button.setToolTip(YES_ALL_TIP)
        self.yes_button.clicked.connect(self.yesRequested)
        self.yes_button.hide()
        row.addWidget(self.send_button, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.unsub_button, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.yes_button, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.button = holo.HoloButton("", holo.AMBER_GHOST, size=holo.SIZE_SM)
        self.button.clicked.connect(self._on_click)
        # The overdue to-dos (the walkthrough of 2026-11-28): their Done only records, so they may go together.
        self.done_button = holo.HoloButton("", holo.GHOST, size=holo.SIZE_SM)
        self.done_button.setToolTip(DONE_ALL_TIP)
        self.done_button.clicked.connect(self.doneRequested)
        self.done_button.hide()
        row.addWidget(self.done_button, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.button, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.setFixedHeight(self.HEIGHT)
        self.hide()

    def set_batch(self, count: int, state: str, text: str = "") -> None:
        self._count = max(0, int(count))
        self._state = state if state in (BATCH_IDLE, BATCH_RUNNING) else BATCH_HIDDEN
        self._run_text = text if self._state == BATCH_RUNNING else ""
        if self._state == BATCH_IDLE:
            self.button.setText(BATCH_ADD_TEXT.format(count=self._count))
            self.button.setAccessibleName(self.button.text())
            self.button.set_variant(holo.AMBER_GHOST)
            self.button.setToolTip(BATCH_TIP)
            self.button.setEnabled(True)
        elif self._state == BATCH_RUNNING:
            stopping = text.startswith("Stopping")
            self.button.setText(BATCH_STOPPING_TEXT if stopping else BATCH_STOP_TEXT)
            self.button.set_variant(holo.GHOST)
            self.button.setToolTip("Stops after the card being added now; each added card keeps its Undo")
            self.button.setEnabled(not stopping)
        self.button.setVisible(self._state != BATCH_HIDDEN)
        self.button.updateGeometry()
        self._sync_visible()

    def set_overdue(self, count: int) -> None:
        """"Mark N overdue to-dos done..." while ``count`` > 0 and no Add all runs (0 hides it)."""
        self._overdue = max(0, int(count))
        self.done_button.setText(DONE_ALL_TEXT.format(count=self._overdue))
        self.done_button.setAccessibleName(self.done_button.text())
        self._sync_visible()

    def overdue(self) -> int:
        return self._overdue

    def set_group(self, send: int, unsubscribe: int, waiting: int = 0, yes: int = 0) -> None:
        """"Send these N" while ``send`` >= 2 mails are ready, with the status line "1 waits for your tick" when
        ``waiting`` more have a NEW RECIPIENT not ticked; "Unsubscribe these N" while ``unsubscribe`` >= 2; "Yes to these N"
        while ``yes`` >= 2 own-things cards wait (anything below 2 hides its button; the app passes the counts only while
        nothing else runs)."""
        self._send = max(0, int(send))
        self._send_waiting = max(0, int(waiting))
        self._unsub = max(0, int(unsubscribe))
        self._yes = max(0, int(yes))
        self.send_button.setText(SEND_ALL_TEXT.format(count=self._send))
        self.send_button.setAccessibleName(self.send_button.text())
        self.unsub_button.setText(UNSUBSCRIBE_ALL_TEXT.format(count=self._unsub))
        self.unsub_button.setAccessibleName(self.unsub_button.text())
        self.yes_button.setText(YES_ALL_TEXT.format(count=self._yes))
        self.yes_button.setAccessibleName(self.yes_button.text())
        self._sync_visible()

    def yes_count(self) -> int:
        return self._yes

    def send_count(self) -> int:
        return self._send

    def send_waiting(self) -> int:
        return self._send_waiting

    def unsubscribe_count(self) -> int:
        return self._unsub

    def _sync_visible(self) -> None:
        idle = self._state != BATCH_RUNNING
        done = self._overdue > 0 and idle
        send = self._send >= 2 and idle
        unsub = self._unsub >= 2 and idle
        yes = self._yes >= 2 and idle
        self.done_button.setVisible(done)
        self.done_button.updateGeometry()
        self.send_button.setVisible(send)
        self.send_button.updateGeometry()
        self.unsub_button.setVisible(unsub)
        self.unsub_button.updateGeometry()
        self.yes_button.setVisible(yes)
        self.yes_button.updateGeometry()
        words = self._run_text if not idle else (wait_line(self._send_waiting) if send else "")
        self.label.setText(words.upper())
        self.setVisible(self._state != BATCH_HIDDEN or done or send or unsub or yes)

    def state(self) -> str:
        return self._state

    def count(self) -> int:
        return self._count

    def _on_click(self) -> None:
        if self._state == BATCH_IDLE:
            self.requested.emit()
        elif self._state == BATCH_RUNNING:
            self.stopRequested.emit()

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        try:
            painter.setPen(QPen(holo.LINE, 1.0))
            y = self.height() - 0.5
            painter.drawLine(QPointF(0, y), QPointF(self.width(), y))
        finally:
            painter.end()


class ApprovalsStage(QWidget):
    """The Approvals screen; see the module docstring."""

    batchRequested = Signal()
    batchStopRequested = Signal()
    overdueDoneRequested = Signal()
    sendAllRequested = Signal()         # "Send these N"
    unsubscribeAllRequested = Signal()  # "Unsubscribe these N"
    yesAllRequested = Signal()          # "Yes to these N" (chief of staff E7)
    ownRequested = Signal(str, str)     # a button of the "on my own" lists: (what, key)

    def __init__(self, cards: hud.ActionList, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.cards = cards
        cards.setParent(self)
        self.queue = ApprovalQueue(self)
        self.queue.tileClicked.connect(self.select)
        self.queue.ownRequested.connect(self.ownRequested)
        self.batch_bar = BatchBar(self)
        self.batch_bar.requested.connect(self.batchRequested)
        self.batch_bar.stopRequested.connect(self.batchStopRequested)
        self.batch_bar.doneRequested.connect(self.overdueDoneRequested)
        self.batch_bar.sendRequested.connect(self.sendAllRequested)
        self.batch_bar.unsubscribeRequested.connect(self.unsubscribeAllRequested)
        self.batch_bar.yesRequested.connect(self.yesAllRequested)
        cards.changed.connect(self._schedule_sync)
        self._sync_pending = False
        self._schedule_sync()

    def _schedule_sync(self) -> None:
        if not self._sync_pending:
            self._sync_pending = True
            QTimer.singleShot(0, self._sync)

    def _sync(self) -> None:
        self._sync_pending = False
        if not shiboken6.isValid(self):
            return
        self.queue.sync(self.cards.cards())
        self.queue.set_selected(self.cards.focal_id())

    def sync_now(self) -> None:
        """Rebuild the queue from the cards at once (tests and screenshots)."""
        self._sync()

    def set_own(self, done: Sequence[OwnItem], rules: Sequence[OwnItem]) -> None:
        """The two "on my own" lists under Decided today (see the module docstring)."""
        self.queue.set_own(done, rules)

    def set_batch(self, count: int, state: str, text: str = "") -> None:
        """The batch bar: BATCH_IDLE with ``count`` cards that could go together, BATCH_RUNNING with ``text``
        ("Adding 2 of 5..."), or BATCH_HIDDEN."""
        shown = self.batch_bar.isVisibleTo(self)
        self.batch_bar.set_batch(count, state, text)
        if self.batch_bar.isVisibleTo(self) != shown:
            self._place()

    def set_overdue(self, count: int) -> None:
        """The batch bar's "Mark N overdue to-dos done..." (0 hides it)."""
        shown = self.batch_bar.isVisibleTo(self)
        self.batch_bar.set_overdue(count)
        if self.batch_bar.isVisibleTo(self) != shown:
            self._place()

    def set_group(self, send: int, unsubscribe: int, waiting: int = 0, yes: int = 0) -> None:
        """The batch bar's "Send these N" (with "1 waits for your tick"), "Unsubscribe these N" and "Yes to these N" (below
        2: hidden)."""
        shown = self.batch_bar.isVisibleTo(self)
        self.batch_bar.set_group(send, unsubscribe, waiting, yes)
        if self.batch_bar.isVisibleTo(self) != shown:
            self._place()

    def select(self, action_id: str) -> None:
        """Make ``action_id``'s card the focal one and bring it to the top of the column (a queue tile)."""
        card = self.cards.card(action_id)
        if card is None:
            return
        self.cards.set_focal(action_id)
        self.cards.scroll_to(card)
        self.queue.set_selected(action_id)

    def open_first(self) -> None:
        """The screen opens on the first undecided card (HOLOGRAM_SPEC 16.2), keeping a focal one that waits."""
        cards = [card for card in self.cards.cards() if card.actionable]
        focal = self.cards.card(self.cards.focal_id())
        if focal is not None and focal.status() in WAITING:
            self.select(focal.action_id)
            return
        first = next((card for card in cards if card.status() in WAITING), None)
        if first is not None:
            self.select(first.action_id)
        else:
            self.queue.set_selected("")

    # ---- geometry ----------------------------------------------------------------------------

    def queue_shown(self) -> bool:
        return self.width() >= QUEUE_MIN_STAGE

    def _place(self) -> None:
        width, height = self.width(), self.height()
        top = 24 if height < 640 else 56
        bottom = 16
        pad = 8
        show_queue = width >= QUEUE_MIN_STAGE
        if show_queue:
            card_w = max(CARD_MIN, min(CARD_MAX, width - 2 * pad - QUEUE_GAP - QUEUE_WIDTH))
            centred = (width - card_w) / 2
            x = max(pad, min(centred, width - pad - QUEUE_GAP - QUEUE_WIDTH - card_w))
        else:
            card_w = min(CARD_MAX + 40, width - 2 * pad)
            x = (width - card_w) / 2
        cards_top = top
        if self.batch_bar.isVisibleTo(self):
            bar_top = max(4, top - BatchBar.HEIGHT - 4) if top >= BatchBar.HEIGHT + 8 else top
            self.batch_bar.setGeometry(round(x), bar_top, round(card_w), BatchBar.HEIGHT)
            cards_top = max(top, bar_top + BatchBar.HEIGHT + 4)
        self.cards.setGeometry(round(x), cards_top, round(card_w), max(0, height - cards_top - bottom))
        self.queue.setVisible(show_queue)
        if show_queue:
            self.queue.setGeometry(round(x + card_w), top, QUEUE_GAP + QUEUE_WIDTH, max(0, height - top - bottom))

    def resizeEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        self._place()

    def showEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        self._place()

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return QSize(CARD_MIN, 200)

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        try:
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            painter.setPen(QPen(holo.LINE_STRONG, 1.0))
            leg = STAGE_BRACKET
            for x, y, dx, dy in ((rect.left(), rect.top(), 1, 1), (rect.right(), rect.top(), -1, 1),
                                 (rect.left(), rect.bottom(), 1, -1), (rect.right(), rect.bottom(), -1, -1)):
                painter.drawLine(QPointF(x, y), QPointF(x + dx * leg, y))
                painter.drawLine(QPointF(x, y), QPointF(x, y + dy * leg))
        finally:
            painter.end()
