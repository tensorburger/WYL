"""WYL's screen: tools to pick on the left, results on the right, one input line below.

The screen runs in the main thread. A worker thread does the work, and each question
asked meanwhile gets a short-lived thread of its own. Whatever needs the real terminal
(sudo's password, installations) runs in the main thread while the screen is away.
"""

from __future__ import annotations

import asyncio
import datetime
import ipaddress
import os
import queue
import re
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import (
    BufferControl,
    Dimension,
    DynamicContainer,
    FormattedTextControl,
    HSplit,
    Layout,
    VSplit,
    Window,
)
from prompt_toolkit.styles import Style
from rich.console import Group, RenderableType
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from core import banner
from core.agent import Agent, Stopped, Suggestion
from core.ai_bridge import AIBridge, BridgeError, parse_address
from core.checker import CommandChecker
from core.config import Config
from core.discovery import GROUPS, OTHER, FoundTool, discover
from core.executor import run_attached, visible
from core.i18n import I18n, UnknownLanguage
from core.job import Job
from core.scope import local_addresses
from core.screen import Item, ListControl, Log, Page, cut
from core.setup import (
    BLANK,
    RECIPES,
    TARGET_BLANKS,
    Action,
    ToolSetup,
    clean_target,
    fill,
    from_system,
    from_target,
    host_of,
    is_network,
)
from core.toolkit import describe_tools, load_tools

REPORT_DIR = Path.home() / "wyl-reports"
SHOWN_LINES = 15
MAX_DEVICES = 40
GUARD_SECONDS = 0.6  # An Enter meant for something else must not answer a new question.
WIDE = 76  # From this width on, list and results stand side by side.
FILE_BLANKS = ("file", "wordlist", "passwords")
COMMANDS = "target skip stop status output auto save install update host language help exit".split()

JOBS = [
    ("devices", "nmap -sn {network}"),
    ("services", "nmap -sV {host}"),
    ("website", "wyl tool headers {url}; wyl tool tls {host}"),
    ("audit", "wyl tool audit"),
]

STYLE = Style.from_dict(
    {
        "header": "bg:#1c1c2e #d0d0d0",
        "brand": "bg:#1c1c2e bold #00ffff",
        "online": "bg:#1c1c2e #5fd75f",
        "offline": "bg:#1c1c2e #ff5f5f",
        "title": "bold #00d7ff",
        "chosen": "bg:#005f87 bold #ffffff",
        "note": "#808080",
        "detail": "#a8a8a8",
        "line": "#444466",
        "hint": "bg:#1c1c2e #a0a0c0",
        "prompt": "bold #ff5fff",
    }
)


@dataclass
class Pending:
    """Something the work waits for. The page offers the answers; typing works as well."""

    kind: str  # "question" or "approval"
    page: Page
    default: bool = False
    answer: str = ""
    approved: bool = False
    cancelled: bool = False
    shown: float = field(default_factory=time.monotonic)
    done: threading.Event = field(default_factory=threading.Event)


class WylApp:
    """Implements core.agent.UI on a full screen."""

    def __init__(self, config: Config | None = None, shell: Callable[[str], object] = print) -> None:
        self.config = config or Config()
        self.shell = shell  # Carries out "install", "update" and the like on the terminal.
        self.i18n = I18n(self.config.language)
        self.bridge = AIBridge(self.config.llm)
        self.own_tools = load_tools()[0]
        self.bridge.own_tools = describe_tools(self.own_tools)
        self.setup = ToolSetup(self.bridge)
        self.checker = CommandChecker(self.bridge, self.i18n, lambda: self.tools)
        self.agent = Agent(self.bridge, self.checker, self.i18n, self, self.config.agent)
        self.tools: list[FoundTool] = []
        self.scanning = True
        self.model = ""  # Empty while the AI cannot be reached
        self.target = ""
        self.devices: dict[str, str] = {}  # Address -> name, seen in the user's networks

        self.pending: Pending | None = None
        self.worker: threading.Thread | None = None
        self.stop = threading.Event()
        self.next_task = ""
        self._status = ""
        self._last_output = ""
        self._closing = threading.Event()
        self._look_again = threading.Event()
        self._terminal_jobs: queue.Queue[Callable[[], object]] = queue.Queue()
        self._loop: asyncio.AbstractEventLoop | None = None

        self.log = Log(self._live)
        self.input = Buffer(multiline=False, on_text_changed=lambda _: self._typed())
        self._search: Page | None = None
        self.pages = [self._home()]
        if not self.config.data["setup_done"]:
            self.pages.append(self._language_page())
        self.screen = self._build_screen()
        self._welcome()

    # --- output -----------------------------------------------------------

    def show(self, entry: RenderableType) -> None:
        self.log.add(entry)
        self.refresh()

    def refresh(self) -> None:
        self.screen.invalidate()

    def say(self, key: str, style: str = "", **values: object) -> None:
        self.show(Text(self.i18n.t(key, **values), style=style))

    def _panel(self, key: str, body: RenderableType, style: str = "cyan") -> None:
        title = Text(self.i18n.t(key))
        self.show(Panel(body, title=title, title_align="left", border_style=style, padding=(0, 1)))

    def _welcome(self) -> None:
        self.log.add(banner.gradient(banner.WYL))
        self.log.add(Text(self.i18n.t("app.welcome")))
        self.log.add(Text(self.i18n.t("banner.legal"), style="dim"))
        if self.config.load_error:
            text = self.i18n.t("config.invalid", error=self.config.load_error)
            self.log.add(Text(text, style="yellow"))

    # --- core.agent.UI, called from the worker thread ---------------------

    def progress(self, text: str) -> None:
        self._status = text
        self.refresh()

    def learned(self, text: str) -> None:
        self.show(Text("→ " + text, style="green"))

    def suggest(self, suggestion: Suggestion, unasked: bool) -> None:
        body: list[Text] = [Text(visible(suggestion.command), style="bold")]
        if suggestion.reason:
            body.append(Text(suggestion.reason))
        if suggestion.replaced:
            first = visible(suggestion.replaced)
            body.append(Text(self.i18n.t("check.corrected", command=first), style="dim"))
        body += [Text("⚠ " + warning, style="yellow") for warning in suggestion.warnings]
        self._panel("agent.running" if unasked else "ai.command_title", Group(*body))

    def approve(self, default: bool) -> bool:
        t = self.i18n.t
        page = Page(t("ai.run"), index=0 if default else 1, hint=t("hint.approve"))
        pending = Pending("approval", page, default=default)
        page.items = [
            Item(t("answer.run"), lambda: self._answer(pending, approved=True)),
            Item(t("answer.no"), lambda: self._answer(pending)),
            Item(t("answer.explain"), lambda: self.chat(t("answer.explain_question"))),
        ]
        return self._wait(pending).approved

    def consent(self) -> bool:
        t = self.i18n.t
        self.say("agent.consent", style="bold")
        page = Page(t("agent.consent_title"), hint=t("hint.pending"))
        pending = Pending("approval", page, default=True)
        page.items = [
            Item(t("answer.always"), lambda: self._answer(pending, approved=True)),
            Item(t("answer.ask_each"), lambda: self._answer(pending)),
        ]
        return self._wait(pending).approved

    def ask(self, question: str) -> str:
        self._panel("agent.question", Markdown(question), style="magenta")
        t = self.i18n.t
        page = Page(t("agent.question"), hint=t("hint.question"))
        pending = Pending("question", page)
        page.items = [Item(t("answer.unknown"), lambda: self._answer(pending))]
        page.items += self._target_items(lambda text: self._answer(pending, text))
        return self._wait(pending).answer

    def _answer(self, pending: Pending, text: str = "", approved: bool = False) -> None:
        pending.answer, pending.approved = text, approved
        pending.done.set()

    def _wait(self, pending: Pending) -> Pending:
        self.pending = pending
        self._status = ""
        self.refresh()
        try:
            while not pending.done.wait(0.1):
                if self.stop.is_set():
                    raise Stopped
        finally:
            self.pending = None
            self.refresh()
        if pending.cancelled:
            raise Stopped
        return pending

    def finished_command(self, job: Job, exit_code: int | None) -> None:
        self._last_output = job.output().strip()
        self._notice_devices(self._last_output)
        lines = self._last_output.splitlines()
        if len(lines) > SHOWN_LINES:
            self.say("agent.more_output", style="dim", count=len(lines) - SHOWN_LINES)
        self.show(Text("\n".join("  " + line for line in lines[-SHOWN_LINES:]), style="dim"))
        if job.timed_out:
            self.say("agent.timed_out", style="yellow", minutes=self.config.agent["command_minutes"])
        elif exit_code:
            self.say("ai.exit_code", style="yellow", code=exit_code)

    def _notice_devices(self, output: str) -> None:
        """Remember addresses in the user's networks, to offer them as targets."""
        found = re.findall(r"(?:for (\S+) \()?(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d./])", output)
        for name, address in found:
            if address.endswith((".0", ".255")) or address.startswith("127."):
                continue
            if self.agent.scope.covers(address) and len(self.devices) < MAX_DEVICES:
                self.devices[address] = name or self.devices.get(address, "")

    def report(self, text: str) -> None:
        self._panel("agent.report", Markdown(text), style="green")

    def get_root(self) -> bool:
        """Let sudo ask for the password on the real terminal, then come back."""
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            return True
        granted = []
        done = threading.Event()

        def authenticate() -> None:
            print("\n" + self.i18n.t("agent.root"))
            try:
                granted.append(subprocess.call(["sudo", "-v"]) == 0)
            except (OSError, KeyboardInterrupt):
                pass
            finally:
                done.set()

        # Usually sudo still remembers the last time.
        try:
            if subprocess.run(["sudo", "-n", "-v"], capture_output=True).returncode == 0:
                return True
        except OSError:
            return False
        self.on_terminal(authenticate)
        while not done.wait(0.1):
            if self._closing.is_set():
                return False
        return bool(granted and granted[0])

    # --- worker -----------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self.worker is not None and self.worker.is_alive()

    def start(self, task: str) -> None:
        self._start_work(lambda: self.agent.run(task, self.stop))

    def _start_work(self, work: Callable[[], None]) -> None:
        self.stop = threading.Event()
        self.worker = threading.Thread(target=self._work, args=(work,), daemon=True)
        self.worker.start()

    def _work(self, work: Callable[[], None] | None) -> None:
        while work is not None:
            try:
                work()
            except Stopped:
                self.say("agent.stopped", style="yellow")
            except BridgeError as exc:
                self.say(exc.key, style="red", **exc.values)
            except Exception as exc:  # Show the bug instead of a screen that silently stands still.
                self.say("agent.crashed", style="red", error=f"{type(exc).__name__}: {exc}")
            self._status = ""
            # Typed while the previous task was still coming to its end.
            task, self.next_task = self.next_task, ""
            self.stop = threading.Event()
            work = (lambda: self.agent.run(task, self.stop)) if task and not self._closing.is_set() else None
        self.refresh()

    def chat(self, said: str, question: bool = True) -> threading.Thread:
        """Answer without disturbing the work; if it turns out to be an instruction, obey it."""

        def answer() -> None:
            try:
                text = self.agent.chat(said, question)
            except BridgeError as exc:
                self.say(exc.key, style="red", **exc.values)
            else:
                if text is None:
                    self.obey(said)
                else:
                    self._panel("ai.answer_title", Markdown(text), style="blue")

        self.say("agent.answering" if question else "agent.reading", style="dim")
        thread = threading.Thread(target=answer, daemon=True)
        thread.start()
        return thread

    def obey(self, task: str) -> None:
        """Do something now. The newest instruction wins over whatever is going on."""
        if self.busy:
            self.say("agent.now", style="green")
            self.next_task = task  # The worker starts it as soon as it has let go.
            self.stop_work()
        else:
            self.start(task)

    # --- running an action from the list ----------------------------------

    def start_action(self, action: Action) -> None:
        if self.busy:
            self.say("agent.busy", style="yellow")
            return
        self.show(Text("\n› " + action.title, style="bold magenta"))
        self._start_work(lambda: self._act(action))

    def _act(self, action: Action) -> None:
        values = {blank: self._value(blank) for blank in action.blanks}
        known = set(self.devices)
        self.agent.run_action(action.title, fill(action.command, values), action.trusted, self.stop)
        if "network" in values and set(self.devices) - known:
            self.open(self._target_page())  # The natural next step is to pick one of them.

    def _value(self, blank: str) -> str:
        """Fill a blank from the target or the system; only ask if that is not possible."""
        if blank in TARGET_BLANKS:
            value = from_target(blank, self.target)
            while not value:
                target = clean_target(self._ask_value(blank, self._target_items, blank))
                value = from_target(blank, target)
                if value:
                    self.set_target(target)
                else:
                    self.say("target.invalid", style="yellow")
            return value
        value = "" if blank in ("file", "text", "username", "args") else from_system(blank)
        while not value:
            value = self._ask_value(blank).strip()
            if blank in FILE_BLANKS and value:
                path = Path(value.strip("'\"")).expanduser()
                value = str(path.absolute()) if path.is_file() else ""
                if not value:
                    self.say("value.no_file", style="yellow", path=path)
            elif blank == "args":
                return value
            elif value.startswith("-"):
                value = ""  # Would be read as an option.
        return value

    def _ask_value(self, blank: str, suggest: Callable | None = None, *args: str) -> str:
        t = self.i18n.t
        self.say(f"value.{blank}", style="bold magenta")
        page = Page(t(f"value.{blank}"), hint=t("hint.value"))
        pending = Pending("question", page)

        def cancel() -> None:
            pending.cancelled = True
            pending.done.set()

        if suggest is not None:
            page.items = suggest(lambda text: self._answer(pending, text), *args)
        page.items.append(Item(t("common.cancel"), cancel))
        return self._wait(pending).answer

    # --- target -----------------------------------------------------------

    def set_target(self, target: str) -> None:
        self.target = target
        self.agent.scope.learn(target)
        self.agent.scope.add(target if is_network(target) else host_of(target))
        self.say("target.set", style="green", target=target)

    def _target_items(self, choose: Callable[[str], object], blank: str = "") -> list[Item]:
        """The user's networks, the devices found there, and this computer."""
        t = self.i18n.t

        def item(label: str, target: str) -> Item:
            return Item(label, lambda: choose(target), note=target if label != target else "")

        networks = []
        for name, address in local_addresses():
            network = str(ipaddress.ip_network(address, strict=False))
            networks.append(item(t("target.network", name=name), network))
        machines = [
            Item(address, lambda address=address: choose(address), note=name)
            for address, name in sorted(self.devices.items(), key=lambda d: ipaddress.ip_address(d[0]))
        ]
        machines.append(item(t("target.this"), "127.0.0.1"))
        match blank:
            case "network":
                return networks
            case "domain":
                return []
            case "host" | "url":
                return machines
        return networks + machines

    def _target_page(self) -> Page:
        def choose(target: str) -> None:
            self.back()
            self.set_target(target)

        t = self.i18n.t
        return Page(t("target.title"), self._target_items(choose), hint=t("hint.target"))

    # --- pages ------------------------------------------------------------

    def page(self) -> Page:
        """The list on display: a question first, then what matches the input, else the menu."""
        if self._search is not None:
            return self._search
        pending = self.pending
        return pending.page if pending is not None else self.pages[-1]

    def open(self, page: Page) -> None:
        self.pages.append(page)
        self.refresh()

    def back(self) -> None:
        if len(self.pages) > 1:
            self.pages.pop()

    def _home(self) -> Page:
        t = self.i18n.t
        items = [
            self._action_item(Action(t(f"job.{key}"), command, trusted=True)) for key, command in JOBS
        ]
        if self.scanning:
            items.append(Item(t("discover.scanning"), lambda: None))
        elif self.tools:
            items.append(self._group_item(t("page.all"), self.tools))
        for group in [*GROUPS, OTHER]:
            members = [tool for tool in self.tools if group in tool.groups]
            if members:
                items.append(self._group_item(t(f"group.{group}"), members))
        items.append(self._group_item(t("page.own"), self._own_as_found()))
        items += [
            Item(t("page.target"), lambda: self.open(self._target_page()), detail=t("agent.help_target")),
            Item(t("page.install"), lambda: self._run_shell("install"), detail=t("help.install")),
            Item(t("page.update"), lambda: self._run_shell("update"), detail=t("help.update")),
            Item(t("page.update_wyl"), self._update_wyl, detail=t("help.update_wyl")),
            Item(t("page.language"), lambda: self.open(self._language_page()), note=self.i18n.name),
            Item(t("page.help"), self._show_help),
            Item(t("page.exit"), self.leave),
        ]
        return Page(t("page.home"), items)

    def _own_as_found(self) -> list[FoundTool]:
        found = []
        for tool in self.own_tools.values():
            key = f"tool.{tool.name}.description"
            text = self.i18n.t(key)
            name = f"wyl {tool.name}"
            found.append(FoundTool(name, tool.description if text == key else text, [name]))
        return found

    def _group_item(self, title: str, members: list[FoundTool]) -> Item:
        def show() -> None:
            self.open(Page(title, [self._tool_item(tool) for tool in members]))

        names = ", ".join(tool.name for tool in members[:12])
        return Item(title, show, note=str(len(members)), detail=names)

    def _tool_item(self, tool: FoundTool) -> Item:
        return Item(
            tool.name,
            lambda: self._open_tool(tool),
            note=tool.description,
            detail=tool.description,
        )

    def _action_item(self, action: Action) -> Item:
        return Item(action.title, lambda: self.start_action(action), detail=lambda: self._preview(action))

    def _preview(self, action: Action) -> str:
        """The command as it would run now. What is still open is named in words."""

        def value(match: re.Match[str]) -> str:
            blank = match[1]
            known = from_target(blank, self.target) if blank in TARGET_BLANKS else ""
            return known or f"‹{self.i18n.t(f'blank.{blank}')}›"

        return "$ " + BLANK.sub(value, action.command)

    def _open_tool(self, tool: FoundTool) -> None:
        """What a tool can do, ready to run: built in, or worked out by the AI from its help."""
        t = self.i18n.t
        page = Page(tool.name, context=tool.name)
        own = tool.name.startswith("wyl ")
        built_in = [
            Action(t(f"action.{key}"), command, trusted=True)
            for key, command in RECIPES.get(tool.name.lower(), [])
        ]
        if own and not built_in:  # An add-on by the user
            usage = self.own_tools[tool.name.removeprefix("wyl ")].usage
            command = f"wyl tool {tool.name.removeprefix('wyl ')}"
            built_in = [Action(t("action.run"), command + (" {args}" if usage else ""))]
        extra: list[Item] = []
        if tool.commands and not own:
            if len(tool.commands) > 1:
                members = [
                    FoundTool(name, tool.description, [name], tool.groups, None, tool.help_options)
                    for name in tool.commands
                ]
                extra.append(self._group_item(t("tool_page.programs"), members))
            program = tool.commands[0]
            extra.append(
                Item(t("tool_page.open"), lambda: self._open_program(program), detail=t("tool_page.open_hint"))
            )
        question = t("tool_page.about_question", tool=tool.name, description=tool.description)
        extra.append(Item(t("tool_page.about"), lambda: self.chat(question), detail=tool.description))

        def prepare() -> None:
            waiting = Item(t("tool_page.preparing", tool=tool.name), lambda: None)
            page.items = [*map(self._action_item, built_in), waiting, *extra]
            threading.Thread(target=self._prepare, args=(tool, page, waiting, prepare), daemon=True).start()

        page.items = [*map(self._action_item, built_in), *extra]
        self.open(page)
        if tool.commands and not own:
            if built_in:
                more = Item(t("tool_page.more"), prepare, detail=t("tool_page.more_hint"))
                page.items.insert(len(built_in), more)
            else:
                prepare()

    def _prepare(self, tool: FoundTool, page: Page, waiting: Item, again: Callable[[], None]) -> None:
        """Replace the waiting item by actions the AI wrote. Runs in a thread of its own."""
        t = self.i18n.t
        program = tool.commands[0]
        try:
            help_text = self.checker.help_for(program, [])
            if not help_text:
                result = [Item(t("tool_page.no_help"), lambda: None)]
            else:
                actions = self.setup.prepare(program, [program], help_text, self.i18n.english_name)
                known = {command for _, command in RECIPES.get(tool.name.lower(), [])}
                result = [self._action_item(a) for a in actions if a.command not in known]
                result = result or [Item(t("tool_page.nothing"), lambda: None)]
        except BridgeError as exc:
            result = [Item(t("tool_page.retry"), again, detail=t(exc.key, **exc.values))]
        except Exception as exc:
            result = [Item(t("tool_page.retry"), again, detail=f"{type(exc).__name__}: {exc}")]
        place = page.items.index(waiting)
        page.items = [*page.items[:place], *result, *page.items[place + 1 :]]
        self.refresh()

    def _open_program(self, program: str) -> None:
        """For programs that want the keyboard or a window of their own."""

        def run() -> None:
            print(f"\n$ {program}\n")
            run_attached([program])

        self.on_terminal(run, pause=True)

    def _language_page(self) -> Page:
        page = Page("Language · Dil · Sprache")
        likely = self.i18n.name
        if not self.config.data["setup_done"]:
            try:
                likely = I18n(self.i18n.resolve(os.environ.get("LANG", "")[:2])).name  # "tr_TR.UTF-8"
            except UnknownLanguage:
                pass
        for number, code in enumerate(self.i18n.available()):
            name = I18n(code).name
            page.items.append(Item(name, lambda code=code: self._choose_language(code)))
            if name == likely:
                page.index = number
        return page

    def _choose_language(self, code: str) -> None:
        first_time = not self.config.data["setup_done"]
        self.config.data["setup_done"] = True
        self._set_language(code)
        if first_time:
            self.log.clear()
            self._welcome()

    # --- input ------------------------------------------------------------

    def _typed(self) -> None:
        """While typing, the list shows what the words so far could mean."""
        text = self.input.text.strip()
        pending = self.pending
        if text.startswith("/") and " " not in text and not (pending and pending.kind == "question"):
            items = [self._command_item(name) for name in COMMANDS if name.startswith(text[1:].lower())]
        elif pending is None and len(text) >= 2 and " " not in text and not text.startswith("?"):
            items = self._matches(text.lower())
        else:
            items = []
        self._search = Page(self.i18n.t("page.search"), items) if items else None

    def _command_item(self, name: str) -> Item:
        def run() -> None:
            if name == "host":
                self.input.text = "/host "
                self.input.cursor_position = len(self.input.text)
            else:
                self._command(name, "")

        return Item("/" + name, run, detail=self.i18n.t(f"agent.help_{name}"))

    def _matches(self, text: str) -> list[Item]:
        def rank(tool: FoundTool) -> int:
            names = [tool.name.lower(), *(name.lower() for name in tool.commands)]
            if any(name.startswith(text) for name in names):
                return 0
            if any(text in name for name in names):
                return 1
            return 2 if re.search(rf"\b{re.escape(text)}", tool.description.lower()) else 3

        ranked = sorted(((rank(tool), tool.name.lower(), tool) for tool in self.tools), key=lambda r: r[:2])
        items = [self._tool_item(tool) for number, _, tool in ranked if number < 3]
        menu = [item for item in self._home().items if text in item.label.lower()]
        return items + menu

    def enter(self) -> None:
        """The Enter key: chooses from the list if it belongs to the input, else sends the text."""
        text = self.input.text.strip()
        if text and self._search is None:
            self.input.reset()
            self.handle(text)
            return
        pending = self.pending
        if self._search is None and pending is not None:
            if time.monotonic() - pending.shown < GUARD_SECONDS:
                return
        item = self.page().selected
        self.input.reset()  # Also closes the search.
        self._search = None
        if item is not None:
            item.run()

    def escape(self) -> None:
        """One step back."""
        if self.input.text:
            self.input.reset()
        elif self.pending is not None:
            if self.pending.kind == "question":
                self.pending.cancelled = True
            self.pending.done.set()  # An approval stays False.
        else:
            self.back()

    def handle(self, line: str) -> None:
        """React to text the user has sent."""
        line = line.strip()
        pending = self.pending
        if line.startswith("/"):
            name, _, argument = line[1:].partition(" ")
            if name.lower() in COMMANDS:
                self._command(name.lower(), argument.strip())
                return
            if pending is None or pending.kind != "question":  # Else it may be a path.
                self.say("agent.unknown_command", style="red", command="/" + name)
                return
        if not line.strip("? "):
            return
        self.show(Text("\n› " + line, style="bold magenta"))

        first, _, rest = line.partition(" ")
        if first.lower() == "wyl" and pending is None:
            word, _, request = rest.strip().partition(" ")
            if word.lower() == "update":
                self._command("update", request.strip())
                return
            if word.lower() != "ai":
                self._run_shell(rest.strip() or "help")
                return
            line = request.strip()
            if not line:
                return

        if pending is not None and pending.kind == "approval":
            approved = self.i18n.yes_no(line)
            if approved is None:
                self.chat(line.lstrip("? "), question=self.i18n.is_question(line))
            else:
                self._answer(pending, approved=approved)
        elif pending is not None:
            if line.startswith("?") or line.endswith("?"):
                self.chat(line.lstrip("? "))
            else:
                self._answer(pending, line)
        elif line.startswith("?"):
            self.chat(line.lstrip("? "))
        elif self.busy and self.stop.is_set():
            self.next_task = line
            self.say("agent.queued", style="dim")
        elif self.busy and self.i18n.yes_no(line):
            job = self.agent.job
            self.say("agent.doing", style="green", what=visible(job.command) if job else self._status)
        elif self.busy:
            self.chat(line, question=self.i18n.is_question(line))
        elif self.pages[-1].context:
            self.start(f"{line}\n(The user has the tool {self.pages[-1].context} open.)")
        else:
            self.start(line)

    def _command(self, name: str, argument: str) -> None:
        match name:
            case "exit":
                self.leave()
            case "help":
                self._show_help()
            case "target":
                target = clean_target(argument)
                if target:
                    self.set_target(target)
                else:
                    self.open(self._target_page())
            case "skip":
                job = self.agent.job
                if job is None:
                    self.say("agent.nothing_runs", style="dim")
                else:
                    job.stop()
                    self.say("agent.skipping", style="yellow")
            case "stop":
                if self.busy:
                    self.stop_work()
                    self.say("agent.stopping", style="yellow")
                else:
                    self.say("agent.nothing_runs", style="dim")
            case "status":
                self._show_status()
            case "output":
                job = self.agent.job
                text = job.output() if job else self._last_output
                self.show(Text(text or self.i18n.t("ai.no_output")))
            case "auto":
                self._set_auto(argument)
            case "save":
                self._save()
            case "update" if argument == "wyl":
                self._update_wyl()
            case "install" | "update":
                self._run_shell(f"{name} {argument}".strip())
            case "host":
                self._set_host(argument)
            case "language":
                if argument:
                    self._set_language(argument)
                else:
                    self.open(self._language_page())

    def _show_help(self) -> None:
        t = self.i18n.t
        table = Table(border_style="cyan", show_header=False)
        table.add_column(style="bold cyan", no_wrap=True)
        table.add_column()
        for keys, key in [("↑ ↓  Enter", "list"), ("Esc", "back"), ("PgUp PgDn", "scroll")]:
            table.add_row(keys, t(f"keys.{key}"))
        table.add_row("Ctrl+C", t("agent.help_skip"))
        table.add_row("F2", t("agent.help_target"))
        table.add_row("? ...", t("agent.help_question"))
        usage = {"auto": " on|off", "host": " <ip:port>", "target": " <...>", "update": " [wyl]"}
        for name in COMMANDS:
            table.add_row("/" + name + usage.get(name, ""), t(f"agent.help_{name}"))
        table.add_row("Shift", t("keys.copy"))
        self.show(table)

    def _show_status(self) -> None:
        if not self.agent.task:
            self.say("agent.no_task", style="dim")
            return
        self.show(Text(self.agent.task, style="bold"))
        for step in list(self.agent.steps):
            if step.command:
                self.show(Text("• " + visible(step.title)))
        if job := self.agent.job:
            self.say("agent.runs_for", style="cyan", command=visible(job.command), seconds=job.seconds())

    def _set_auto(self, argument: str) -> None:
        # Without "on" or "off" it switches to the other one.
        self.agent.unasked = argument == "on" if argument in ("on", "off") else not self.agent.unasked
        self.say("agent.auto_on" if self.agent.unasked else "agent.auto_off", style="green")

    def _save(self) -> None:
        if not self.agent.task:
            self.say("agent.no_task", style="dim")
            return
        path = REPORT_DIR / f"{datetime.datetime.now():%Y-%m-%d-%H%M%S}.md"
        try:
            REPORT_DIR.mkdir(mode=0o700, exist_ok=True)
            path.write_text(self.agent.as_markdown(), encoding="utf-8")
            path.chmod(0o600)  # Findings about a system are confidential.
        except OSError as exc:
            self.say("agent.save_failed", style="red", error=exc)
        else:
            self.say("agent.saved", style="green", path=path)

    def _save_config(self) -> None:
        try:
            self.config.save()
        except OSError as exc:
            self.say("config.save_failed", style="yellow", error=exc)

    def _set_host(self, address: str) -> None:
        parsed = parse_address(address)
        if parsed is None:
            self.say("error.host_usage", style="red")
            return
        self.bridge.set_server(*parsed)
        self.say("host.saved", style="green", url=self.bridge.base_url)
        self._save_config()
        self._look_again.set()

    def _set_language(self, name: str) -> None:
        try:
            self.config.data["language"] = self.i18n.set_language(name)
        except UnknownLanguage:
            available = ", ".join(self.i18n.available())
            self.say("language.unknown", style="red", name=name or "?", available=available)
            return
        self.pages = [self._home()]
        self.say("language.changed", style="green", name=self.i18n.name)
        self._save_config()

    def interrupt(self) -> None:
        """Ctrl+C ends the smallest thing that is going on."""
        if self.agent.job is not None:
            self._command("skip", "")
        elif self.pending is not None or self.input.text:
            self.escape()
        elif self.busy:
            self._command("stop", "")
        else:
            self.say("agent.interrupt_hint", style="dim")

    def stop_work(self) -> None:
        self.stop.set()
        if self.agent.job is not None:
            self.agent.job.stop()

    # --- the real terminal ------------------------------------------------

    def on_terminal(self, job: Callable[[], object], pause: bool = False) -> None:
        """Run something in the main thread while the screen is away. Returns at once."""

        def run() -> None:
            try:
                job()
            except KeyboardInterrupt:
                print()
            if pause:
                try:
                    input("\n" + self.i18n.t("app.return"))
                except (EOFError, KeyboardInterrupt):
                    pass

        self._terminal_jobs.put(run)
        self._close_screen()

    def _close_screen(self) -> None:
        loop = self._loop
        if loop is not None:
            try:
                loop.call_soon_threadsafe(self._exit_screen)
            except RuntimeError:
                pass  # Closed in this moment; run() looks at the jobs anyway.

    def _exit_screen(self) -> None:
        if self.screen.is_running and not self.screen.is_done:
            self.screen.exit()

    def _run_shell(self, line: str) -> None:
        def run() -> None:
            self.shell(line)
            self.i18n.set_language(self.config.language)  # It may have been changed there.
            self.scanning = True
            self.pages = [self._home()]
            self._look_again.set()

        self.on_terminal(run, pause=True)

    def _update_wyl(self) -> None:
        if self.busy:  # The new version replaces this process.
            self.say("agent.busy", style="yellow")
        else:
            self._run_shell("update wyl")

    def leave(self) -> None:
        self._closing.set()
        self._look_again.set()
        self._close_screen()

    # --- screen -----------------------------------------------------------

    def _live(self) -> RenderableType | None:
        """What is going on right now, below the log."""
        dot = "●○"[int(time.monotonic() * 2) % 2]
        if job := self.agent.job:
            lines = [line for line in job.output().splitlines() if line.strip()][-5:]
            text = Text(f"\n{dot} {visible(job.command)} · {job.seconds()} s", style="bold cyan")
            return Group(text, *(Text("  " + line, style="dim", no_wrap=True) for line in lines))
        return Text(f"\n{dot} {self._status}", style="cyan") if self._status else None

    def _header(self) -> StyleAndTextTuples:
        t = self.i18n.t
        state = f"● {self.model}" if self.model else "● " + t("app.no_ai")
        parts = [
            ("class:brand", " WYL "),
            ("class:header", f"│ {t('app.target')}: {self.target or '—'} (F2) │ "),
            ("class:online" if self.model else "class:offline", state),
        ]
        if self.tools:
            parts.append(("class:header", f" │ {t('discover.total', count=len(self.tools))}"))
        return parts

    def _prompt(self) -> StyleAndTextTuples:
        if self.pending is not None:
            label = self.i18n.t("agent.prompt_answer")
        else:
            label = self.i18n.t("agent.prompt_busy") if self.busy else "wyl"
        return [("class:prompt", f" {label} › ")]

    def _hint(self) -> StyleAndTextTuples:
        """Says what Enter would do now, so that nobody has to guess."""
        t = self.i18n.t
        page = self.page()
        text = self.input.text.strip()
        if text and self._search is None:
            if self.pending is not None:
                what = t("hint.send_answer")
            else:
                what = t("hint.send_question" if self.busy or text.startswith("?") else "hint.send_task")
        elif self._search is None and page.hint:
            what = page.hint
        elif page.selected is not None:
            what = f"Enter: {page.selected.label}"
        else:
            what = t("hint.write")
        return [("class:hint", f" {what}  ·  {t('hint.keys')}")]

    def _detail(self) -> StyleAndTextTuples:
        selected = self.page().selected
        detail = selected.detail if selected else ""
        return [("class:detail", visible(detail() if callable(detail) else detail))]

    def _build_screen(self) -> Application[None]:
        def text(content: Callable[[], StyleAndTextTuples], **options: object) -> Window:
            return Window(FormattedTextControl(content), **options)

        title = text(lambda: [("class:title", " " + cut(self.page().title, 200))], height=1)
        choices = Window(ListControl(self.page, self.enter), height=Dimension(min=3, weight=1))
        detail = text(self._detail, height=Dimension(max=4), wrap_lines=True, dont_extend_height=True)
        menu = HSplit([title, choices, Window(height=1, char="─", style="class:line"), detail])
        log = Window(self.log, height=Dimension(min=3, weight=1))
        side_by_side = VSplit(
            [
                HSplit([menu], width=lambda: Dimension.exact(self._menu_width())),
                Window(width=1, char="│", style="class:line"),
                log,
            ]
        )
        stacked = HSplit([log, Window(height=1, char="─", style="class:line"), menu])
        entry = Window(BufferControl(self.input), height=1)
        prompt = text(self._prompt, height=1, dont_extend_width=True)
        root = HSplit(
            [
                text(self._header, height=1, style="class:header"),
                DynamicContainer(lambda: side_by_side if self._columns() >= WIDE else stacked),
                text(self._hint, height=1, style="class:hint"),
                VSplit([prompt, entry]),
            ]
        )
        return Application(
            layout=Layout(root, focused_element=entry),
            key_bindings=self._keys(),
            style=STYLE,
            full_screen=True,
            mouse_support=True,
            refresh_interval=0.5,
        )

    def _columns(self) -> int:
        return get_app().output.get_size().columns

    def _menu_width(self) -> int:
        return max(32, min(self._columns() * 2 // 5, 52))

    def _keys(self) -> KeyBindings:
        keys = KeyBindings()

        def bind(action: Callable[[], object], *names: str) -> None:
            for name in names:
                keys.add(name)(lambda event: action())

        bind(lambda: self.page().move(-1), "up")
        bind(lambda: self.page().move(1), "down")
        bind(self.enter, "enter")
        bind(self.escape, "escape")
        bind(self.interrupt, "c-c")
        bind(lambda: self.log.scroll(self.log.page_size()), "pageup")
        bind(lambda: self.log.scroll(-self.log.page_size()), "pagedown")
        bind(self._show_help, "f1")
        bind(lambda: self._command("target", "") if self.pending is None else None, "f2")
        bind(self.leave, "c-q")
        bind(lambda: None if self.input.text else self.leave(), "c-d")

        @keys.add("left")
        def left(event: object) -> None:
            if self.input.text:
                self.input.cursor_left()
            else:
                self.back()

        @keys.add("right")
        def right(event: object) -> None:
            if self.input.text:
                self.input.cursor_right()
            elif self.pending is None:
                self.enter()

        return keys

    # --- main loop --------------------------------------------------------

    def _watch(self) -> None:
        """Finds the tools and keeps an eye on the AI server, in a thread of its own."""
        while not self._closing.is_set():
            if self.scanning:
                tools = discover()
                self.bridge.installed = [tool.commands[0] for tool in tools if tool.commands]
                self.tools, self.scanning = tools, False
                index = self.pages[0].index
                self.pages[0] = self._home()
                self.pages[0].index = index
                self.refresh()
            try:
                self.model = self.bridge.find_model()
            except BridgeError:
                self.model = ""
            self.refresh()
            self._look_again.wait(60 if self.model else 10)
            self._look_again.clear()

    def _entered(self) -> None:
        self._loop = asyncio.get_running_loop()
        self.screen.ttimeoutlen = 0.05  # Esc reacts at once.
        if not self._terminal_jobs.empty() or self._closing.is_set():
            self._exit_screen()

    def run(self, task: str = "") -> None:
        threading.Thread(target=self._watch, daemon=True).start()
        if task:
            self.handle(task)
        try:
            while not self._closing.is_set():
                self.screen.run(pre_run=self._entered)
                self._loop = None
                while not self._terminal_jobs.empty():
                    self._terminal_jobs.get()()
        finally:
            self._closing.set()
            self.stop_work()
            if self.worker is not None:
                self.worker.join(timeout=7)  # Long enough for a command to be killed.
        print(self.i18n.t("common.bye"))
