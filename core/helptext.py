"""Reads a tool's own help, so that a suggested command can be checked against it.

This happens before the user approves anything, so it is deliberately limited:
only tools found on the system are started, only with a help option, without
root, terminal, display or input, in an empty directory, and for a few seconds.
For any other program only its manual page is read, which does not start it.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import tempfile
import threading
from collections.abc import Iterable

from core.executor import find_program, search_path, strip_control

TIMEOUT = 10.0
MAX_BYTES = 200_000
HELP_OPTIONS = ("-h", "--help", "-help", "--Help", "-H", "-hh", "help", "--usage")


def read_help(program: str, args: list[str], known: dict[str, str | None]) -> str:
    """Return the help of a program, or '' if there is none.

    `known` maps the tools that may be started to the help option Kali's menu
    uses for them (None if the menu does not tell).
    """
    if program not in known:
        return _manual(program)
    option = known[program]
    text = _usable(_capture([program, option])) if option else ""
    text = text or _manual(program) or _usable(_capture([program, "--help"]))

    # Tools such as gobuster document their options per subcommand.
    sub = next((arg for arg in args if not arg.startswith("-")), "")
    if re.fullmatch(r"[a-z][a-z0-9_-]*", sub) and re.search(
        rf"^\s+{re.escape(sub)}(?:[\s,:]|$)", text, re.MULTILINE
    ):
        text += "\n\n" + _usable(_capture([program, sub, "--help"]))
    return text


def _manual(program: str) -> str:
    # "--" keeps a program name from being read as an option of man.
    return _usable(_capture(["man", "--", program]))


def _usable(text: str) -> str:
    """The text if it describes options; error messages do not."""
    return text.strip() if len(re.findall(r"(?:^|[\s,\[])--?\w", text)) >= 3 else ""


def _capture(argv: list[str]) -> str:
    if find_program(argv[0]) is None:
        return ""
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in ("DISPLAY", "WAYLAND_DISPLAY")  # No windows.
    }
    environment.update(
        PATH=search_path(), LC_ALL="C.UTF-8", TERM="dumb", COLUMNS="120", PAGER="cat", MANPAGER="cat"
    )
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        try:
            process = subprocess.Popen(
                [find_program(argv[0]) or argv[0], *argv[1:]],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                cwd=directory,
                env=environment,
                start_new_session=True,  # No terminal, so nothing can ask for a password.
            )
        except OSError:
            return ""
        timer = threading.Timer(TIMEOUT, _kill, [process])
        timer.start()
        try:
            assert process.stdout is not None
            data = process.stdout.read(MAX_BYTES)
        finally:
            timer.cancel()
            _kill(process)
            process.stdout.close()
            process.wait()
    text = re.sub(".\b", "", data.decode("utf-8", "replace"))  # Bold text in manual pages
    return strip_control(text).translate(str.maketrans("‐‑−", "---"))


def _kill(process: subprocess.Popen) -> None:
    """End the program and whatever it started."""
    try:
        if hasattr(os, "killpg"):
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except OSError:
        pass  # Already gone.


def options_of(args: Iterable[str]) -> list[str]:
    """The options among the arguments, without their '=value'."""
    options = []
    for arg in args:
        if arg == "--":
            break
        if re.match(r"--?[A-Za-z?]", arg):
            options.append(arg.split("=")[0])
    return options


def undocumented(args: Iterable[str], text: str) -> list[str]:
    """Options that the help does not mention. Tolerant: '-p80' and '-sCV' are fine."""
    return [option for option in options_of(args) if not _documented(option, text)]


def _documented(option: str, text: str) -> bool:
    name = re.escape(option.lstrip("-"))
    # Go programs document "-url" and accept "--url" as well.
    if re.search(rf"(?<![\w-])--?(?:\[no-?\])?{name}(?![\w-])", text):
        return True
    if option.startswith("--no-") and f"--[no-]{option[5:]}" in text:
        return True
    if option.startswith("--"):
        return False
    single_letter = re.search(rf"(?<![\w-]){re.escape(option[:2])}(?!\w)", text)
    return bool(single_letter) or (len(option) > 3 and option[:3] in text)


def describe_options(args: Iterable[str], text: str) -> str:
    """For each option in use, the line that defines it: what a check has to compare."""
    lines = text.splitlines()
    described = []
    for option in dict.fromkeys(options_of(args)):
        found = [number for number, line in enumerate(lines) if _documented(option, line)]
        # A line that starts with an option defines it; others only mention it.
        defining = [number for number in found if lines[number].lstrip().startswith("-")]
        if not found:
            described.append(f"{option} : NOT IN THE HELP, must not be used")
            continue
        number = (defining or found)[0]
        definition = lines[number].strip()
        if len(definition) < 40 and number + 1 < len(lines):
            definition += "  " + lines[number + 1].strip()  # The description often follows.
        described.append(f"{option} : {definition[:200]}")
    return "\n".join(described)


def shorten(text: str, args: Iterable[str], limit: int) -> str:
    """Cut a long help, keeping its start and the lines about the options in use."""
    if len(text) <= limit:
        return text
    head_size = limit * 3 // 4
    head, rest = text[:head_size], text[head_size:].splitlines()
    used = options_of(args)
    kept: list[str] = []
    for number, line in enumerate(rest):
        if any(_documented(option, line) for option in used):
            kept += rest[number : number + 2]
    return head + "\n[...]\n" + "\n".join(kept)[: limit - head_size]
