"""Checks a suggested command against the help of the programs it uses."""

from __future__ import annotations

from collections.abc import Callable

from core.ai_bridge import AIBridge, BridgeError, Plan
from core.discovery import FoundTool
from core.executor import BASIC_PROGRAMS, Risk, assess, find_program
from core.helptext import describe_options, read_help, shorten, undocumented
from core.i18n import I18n
from core.scope import adds_risk

MAX_HELP_CHARS = 7000  # About 2000 tokens


def args_of(program: str, command: str) -> list[str]:
    """All arguments a command line gives to one program."""
    return [arg for seg in assess(command).segments if seg[0] == program for arg in seg[1:]]


class CommandChecker:
    def __init__(self, bridge: AIBridge, i18n: I18n, found: Callable[[], list[FoundTool]]) -> None:
        self.bridge = bridge
        self.i18n = i18n
        self._found = found
        self._help: dict[tuple[str, ...], str] = {}

    def check(
        self, request: str, plan: Plan, progress: Callable[[str], None] = lambda text: None
    ) -> tuple[Plan, list[str]]:
        """Return the corrected plan and warnings about whatever stayed unchecked."""
        t = self.i18n.t
        assessment = assess(plan.command)
        if assessment.risk is Risk.BLOCKED:
            return plan, []
        # Basic commands are well known to the model, and our own tools are in its prompt.
        skipped = BASIC_PROGRAMS | {"wyl"}
        notes: list[str] = []
        for program in dict.fromkeys(p for p in assessment.programs if p not in skipped):
            if find_program(program) is None:
                continue
            args = args_of(program, plan.command)
            progress(t("check.reading", program=program))
            text = self.help_for(program, args)
            if not text:
                notes.append(t("check.no_help", program=program))
                continue
            progress(t("check.checking", program=program))
            try:
                checked = self.bridge.check(
                    request,
                    plan.command,
                    shorten(text, args, MAX_HELP_CHARS),
                    describe_options(args, text),
                    self.i18n.english_name,
                )
            except BridgeError:
                notes.append(t("check.failed", program=program))
                continue
            # A correction may fix options, not swap in other programs or more intrusive options.
            if (
                checked.command
                and assess(checked.command).programs == assessment.programs
                and not adds_risk(plan.command, checked.command)
            ):
                plan = Plan(checked.command, checked.explanation or plan.explanation)
            args = args_of(program, plan.command)
            unknown = undocumented(args, self.help_for(program, args))
            if unknown:
                options = ", ".join(unknown)
                notes.append(t("check.unknown", program=program, options=options))
        return plan, notes

    def help_for(self, program: str, args: list[str]) -> str:
        key = (program, *(arg for arg in args if not arg.startswith("-")))
        if key not in self._help:
            known = {
                command: tool.help_options.get(command)
                for tool in self._found()
                for command in tool.commands
            }
            self._help[key] = read_help(program, args, known)
        return self._help[key]
