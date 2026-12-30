"""Finds every security tool on the system, without a list of our own.

Three sources, all local and read-only:
1. Kali's menu entries, which name the package, the command and a description.
2. The dependencies of the kali-tools-* metapackages, for tools without a menu entry.
3. Programs the user installed outside apt (go, pipx, /usr/local/bin).
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from core.executor import find_program
from core.helptext import HELP_OPTIONS

MENU_DIR = Path("/usr/share/kali-menu/applications")
DPKG_INFO = Path("/var/lib/dpkg/info")
BIN_DIRS = ("/usr/bin/", "/usr/sbin/", "/bin/", "/sbin/", "/usr/games/")

# Our groups, and the names Kali uses for them in its menu ("kali-<name>")
# and in its metapackages ("kali-tools-<name>").
GROUPS: dict[str, str] = {
    "info": "information-gathering reconnaissance host-information identity-information "
    "network-information network-information-dns discovery account-discovery "
    "network-service-discovery network-share-discovery process-discovery "
    "remote-system-discovery system-network-configuration-discovery snmp smtp",
    "vuln": "vulnerability vulnerability-scanning cisco-tools fuzzing ssl-tls "
    "network-security-appliances",
    "web": "web web-scanning web-vulnerability-scanning",
    "passwords": "passwords brute-force credential-access hash-identification "
    "os-credential-dumping pass-the-hash password-cracking password-profiling-wordlists "
    "voip-credential-access wifi-credential-access unsecured-credentials kerberoasting gpu",
    "wireless": "wireless 802-11 wifi wifi-credential-access bluetooth nfc rfid "
    "radio-frequency sdr",
    "exploit": "exploitation initial-access execution impact resource-development "
    "social-engineering windows-resources",
    "post": "post-exploitation persistence privilege-escalation defense-evasion "
    "lateral-movement collection command-and-control application-layer-protocol "
    "non-application-layer-protocol protocol-tunneling exfiltration active-directory keylogger",
    "sniffing": "sniffing-spoofing network-sniffing",
    "forensics": "forensics digital-forensics forensic-carving-tools forensic-imaging-tools "
    "pdf-forensics-tools sleuth-kit-suite crypto-stego recover respond",
    "reverse": "reverse-engineering hardware",
    "database": "database databases",
    "voip": "voip voip-credential-access",
    "defense": "identify protect detect",
    "reporting": "reporting reporting-tools",
}
OTHER = "other"
_GROUPS_OF: dict[str, list[str]] = {}
for _group, _names in GROUPS.items():
    for _name in _names.split():
        _GROUPS_OF.setdefault(_name, []).append(_group)


@dataclass
class FoundTool:
    name: str
    description: str = ""
    commands: list[str] = field(default_factory=list)
    groups: set[str] = field(default_factory=set)
    package: str | None = None  # None: not managed by apt
    help_options: dict[str, str] = field(default_factory=dict)  # command -> "-h"


@dataclass(frozen=True)
class Package:
    version: str
    summary: str


def _output(argv: list[str]) -> str:
    try:
        result = subprocess.run(
            argv,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, "LC_ALL": "C.UTF-8"},  # The output is parsed; no translations.
        )
    except OSError:
        return ""
    return result.stdout


def installed_packages() -> dict[str, Package]:
    """Every installed Debian package; empty on other systems."""
    fields = "${db:Status-Abbrev}\t${Package}\t${Version}\t${binary:Summary}\n"
    packages: dict[str, Package] = {}
    for line in _output(["dpkg-query", "-W", f"-f={fields}"]).splitlines():
        status, _, rest = line.partition("\t")
        if status.strip() == "ii" and rest.count("\t") >= 2:
            name, version, summary = rest.split("\t", 2)
            packages[name] = Package(version, summary)
    return packages


def discover(
    menu_dir: Path = MENU_DIR,
    dpkg_info: Path = DPKG_INFO,
    user_dirs: Iterable[Path] | None = None,
    output: Callable[[list[str]], str] = _output,
) -> list[FoundTool]:
    installed = installed_packages()
    tools: dict[str, FoundTool] = {}
    _add_menu_entries(tools, installed, menu_dir)
    _add_metapackage_members(tools, installed, output)

    for tool in tools.values():
        assert tool.package is not None
        summary = installed[tool.package].summary
        # A menu comment describes one command; for a suite the package text fits better.
        if len(tool.commands) != 1 or not tool.description:
            tool.description = summary or tool.description
        tool.commands = [name for name in tool.commands if find_program(name)]
        if not tool.commands:
            tool.commands = _package_commands(tool.package, dpkg_info)
        tool.commands.sort(key=lambda name: (name != tool.name, name))
        if not tool.groups:
            tool.groups.add(OTHER)

    known = {command for tool in tools.values() for command in tool.commands}
    if user_dirs is None:
        home = Path.home()
        user_dirs = [home / "go" / "bin", home / ".local" / "bin", Path("/usr/local/bin")]
    for name in _user_programs(user_dirs):
        if name not in known and name not in tools and name.lower() not in ("wyl", "wyl-ai"):
            tools[name] = FoundTool(name, commands=[name], groups={OTHER})
    return sorted(tools.values(), key=lambda tool: tool.name.lower())


def _add_menu_entries(
    tools: dict[str, FoundTool], installed: dict[str, Package], menu_dir: Path
) -> None:
    for path in sorted(menu_dir.glob("*.desktop")):
        if path.name.endswith("-installer.desktop"):
            continue  # Offers to install a missing package.
        try:
            entry = _desktop_entry(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        words = _menu_words(entry.get("Exec", ""))
        command = words[0] if words else None
        for package in re.split(r"[\s,]+", entry.get("X-Kali-Package", "")):
            if package not in installed or package == "kali-menu":  # kali-menu: web links
                continue
            tool = tools.setdefault(package, FoundTool(package, package=package))
            tool.description = tool.description or entry.get("Comment", "")
            if command and command not in tool.commands:
                tool.commands.append(command)
            if command and len(words) == 2 and words[1] in HELP_OPTIONS:
                tool.help_options[command] = words[1]
            for category in entry.get("Categories", "").split(";"):
                tool.groups.update(_GROUPS_OF.get(category.removeprefix("kali-"), []))


def _desktop_entry(text: str) -> dict[str, str]:
    pairs = (line.split("=", 1) for line in text.splitlines() if "=" in line and line[0] != "#")
    entry: dict[str, str] = {}
    for key, value in pairs:
        entry.setdefault(key.strip(), value.strip())
    return entry


def _menu_words(exec_line: str) -> list[str]:
    """'/usr/share/kali-menu/exec-in-shell "sudo mdk3 --help"' -> ['mdk3', '--help']"""
    try:
        words = shlex.split(exec_line)
        if words and words[0].endswith("/exec-in-shell"):
            words = shlex.split(" ".join(words[1:]))
    except ValueError:
        return []
    while words and words[0] in ("sudo", "pkexec"):
        words = words[1:]
    if not words or "/" in words[0] or words[0] in ("x-www-browser", "x-terminal-emulator"):
        return []  # Links and helper scripts are not tools.
    return words


def _add_metapackage_members(
    tools: dict[str, FoundTool], installed: dict[str, Package], output: Callable[[list[str]], str]
) -> None:
    metapackages = output(["apt-cache", "pkgnames", "kali-tools-"]).split()
    if not metapackages:
        return
    current = ""
    for line in output(["apt-cache", "depends", *sorted(metapackages)]).splitlines():
        if line and not line[0].isspace() and line[0] != "|":
            current = line.strip()
            continue
        match = re.match(r"[\s|]*(?:Depends|Recommends): <?([a-z0-9][a-z0-9+.-]+)", line)
        if not match or match[1] not in installed or match[1].startswith("kali-"):
            continue
        package = match[1]
        tool = tools.setdefault(package, FoundTool(package, package=package))
        tool.groups.update(_GROUPS_OF.get(current.removeprefix("kali-tools-"), []))


def _package_commands(package: str, dpkg_info: Path) -> list[str]:
    """Programs a package put in a bin directory, from dpkg's file lists."""
    for path in [dpkg_info / f"{package}.list", *sorted(dpkg_info.glob(f"{package}:*.list"))]:
        try:
            files = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        return sorted(
            {name.rsplit("/", 1)[1] for name in files if name.rsplit("/", 1)[0] + "/" in BIN_DIRS}
        )
    return []


def _user_programs(directories: Iterable[Path]) -> list[str]:
    names = set()
    for directory in directories:
        try:
            entries = list(directory.iterdir())
        except OSError:
            continue
        names.update(e.name for e in entries if e.is_file() and os.access(e, os.X_OK))
    return sorted(names)


def select(tools: list[FoundTool], text: str) -> list[FoundTool]:
    """Tools of a group, or tools whose name, command or description contains the text."""
    wanted = text.strip().lower()
    if wanted in GROUPS or wanted == OTHER:
        return [tool for tool in tools if wanted in tool.groups]
    return [
        tool
        for tool in tools
        if any(wanted in part.lower() for part in (tool.name, tool.description, *tool.commands))
    ]
