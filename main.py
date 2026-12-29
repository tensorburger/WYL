"""WYL (Workflow Your Lab): entry point, banner and interactive shell."""

from __future__ import annotations

import datetime
import shlex
import sys
from dataclasses import dataclass

from prompt_toolkit import PromptSession
from prompt_toolkit.formatted_text import FormattedText
from rich.console import Console, Group
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from core import banner
from core.ai_bridge import AIBridge, BridgeError, parse_address
from core.checker import CommandChecker
from core.config import Config
from core.discovery import GROUPS, OTHER, FoundTool, discover, select
from core.executor import SAFE_PROGRAMS, Risk, assess, find_program, run_captured, visible
from core.i18n import I18n, UnknownLanguage
from core.installer import Installer, missing_from, tools_in
from core.toolkit import Context, ToolError, describe_tools, load_tools
from core.updater import Updater, is_due

VERSION = "1.0.0"

SIMPLE_COMMANDS = {"help", "status", "clear", "install", "update", "tool", "discover", "exit"}
ALIASES = {"quit": "exit", "?": "help", "tools": "tool"}


@dataclass
class Command:
    name: str
    argument: str = ""


def parse(line: str) -> Command | None:
    """Interpret one line of input. Text that is not a command goes to the AI."""
    line = line.strip()
    if not line:
        return None
    first, _, rest = line.partition(" ")
    prefixed = first.lower() == "wyl"
    if prefixed:
        line = rest.strip()
        if not line:
            return Command("help")
        first, _, rest = line.partition(" ")

    rest = rest.strip()
    name = ALIASES.get(first.lower(), first.lower())
    if name in SIMPLE_COMMANDS and not rest:
        return Command(name)
    if name.startswith("language.") and not rest:
        return Command("language", name.removeprefix("language."))
    if name == "language" and (prefixed or not rest):
        return Command("language", rest)
    if prefixed:
        if name in ("ai", "host", "tool", "update", "discover"):
            return Command(name, rest)
        return Command("unknown", line)
    if name == "host" and parse_address(rest):
        return Command("host", rest)
    return Command("ai", line)


class App:
    def __init__(self, config: Config | None = None, console: Console | None = None) -> None:
        self.console = console or Console()
        self.config = config or Config()
        self.i18n = I18n(self.config.language)
        self.bridge = AIBridge(self.config.llm)
        self.installer = Installer(self.console, self.i18n)
        self.updater = Updater(self.console, self.i18n)
        self.tools, self.tool_errors = load_tools()
        self.bridge.own_tools = describe_tools(self.tools)
        self._found: list[FoundTool] | None = None
        self.checker = CommandChecker(self.bridge, self.i18n, self.found_tools)
        self._ai_status = Text()

    # --- output -----------------------------------------------------------

    def say(self, key: str, style: str = "", **values: object) -> None:
        self.console.print(Text(self.i18n.t(key, **values), style=style))

    def check_ai(self) -> None:
        t = self.i18n.t
        try:
            with self.console.status(t("banner.ai")):
                model = self.bridge.find_model()
            self._ai_status = Text("● " + t("ai.online", model=model), style="green")
        except BridgeError as exc:
            key = "ai.no_model" if exc.key == "ai.no_model" else "ai.offline"
            self._ai_status = Text("● " + t(key, url=self.bridge.base_url), style="red")

    def found_tools(self, rescan: bool = False) -> list[FoundTool]:
        """The security tools on this system; scanned once and then remembered."""
        if self._found is None or rescan:
            with self.console.status(self.i18n.t("discover.scanning")):
                self._found = discover()
            self.bridge.installed = [tool.commands[0] for tool in self._found if tool.commands]
        return self._found

    def show_banner(self) -> None:
        t = self.i18n.t
        self.check_ai()
        found = self.found_tools()
        count = [Text.assemble((t("banner.tools") + ": ", "bold"), str(len(found)))] if found else []
        body = Group(
            banner.gradient(banner.WYL),
            Text(f"  Workflow Your Lab | v{VERSION}\n", style="bold bright_cyan"),
            Text.assemble((t("banner.language") + ": ", "bold"), self.i18n.name),
            Text.assemble((t("banner.ai") + ": ", "bold"), self._ai_status),
            *count,
        )
        self.console.print(Panel(body, border_style="bright_cyan", padding=(1, 3), expand=False))
        self.say("banner.hint")
        self.say("banner.legal", style="dim")
        if self.config.load_error:
            self.say("config.invalid", style="yellow", error=self.config.load_error)

    def show_help(self) -> None:
        t = self.i18n.t
        available = ", ".join(self.i18n.available())
        rows = [
            ("wyl install", t("help.install")),
            ("wyl discover [...]", t("help.discover")),
            ("wyl update", t("help.update")),
            ("wyl update auto on|off", t("help.update_auto")),
            ("wyl tool", t("help.tool")),
            ("wyl language.<...>", t("help.language", available=available)),
            ("wyl ai", t("help.ai_app")),
            ("wyl ai <...>", t("help.ai")),
            (t("help.natural"), t("help.natural_desc")),
            ("wyl host <ip:port>", t("help.host")),
            ("wyl status", t("help.status")),
            ("clear", t("help.clear")),
            ("exit", t("help.exit")),
        ]
        table = Table(title=t("help.title"), border_style="cyan")
        table.add_column(t("help.command"), style="bold cyan", no_wrap=True)
        table.add_column(t("help.description"))
        for command, description in rows:
            table.add_row(Text(command), Text(description))
        self.console.print(table)

    def confirm(self, question: str, default: bool) -> bool:
        """Ask yes or no in the active language; 'y' and 'n' always work."""
        hint = self.i18n.t("confirm.default_yes" if default else "confirm.default_no")
        while True:
            try:
                answer = self.console.input(Text(f"{question} {hint} ", style="bold"))
            except (EOFError, KeyboardInterrupt):
                self.console.print()
                return False
            if not answer.strip():
                return default
            decision = self.i18n.yes_no(answer)
            if decision is not None:
                return decision

    # --- commands ---------------------------------------------------------

    def dispatch(self, command: Command) -> bool:
        """Carry out a command. Returns False if it should count as failed."""
        match command.name:
            case "help":
                self.show_help()
            case "status":
                self.check_ai()
                self.console.print(self._ai_status)
            case "clear":
                self.console.clear()
                self.show_banner()
            case "install":
                self.install()
            case "discover":
                return self.discover(command.argument)
            case "update":
                self.update(command.argument)
            case "tool":
                return self.run_tool(command.argument)
            case "language":
                self.set_language(command.argument)
            case "host":
                self.set_host(command.argument)
            case "ai":
                self.ask_ai(command.argument)
            case _:
                self.say("error.unknown_command", style="red", command=command.argument)
                return False
        return True

    def _save_config(self) -> None:
        try:
            self.config.save()
        except OSError as exc:
            self.say("config.save_failed", style="yellow", error=exc)

    def set_language(self, name: str) -> None:
        try:
            self.config.data["language"] = self.i18n.set_language(name)
        except UnknownLanguage:
            available = ", ".join(self.i18n.available())
            self.say("language.unknown", style="red", name=name or "?", available=available)
            return
        self.console.clear()
        self.show_banner()
        self.say("language.changed", style="green", name=self.i18n.name)
        self._save_config()

    def set_host(self, address: str) -> None:
        parsed = parse_address(address)
        if parsed is None:
            self.say("error.host_usage", style="red")
            return
        self.bridge.set_server(*parsed)
        self.say("host.saved", style="green", url=self.bridge.base_url)
        self._save_config()
        self.check_ai()
        self.console.print(self._ai_status)

    def install(self) -> None:
        category = self.installer.choose_category()
        if category is None:
            self.say("common.cancelled", style="dim")
            return
        tools = tools_in(category)
        self.installer.show_status(tools)
        missing = missing_from(tools)
        if not missing:
            self.say("install.nothing", style="green")
            return
        if not self.confirm(self.i18n.t("install.confirm", count=len(missing)), default=True):
            self.say("common.cancelled", style="dim")
            return
        failed = self.installer.install(missing)
        self._found = None
        installed = [tool.binary for tool in missing if tool not in failed]
        if installed:
            self.say("install.done", style="green", tools=", ".join(installed))
        if failed:
            names = ", ".join(tool.binary for tool in failed)
            self.say("install.failed", style="red", tools=names)

    def discover(self, text: str) -> bool:
        """Scan the system; show the groups, or the tools that match the text."""
        t = self.i18n.t
        tools = self.found_tools(rescan=True)
        if not tools:
            self.say("discover.nothing", style="yellow")
            return False
        table = Table(border_style="cyan")
        if text:
            tools = select(tools, text)
            if not tools:
                self.say("discover.no_match", style="yellow", text=text)
                return False
            table.add_column(t("install.tool"), style="bold cyan", overflow="fold")
            table.add_column(t("help.command"), overflow="fold")
            table.add_column(t("help.description"))
            for tool in tools:
                extra = len(tool.commands) - 4
                commands = ", ".join(tool.commands[:4]) + (f" (+{extra})" if extra > 0 else "")
                table.add_row(Text(tool.name), Text(commands), Text(tool.description))
        else:
            table.add_column(t("discover.group"), style="bold cyan")
            table.add_column(t("help.description"))
            table.add_column(t("discover.count"), justify="right")
            table.add_column(t("discover.examples"))
            for group in [*GROUPS, OTHER]:
                members = select(tools, group)
                if members:
                    examples = ", ".join(tool.name for tool in members[:4])
                    table.add_row(group, t(f"group.{group}"), str(len(members)), Text(examples))
        self.console.print(table)
        self.say("discover.total", style="green", count=len(tools))
        if not text:
            self.say("discover.hint", style="dim")
        return True

    def update(self, argument: str) -> None:
        settings = self.config.update
        if argument in ("auto on", "auto off"):
            settings["auto"] = argument == "auto on"
            self.say(
                "update.auto_on" if settings["auto"] else "update.auto_off",
                style="green",
                days=settings["interval_days"],
            )
            self._save_config()
        elif argument:
            self.say("update.usage", style="red")
        else:
            packages = [tool.package for tool in self.found_tools() if tool.package]
            done = self.updater.update(packages)
            self._found = None
            if done:
                self._remember_update()

    def _remember_update(self) -> None:
        self.config.update["last"] = datetime.date.today().isoformat()
        self._save_config()

    def auto_update(self) -> None:
        """Runs when the shell opens. A failed update is tried again next time."""
        settings = self.config.update
        if not settings["auto"] or find_program("apt-get") is None:
            return
        if not settings["last"]:
            self._remember_update()  # First start: begin counting instead of asking for root.
        elif is_due(settings, datetime.date.today()):
            self.say("update.auto_start", style="cyan", days=settings["interval_days"])
            try:
                self.update("")
            except KeyboardInterrupt:
                self.console.print()
                self.say("common.cancelled", style="dim")
                self._remember_update()

    def run_tool(self, argument: str) -> bool:
        """Run one of WYL's own tools, or list them. Returns False on failure."""
        try:
            name, *args = shlex.split(argument) or [""]
        except ValueError:
            name, args = argument, []
        if not name:
            self._list_tools()
            return True
        if name not in self.tools:
            self.say("tool.unknown", style="red", name=name, available=", ".join(self.tools))
            return False
        try:
            self.tools[name].run(Context(self.console, self.i18n), args)
        except ToolError as exc:
            self.say(exc.key, style="red", **exc.values)
            return False
        except Exception as exc:  # An add-on's bug must not end the session.
            error = f"{type(exc).__name__}: {exc}"
            self.say("tool.crashed", style="red", name=name, error=error)
            return False
        return True

    def _list_tools(self) -> None:
        t = self.i18n.t
        table = Table(title=t("tool.title"), border_style="cyan")
        table.add_column(t("help.command"), style="bold cyan")
        table.add_column(t("help.description"))
        for tool in self.tools.values():
            key = f"tool.{tool.name}.description"
            description = t(key)
            table.add_row(
                Text(f"wyl tool {tool.name} {tool.usage}".rstrip()),
                Text(tool.description if description == key else description),
            )
        self.console.print(table)
        for file, error in self.tool_errors.items():
            self.say("tool.load_failed", style="yellow", file=file, error=error)

    def ask_ai(self, request: str) -> None:
        if not request:
            from wyl_ai import ChatApp  # Only needed here; the shell starts faster without it.

            ChatApp(self.config).run()
            return
        t = self.i18n.t
        self.found_tools()  # Tells the planner what is installed.
        try:
            with self.console.status(t("ai.thinking")):
                plan = self.bridge.plan(request, self.i18n.english_name)
            if not plan.command:
                self._panel(t("ai.answer_title"), Markdown(plan.explanation))
                return
            first = plan.command
            with self.console.status(t("ai.thinking")) as status:
                plan, notes = self.checker.check(request, plan, status.update)
            self.bridge.replace_last_plan(plan)
            self._panel(t("ai.command_title"), Text(visible(plan.command), style="bold"))
            if plan.command != first:
                self.say("check.corrected", style="dim", command=visible(first))
            if plan.explanation:
                self.console.print(Text(plan.explanation))
            self._run_and_explain(request, plan.command, notes)
        except BridgeError as exc:
            self.say(exc.key, style="red", **exc.values)

    def _run_and_explain(self, request: str, command: str, notes: list[str]) -> None:
        t = self.i18n.t
        assessment = assess(command)
        for note in notes:
            self.console.print(Text("⚠ " + note, style="yellow"))
        for key, values in assessment.reasons:
            self.console.print(Text("⚠ " + t(key, **values), style="yellow"))
        if assessment.risk is Risk.BLOCKED:
            self.say("ai.blocked", style="bold red")
            return
        for program in assessment.programs:
            if program in SAFE_PROGRAMS and find_program(program) is None:
                self.say("ai.not_installed", style="yellow", program=program)
                return
        if not self.confirm(t("ai.run"), default=assessment.risk is Risk.SAFE and not notes):
            self.say("common.cancelled", style="dim")
            return

        try:
            result = run_captured(command, self.config.llm["max_output_chars"])
        except OSError as exc:
            self.console.print(Text(str(exc), style="red"))
            return
        self.console.print()
        if result.interrupted:
            self.say("ai.interrupted", style="yellow")
        if result.exit_code:
            self.say("ai.exit_code", style="yellow", code=result.exit_code)
        if not result.output.strip():
            self.say("ai.no_output", style="dim")
            return
        with self.console.status(t("ai.summarizing")):
            summary = self.bridge.summarize(
                request, command, result.exit_code, result.output, self.i18n.english_name
            )
        self._panel(t("ai.summary_title"), Markdown(summary))

    def _panel(self, title: str, body: Text | Markdown) -> None:
        self.console.print(
            Panel(body, title=Text(title), title_align="left", border_style="cyan", padding=(0, 1))
        )

    # --- main loop --------------------------------------------------------

    def run_shell(self) -> None:
        self.show_banner()
        self.auto_update()
        session: PromptSession[str] = PromptSession()
        prompt = FormattedText([("bold ansicyan", "wyl"), ("ansimagenta", " > ")])
        while True:
            try:
                command = parse(session.prompt(prompt))
            except KeyboardInterrupt:
                continue
            except EOFError:
                break
            if command is None:
                continue
            if command.name == "exit":
                break
            try:
                self.dispatch(command)
            except KeyboardInterrupt:
                self.console.print()
                self.say("common.cancelled", style="dim")
        self.say("common.bye", style="cyan")


def main() -> None:
    # A tool may print characters the terminal's encoding does not know.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    app = App()
    if len(sys.argv) == 1:
        app.run_shell()
        return
    command = parse("wyl " + " ".join(sys.argv[1:]))
    if command is not None and command.name != "exit":
        try:
            if not app.dispatch(command):
                sys.exit(1)
        except KeyboardInterrupt:
            app.say("common.cancelled", style="dim")
            sys.exit(130)


if __name__ == "__main__":
    main()
