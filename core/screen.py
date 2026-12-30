"""The two moving parts of WYL's screen: a list to choose from and a log to read.

Nothing here knows about tools or the AI.
"""

from __future__ import annotations

import io
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from prompt_toolkit.data_structures import Point
from prompt_toolkit.formatted_text import ANSI, StyleAndTextTuples, to_formatted_text
from prompt_toolkit.formatted_text.utils import split_lines
from prompt_toolkit.layout.controls import UIContent, UIControl
from prompt_toolkit.mouse_events import MouseEvent, MouseEventType
from prompt_toolkit.utils import get_cwidth
from rich.console import Console, RenderableType

MAX_ENTRIES = 400
WHEEL_LINES = 3


@dataclass
class Item:
    label: str
    run: Callable[[], object]
    note: str = ""  # Behind the label, as far as there is room
    detail: str | Callable[[], str] = ""  # Below the list while the item is selected


@dataclass
class Page:
    """One list. Pages are stacked: choosing an item may open the next page."""

    title: str
    items: list[Item] = field(default_factory=list)
    index: int = 0
    hint: str = ""  # Shown instead of the usual hint
    context: str = ""  # Name of the tool this page is about

    @property
    def selected(self) -> Item | None:
        return self.items[self.index] if self.index < len(self.items) else None

    def move(self, step: int) -> None:
        self.index = max(0, min(self.index + step, len(self.items) - 1))


def cut(text: str, width: int) -> str:
    """Shorten to a number of terminal columns; some characters are two wide."""
    text = " ".join(text.split())
    if get_cwidth(text) <= width:
        return text
    kept, used = "", 1
    for char in text:
        used += get_cwidth(char)
        if used > width:
            break
        kept += char
    return kept + "…" if width > 0 else ""


class ListControl(UIControl):
    def __init__(self, page: Callable[[], Page], choose: Callable[[], None]) -> None:
        self._page = page
        self._choose = choose

    def create_content(self, width: int, height: int | None) -> UIContent:
        page = self._page()
        page.move(0)  # The list may have become shorter.

        def line(number: int) -> StyleAndTextTuples:
            item = page.items[number]
            chosen = number == page.index
            text = cut(item.label, width - 2)
            room = width - 2 - get_cwidth(text) - 2
            note = "  " + cut(item.note, room) if item.note and room > 3 else ""
            padding = " " * max(width - 2 - get_cwidth(text + note), 0)
            if chosen:
                return [("class:chosen", f"▸ {text}{note}{padding}")]
            return [("class:item", f"  {text}"), ("class:note", note + padding)]

        return UIContent(
            get_line=line,
            line_count=len(page.items),
            cursor_position=Point(0, page.index),  # Keeps the selection visible.
            show_cursor=False,
        )

    def mouse_handler(self, mouse_event: MouseEvent) -> object:
        page = self._page()
        match mouse_event.event_type:
            case MouseEventType.SCROLL_UP:
                page.move(-1)
            case MouseEventType.SCROLL_DOWN:
                page.move(1)
            case MouseEventType.MOUSE_UP if mouse_event.position.y < len(page.items):
                # The first click selects and shows the details, the second one chooses.
                if page.index == mouse_event.position.y:
                    self._choose()
                else:
                    page.index = mouse_event.position.y
            case _:
                return NotImplemented
        return None


class Log(UIControl):
    """Rich output in a scrollable pane. add() may be called from any thread."""

    def __init__(self, live: Callable[[], RenderableType | None]) -> None:
        self._live = live  # Shown at the end for as long as it returns something
        self._entries: list[RenderableType] = []
        self._drawn: list[list[StyleAndTextTuples]] = []
        self._width = 0
        self._above = 0  # Lines between the bottom of the pane and the end of the log
        self._total = self._height = 0
        self._lock = threading.Lock()

    def add(self, entry: RenderableType) -> None:
        with self._lock:
            self._entries.append(entry)
            self._above = 0
            if len(self._entries) > MAX_ENTRIES:
                del self._entries[0]
                del self._drawn[:1]

    def clear(self) -> None:
        with self._lock:
            self._entries, self._drawn, self._above = [], [], 0

    def scroll(self, lines: int) -> None:
        """Positive: towards older entries."""
        self._above = max(0, min(self._above + lines, self._total - self._height))

    def page_size(self) -> int:
        return max(self._height - 2, 1)

    def create_content(self, width: int, height: int | None) -> UIContent:
        height = height or 1
        with self._lock:
            if width != self._width:
                self._drawn, self._width = [], width
            for entry in self._entries[len(self._drawn) :]:
                self._drawn.append(draw(entry, width))
            lines = [line for entry in self._drawn for line in entry]
        live = self._live()
        if live is not None:
            lines += draw(live, width)
        self._total, self._height = len(lines), height
        self.scroll(0)
        end = len(lines) - self._above
        shown = lines[max(end - height, 0) : end]
        return UIContent(get_line=lambda i: shown[i], line_count=len(shown), show_cursor=False)

    def mouse_handler(self, mouse_event: MouseEvent) -> object:
        match mouse_event.event_type:
            case MouseEventType.SCROLL_UP:
                self.scroll(WHEEL_LINES)
            case MouseEventType.SCROLL_DOWN:
                self.scroll(-WHEEL_LINES)
            case _:
                return NotImplemented
        return None


def draw(entry: RenderableType, width: int) -> list[StyleAndTextTuples]:
    buffer = io.StringIO()
    console = Console(
        file=buffer, force_terminal=True, width=max(width, 10), color_system="truecolor",
        legacy_windows=False,
    )
    console.print(entry)
    return list(split_lines(to_formatted_text(ANSI(buffer.getvalue().rstrip("\n")))))
