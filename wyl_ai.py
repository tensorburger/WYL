"""WYL AI: a chat in which the assistant does the work and the keyboard stays free.

The input line runs in the main thread. A worker thread runs the agent, and each
question asked meanwhile gets a short-lived thread of its own.
"""

from __future__ import annotations

import asyncio
import datetime
import os
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

from prompt_toolkit import PromptSession
from prompt_toolkit.application import run_in_terminal
from prompt_toolkit.application.current import set_app
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.patch_stdout import patch_stdout
from rich.console import Console, Group
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from core import banner
from core.agent import Agent, Stopped, Suggestion
from core.ai_bridge import AIBridge, BridgeError, parse_address
from core.checker import CommandChecker
from core.config import Config
from core.discovery import FoundTool, discover
from core.executor import visible
from core.i18n import I18n, UnknownLanguage
from core.job import Job
from core.toolkit import describe_tools, load_tools

REPORT_DIR = Path.home() / "wyl-reports"
SHOWN_LINES = 8
COMMANDS = ("skip", "stop", "status", "output", "auto", "save", "host", "language", "help", "exit")


@dataclass
class Pending:
    """Something the agent waits for."""

    kind: str  # "question" or "approval"
    default: bool = False
    answer: str = ""
    approved: bool = False
    done: threading.Event = field(default_factory=threading.Event)


class ChatApp:
    """Implements core.agent.UI on a terminal."""

    def __init__(self, config: Config | None = None, console: Console | None = None) -> None:
        self.config = config or Config()
        # Colours survive patch_stdout() only if rich does not try to detect the terminal.
        self.console = console or Console(force_terminal=True)
        self.i18n = I18n(self.config.language)
        self.bridge = AIBridge(self.config.llm)
        self.bridge.own_tools = describe_tools(load_tools()[0])
        self._found: list[FoundTool] = []
        checker = CommandChecker(self.bridge, self.i18n, lambda: self._found)
        self.agent = Agent(self.bridge, checker, self.i18n, self, self.config.agent)
        self.pending: Pending | None = None
        self.worker: threading.Thread | None = None
        self.stop = threading.Event()
        self.next_task = ""
        self._status = ""
        self._last_output = ""
        self._consent_asked = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._session: PromptSession[str] | None = None

    # --- output -----------------------------------------------------------

    def say(self, key: str, style: str = "", **values: object) -> None:
        self.console.print(Text(self.i18n.t(key, **values), style=style))

    def _panel(self, key: str, body: object, style: str = "cyan") -> None:
        title = Text(self.i18n.t(key))
        self.console.print(
            Panel(body, title=title, title_align="left", border_style=style, padding=(0, 1))
        )

    def show_banner(self) -> None:
        t = self.i18n.t
        with self.console.status(t("discover.scanning")):
            self._found = discover()
            self.bridge.installed = [tool.commands[0] for tool in self._found if tool.commands]
            try:
                state = Text("● " + t("ai.online", model=self.bridge.find_model()), style="green")
            except BridgeError as exc:
                key = "ai.no_model" if exc.key == "ai.no_model" else "ai.offline"
                state = Text("● " + t(key, url=self.bridge.base_url), style="red")
        body = Group(
            banner.gradient(banner.WYL_AI),
            Text.assemble((t("banner.language") + ": ", "bold"), self.i18n.name),
            Text.assemble((t("banner.ai") + ": ", "bold"), state),
            Text.assemble((t("banner.tools") + ": ", "bold"), str(len(self._found))),
        )
        self.console.print(Panel(body, border_style="bright_magenta", padding=(1, 3), expand=False))
        self.say("agent.hint")
        self.say("banner.legal", style="dim")
        if self.config.load_error:
            self.say("config.invalid", style="yellow", error=self.config.load_error)

    # --- core.agent.UI, called from the worker thread ---------------------

    def progress(self, text: str) -> None:
        self._status = text

    def learned(self, text: str) -> None:
        self.console.print(Text("→ " + text, style="green"))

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
        self.say("agent.approve")
        return self._wait(Pending("approval", default=default)).approved

    def ask(self, question: str) -> str:
        self._panel("agent.question", Markdown(question), style="magenta")
        self.say("agent.question_hint", style="dim")
        return self._wait(Pending("question")).answer

    def _wait(self, pending: Pending) -> Pending:
        self.pending = pending
        self._status = ""
        try:
            while not pending.done.wait(0.1):
                if self.stop.is_set():
                    raise Stopped
        finally:
            self.pending = None
        return pending

    def finished_command(self, job: Job, exit_code: int | None) -> None:
        self._last_output = job.output().strip()
        lines = self._last_output.splitlines()
        if len(lines) > SHOWN_LINES:
            self.say("agent.more_output", style="dim", count=len(lines) - SHOWN_LINES)
        for line in lines[-SHOWN_LINES:]:
            self.console.print(Text("  " + line, style="dim"))
        if job.timed_out:
            self.say("agent.timed_out", style="yellow", minutes=self.config.agent["command_minutes"])
        elif exit_code:
            self.say("ai.exit_code", style="yellow", code=exit_code)

    def report(self, text: str) -> None:
        self._panel("agent.report", Markdown(text), style="green")
        self.say("agent.report_hint", style="dim")

    def get_root(self) -> bool:
        """Let sudo ask for the password on the real terminal, then hand it back to the chat."""
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            return True
        self.say("agent.root", style="yellow")

        def authenticate() -> bool:
            try:
                return subprocess.call(["sudo", "-v"]) == 0
            except (OSError, KeyboardInterrupt):
                return False

        async def on_terminal() -> bool:
            assert self._session is not None
            with set_app(self._session.app):  # This task did not start inside the prompt.
                return await run_in_terminal(authenticate, in_executor=True)

        if self._loop is None:
            return authenticate()
        return asyncio.run_coroutine_threadsafe(on_terminal(), self._loop).result()

    # --- worker -----------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self.worker is not None and self.worker.is_alive()

    def start(self, task: str) -> None:
        self.stop = threading.Event()
        self.worker = threading.Thread(target=self._work, args=(task,), daemon=True)
        self.worker.start()

    def _work(self, task: str) -> None:
        while task:
            try:
                if not self._consent_asked:
                    self.say("agent.consent", style="bold")
                    self.agent.unasked = self._wait(Pending("approval", default=True)).approved
                    self._consent_asked = True
                self.agent.run(task, self.stop)
            except Stopped:
                self.say("agent.stopped", style="yellow")
            except BridgeError as exc:
                self.say(exc.key, style="red", **exc.values)
            except Exception as exc:  # Show the bug instead of a chat that silently stands still.
                self.say("agent.crashed", style="red", error=f"{type(exc).__name__}: {exc}")
            self._status = ""
            # Typed while the previous task was still coming to its end.
            task, self.next_task = self.next_task, ""
            self.stop = threading.Event()

    def chat(self, question: str) -> threading.Thread:
        def answer() -> None:
            try:
                text = self.agent.chat(question)
            except BridgeError as exc:
                self.say(exc.key, style="red", **exc.values)
            else:
                self._panel("ai.answer_title", Markdown(text), style="blue")

        self.say("agent.answering", style="dim")
        thread = threading.Thread(target=answer, daemon=True)
        thread.start()
        return thread

    # --- input, called from the main thread -------------------------------

    def handle(self, line: str) -> bool:
        """React to one line of input. Returns False to leave the program."""
        line = line.strip()
        if line.startswith("/"):
            name, _, argument = line[1:].partition(" ")
            if name.lower() in COMMANDS:
                return self._command(name.lower(), argument.strip())
            if self.pending is None or self.pending.kind != "question":  # Else it may be a path.
                self.say("agent.unknown_command", style="red", command="/" + name)
                return True

        pending = self.pending
        if pending is not None and pending.kind == "approval":
            approved = pending.default if not line else self.i18n.yes_no(line)
            if approved is None:
                self.chat(line.lstrip("? "))
                self.say("agent.still_waiting", style="dim")
            else:
                pending.approved = approved
                pending.done.set()
        elif pending is not None:
            if line.startswith("?") or line.endswith("?"):
                self.chat(line.lstrip("? "))
                self.say("agent.still_waiting", style="dim")
            else:
                pending.answer = line
                pending.done.set()
        elif not line.strip("? "):
            pass
        elif line.startswith("?"):
            self.chat(line.lstrip("? "))
        elif self.busy and self.stop.is_set():
            self.next_task = line
            self.say("agent.queued", style="dim")
        elif self.busy:
            self.chat(line)
        else:
            self.start(line)
        return True

    def _command(self, name: str, argument: str) -> bool:
        match name:
            case "exit":
                return False
            case "help":
                self._show_help()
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
                self.console.print(Text(text or self.i18n.t("ai.no_output")))
            case "auto":
                self._set_auto(argument)
            case "save":
                self._save()
            case "host":
                self._set_host(argument)
            case "language":
                self._set_language(argument)
        return True

    def _show_help(self) -> None:
        t = self.i18n.t
        table = Table(border_style="cyan", show_header=False)
        table.add_column(style="bold cyan", no_wrap=True)
        table.add_column()
        rows = [("/skip", "skip"), ("/stop", "stop"), ("/status", "status"), ("/output", "output")]
        rows += [("/auto on|off", "auto"), ("/save", "save"), ("/host <ip:port>", "host")]
        rows += [("/language <...>", "language"), ("/exit", "exit")]
        table.add_row("? ...", t("agent.help_question"))
        for usage, key in rows:
            table.add_row(usage, t(f"agent.help_{key}"))
        self.console.print(table)

    def _show_status(self) -> None:
        if not self.agent.task:
            self.say("agent.no_task", style="dim")
            return
        self.console.print(Text(self.agent.task, style="bold"))
        for step in self.agent.steps:
            if step.command:
                self.console.print(Text("• " + visible(step.title)))
        if job := self.agent.job:
            self.say("agent.runs_for", style="cyan", command=visible(job.command), seconds=job.seconds())

    def _set_auto(self, argument: str) -> None:
        if argument in ("on", "off"):
            self.agent.unasked = argument == "on"
            self._consent_asked = True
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

    def _set_language(self, name: str) -> None:
        try:
            self.config.data["language"] = self.i18n.set_language(name)
        except UnknownLanguage:
            available = ", ".join(self.i18n.available())
            self.say("language.unknown", style="red", name=name or "?", available=available)
            return
        self.say("language.changed", style="green", name=self.i18n.name)
        self._save_config()

    def interrupt(self) -> None:
        """Ctrl+C ends the smallest thing that is going on."""
        if self.agent.job is not None:
            self._command("skip", "")
        elif self.pending is not None and self.pending.kind == "approval":
            self.pending.done.set()  # approved stays False
        else:
            self.say("agent.interrupt_hint", style="dim")

    def stop_work(self) -> None:
        self.stop.set()
        if self.agent.job is not None:
            self.agent.job.stop()

    # --- main loop --------------------------------------------------------

    def _prompt(self) -> FormattedText:
        pending = self.pending
        if pending is not None and pending.kind == "approval":
            label = self.i18n.t("confirm.default_yes" if pending.default else "confirm.default_no")
        elif pending is not None:
            label = self.i18n.t("agent.prompt_answer")
        elif self.busy:
            label = self.i18n.t("agent.prompt_busy")
        else:
            label = "wyl-ai"
        return FormattedText([("bold ansimagenta", label), ("ansicyan", " > ")])

    def _toolbar(self) -> FormattedText:
        if job := self.agent.job:
            lines = job.output().strip().splitlines()
            text = f"● {job.command} · {job.seconds()} s"
            text += f" · {lines[-1]}" if lines else ""
        elif self.pending is not None:
            text = self.i18n.t("agent.waiting")
        else:
            text = f"● {self._status}" if self._status else self.i18n.t("agent.idle")
        width = max(self.console.width - 2, 10)
        return FormattedText([("", " " + visible(text).replace("\n", " ")[:width])])

    async def _run(self, task: str) -> None:
        self._loop = asyncio.get_running_loop()
        self._session = PromptSession()
        if task:
            self.start(task)
        with patch_stdout(raw=True):
            while True:
                try:
                    line = await self._session.prompt_async(
                        self._prompt, bottom_toolbar=self._toolbar, refresh_interval=0.5
                    )
                except KeyboardInterrupt:
                    self.interrupt()
                    continue
                except EOFError:
                    break
                if not self.handle(line):
                    break

    def run(self, task: str = "") -> None:
        self.show_banner()
        try:
            asyncio.run(self._run(task))
        finally:
            self.stop_work()
            if self.worker is not None:
                self.worker.join(timeout=7)  # Long enough for a command to be killed.
        self.say("common.bye", style="cyan")


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    ChatApp().run(" ".join(sys.argv[1:]).strip())


if __name__ == "__main__":
    main()
