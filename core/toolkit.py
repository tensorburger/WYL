"""WYL's own tools: every tools/*.py file that defines TOOL = OwnTool(...)."""

from __future__ import annotations

import importlib.util
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.table import Table
from rich.text import Text

from core.i18n import I18n

TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"


class ToolError(Exception):
    """An expected failure, shown as the translation of `key`."""

    def __init__(self, key: str, **values: Any) -> None:
        super().__init__(key)
        self.key = key
        self.values = values


@dataclass
class Context:
    """What a tool gets from WYL: the terminal and the translations."""

    console: Console
    i18n: I18n

    def t(self, key: str, **values: Any) -> str:
        return self.i18n.t(key, **values)

    def table(self, *columns: str) -> Table:
        table = Table(border_style="cyan")
        for column in columns:
            table.add_column(column, overflow="fold")
        return table

    @staticmethod
    def literal(text: str) -> Text:
        """Text from outside, shown as it is instead of being read as rich markup."""
        return Text(text)

    def mark(self, ok: bool | None) -> Text:
        """A coloured verdict: good, bad, or (None) just for information."""
        if ok is None:
            return Text("• " + self.t("tool.info"), style="cyan")
        if ok:
            return Text("✓ " + self.t("tool.good"), style="green")
        return Text("✗ " + self.t("tool.bad"), style="yellow")


@dataclass(frozen=True)
class OwnTool:
    name: str
    usage: str  # Arguments only, for example "<host> [ports]"
    description: str  # English; translated through "tool.<name>.description" if present
    run: Callable[[Context, list[str]], None]


def describe_tools(tools: dict[str, OwnTool]) -> list[str]:
    """One line per tool, for the AI's prompt."""
    return [
        # Small models copy the brackets that mark something as optional.
        f"wyl tool {tool.name} {re.sub(r'[][]', '', tool.usage)}".rstrip() + f": {tool.description}"
        for tool in tools.values()
    ]


def load_tools(directory: Path = TOOLS_DIR) -> tuple[dict[str, OwnTool], dict[str, str]]:
    """Return the usable tools by name, and the errors of files that failed to load."""
    tools: dict[str, OwnTool] = {}
    errors: dict[str, str] = {}
    for path in sorted(directory.glob("*.py")):
        if path.stem.startswith("_"):
            continue
        try:
            spec = importlib.util.spec_from_file_location(f"wyl_tool_{path.stem}", path)
            assert spec is not None and spec.loader is not None
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            tool = module.TOOL
            if not isinstance(tool, OwnTool):
                raise TypeError("TOOL must be an OwnTool")
            tools[tool.name] = tool
        except Exception as exc:  # A broken add-on must not take WYL down.
            errors[path.name] = f"{type(exc).__name__}: {exc}"
    return tools, errors
