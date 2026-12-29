"""Risk assessment and execution of shell commands.

assess() is a guard rail, not a sandbox: it decides how loudly to warn before
the user approves a command. Approval itself is handled by the caller.
"""

from __future__ import annotations

import codecs
import enum
import os
import re
import shlex
import shutil
import subprocess
import sys
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

# Directories that hold installed tools but may be missing from a user's PATH.
EXTRA_PATHS = [
    str(Path.home() / ".local" / "bin"),
    str(Path.home() / "go" / "bin"),
    "/usr/local/sbin",
    "/usr/sbin",
    "/sbin",
]

# Local inspection and text filters
BASIC_PROGRAMS = frozenset(
    "cat cut date df dig du echo file free grep head host id ip last ls lsblk lscpu "
    "lsusb lspci nslookup ping ps pwd sort ss stat tail traceroute tr uname uniq "
    "uptime wc which who whoami whois".split()
)
# Programs that only look at things. Everything else needs an explicit "yes".
SAFE_PROGRAMS = BASIC_PROGRAMS | frozenset(
    "amass arp-scan dnsenum dnsrecon ffuf gobuster masscan nikto nmap "
    "sherlock subfinder theHarvester wafw00f whatweb".split()
)

# WYL's own tools that only look; add-ons by the user are not trusted automatically.
SAFE_OWN_TOOLS = frozenset({"audit", "headers", "ports", "tls"})

_DISK = r"/dev/(?:sd|hd|vd|xvd|nvme|mmcblk)"
_DESTRUCTIVE = [
    re.compile(r"\b(?:mkfs(?:\.\w+)?|wipefs)\b"),
    re.compile(r"\bof=['\"]?" + _DISK),
    re.compile(r">\s*['\"]?" + _DISK),
    re.compile(r"--no-preserve-root"),
    re.compile(r":\s*\(\s*\)\s*\{.*:\s*\|\s*:"),  # fork bomb
]
_RM = re.compile(r"\brm\b([^;|&\n]*)")
_PROTECTED = re.compile(
    r"(?:/|~|\$\{?HOME\}?|/(?:bin|boot|dev|etc|home|lib\w*|opt|proc|root|sbin|srv|sys|usr|var))"
    r"(?:/*\*?)"
)
# Redirections that neither read nor create a file.
_HARMLESS_REDIRECT = re.compile(r"(?<=\s)(?:\d?>&\d|(?:\d|&)?>\s*/dev/null)(?=[\s;|&)]|$)")
_SHELL_CHARS = frozenset("|&;<>()$`*?[]{}~#\n")


class Risk(enum.Enum):
    SAFE = "safe"
    CAUTION = "caution"
    BLOCKED = "blocked"


@dataclass
class Assessment:
    risk: Risk
    # (translation key, values) pairs explaining the rating.
    reasons: list[tuple[str, dict[str, str]]] = field(default_factory=list)
    # The simple commands in it, each as program and arguments, without sudo.
    segments: list[list[str]] = field(default_factory=list)

    @property
    def programs(self) -> list[str]:
        return [segment[0] for segment in self.segments]


@dataclass
class Result:
    exit_code: int | None
    output: str
    interrupted: bool = False


def assess(command: str) -> Assessment:
    if any(unicodedata.category(ch) in ("Cc", "Cf") and ch not in "\n\t" for ch in command):
        return Assessment(Risk.BLOCKED, [("risk.hidden", {})])
    if _is_destructive(command):
        return Assessment(Risk.BLOCKED, [("risk.destructive", {})])

    text = _HARMLESS_REDIRECT.sub(" ", command).replace("\n", " ; ")
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        return Assessment(Risk.BLOCKED, [("risk.unparseable", {})])

    segments, redirected = _split(tokens)
    result = Assessment(Risk.SAFE)

    def flag(key: str, **values: str) -> None:
        result.risk = Risk.CAUTION
        if (key, values) not in result.reasons:
            result.reasons.append((key, values))

    if "$" in command or "`" in command:
        flag("risk.substitution")
    if redirected:
        flag("risk.redirect")
    for segment in segments:
        if segment[0] == "sudo":
            flag("risk.root")
            segment = segment[1:]
            while segment and segment[0].startswith("-"):
                segment = segment[1:]
            if not segment:
                continue
        program = segment[0]
        result.segments.append(segment)
        if not _reads_only(program, segment):
            flag("risk.program", program=program)
    return result


def _is_destructive(command: str) -> bool:
    if any(pattern.search(command) for pattern in _DESTRUCTIVE):
        return True
    for match in _RM.finditer(command):
        args = [arg.strip("'\"") for arg in match.group(1).split()]
        recursive = any(
            arg == "--recursive" or (re.match(r"-[^-]", arg) and "r" in arg.lower()) for arg in args
        )
        if recursive and any(_PROTECTED.fullmatch(arg) for arg in args):
            return True
    return False


def _split(tokens: list[str]) -> tuple[list[list[str]], bool]:
    """Split tokens into simple commands; also report file redirections."""
    segments: list[list[str]] = [[]]
    redirected = False
    skip_target = False
    for token in tokens:
        if token and set(token) <= set("();<>|&"):
            is_redirect = "<" in token or ">" in token
            redirected = redirected or is_redirect
            if is_redirect and not set(token) & set("();|"):
                skip_target = True
            else:
                segments.append([])
                skip_target = False
        elif skip_target:
            skip_target = False
        else:
            segments[-1].append(token)
    return [segment for segment in segments if segment], redirected


def _reads_only(program: str, segment: list[str]) -> bool:
    if program == "wyl":
        return segment[1:2] == ["tool"] and segment[2:3] != [] and segment[2] in SAFE_OWN_TOOLS
    if program == "ip":
        return _ip_reads_only(segment)
    return program in SAFE_PROGRAMS


def _ip_reads_only(segment: list[str]) -> bool:
    args = [arg for arg in segment[1:] if not arg.startswith("-")]
    return len(args) <= 1 or args[1] in ("show", "list", "ls")


def search_path() -> str:
    """PATH including the usual tool directories."""
    current = os.environ.get("PATH", "").split(os.pathsep)
    return os.pathsep.join(current + [p for p in EXTRA_PATHS if p not in current])


def find_program(name: str) -> str | None:
    return shutil.which(name, path=search_path())


def run_attached(argv: list[str]) -> int:
    """Run a command directly on the terminal without capturing its output."""
    try:
        return subprocess.call(argv, env={**os.environ, "PATH": search_path()})
    except OSError as exc:
        print(exc, file=sys.stderr)
        return 127


class Capture:
    """Keeps the start and end of an output of any length."""

    def __init__(self, limit: int) -> None:
        self._half = max(limit // 2, 1)
        self._head = ""
        self._tail = ""
        self._dropped = 0

    def add(self, text: str) -> None:
        room = self._half - len(self._head)
        self._head += text[:room]
        self._tail += text[room:]
        excess = len(self._tail) - self._half
        if excess > 0:
            self._tail = self._tail[excess:]
            self._dropped += excess

    def text(self) -> str:
        gap = f"\n[... {self._dropped} characters omitted ...]\n" if self._dropped else ""
        return self._head + gap + self._tail


def command_argv(command: str) -> list[str]:
    """How to start a command; a shell is used only if the command needs one."""
    if _SHELL_CHARS & set(command) or "=" in command.split(maxsplit=1)[0]:
        return [shutil.which("bash") or "/bin/sh", "-c", command]
    return shlex.split(command)


def visible(command: str) -> str:
    """Show hidden characters as escapes so that nothing can disguise a command."""
    return "".join(ch if ch.isprintable() or ch in "\n\t" else ascii(ch)[1:-1] for ch in command)


def _echo(text: str) -> None:
    sys.stdout.write(text)
    sys.stdout.flush()


def run_captured(command: str, limit: int, echo: Callable[[str], None] = _echo) -> Result:
    """Run an approved command, showing its output live and keeping up to `limit` characters.

    The child shares our terminal and process group on purpose: sudo can then
    ask for a password, and Ctrl+C reaches the child directly. The first Ctrl+C
    lets the child finish its output, a second one kills it.

    Raises OSError if the program cannot be started.
    """
    process = subprocess.Popen(
        command_argv(command),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=0,
        env={**os.environ, "PATH": search_path()},
    )
    assert process.stdout is not None
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    capture = Capture(limit)
    interrupted = False
    while True:
        try:
            chunk = process.stdout.read(4096)
            text = decoder.decode(chunk, final=not chunk)
            if text:
                capture.add(text)
                echo(text)
            if not chunk:
                break
        except KeyboardInterrupt:
            if interrupted:
                _kill(process)
                break
            interrupted = True
    process.stdout.close()
    try:
        exit_code = process.wait(timeout=5 if interrupted else None)
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        _kill(process)
        exit_code = process.poll()
        interrupted = True
    return Result(exit_code, strip_control(capture.text()), interrupted)


def _kill(process: subprocess.Popen) -> None:
    try:
        process.kill()
    except PermissionError:
        pass  # Started through sudo; only root may signal it.


_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")


def strip_control(text: str) -> str:
    """Remove terminal escape sequences and other control characters."""
    text = _ANSI.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
    return "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch) != "Cc")
