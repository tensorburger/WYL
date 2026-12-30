"""Decides which commands WYL may run without asking.

A command runs unasked only if it is read-only AND every address in it was named
by the user. Whatever a tool's output or the model brings up is not in scope, so
a hostile banner or an invented address always ends in a question to the user.
When in doubt, the answer here is "ask".
"""

from __future__ import annotations

import ipaddress
import re
import subprocess

from core.executor import BASIC_PROGRAMS, SAFE_OWN_TOOLS, Risk, assess

Network = ipaddress.IPv4Network | ipaddress.IPv6Network

# Reconnaissance tools that are fine to start unasked against a target in scope.
UNASKED_TOOLS = frozenset("ffuf gobuster nikto nmap wafw00f whatweb".split())
NETWORK_BASICS = frozenset("dig host nslookup ping traceroute whois".split())
# These print file contents, which would then be sent to the AI server.
FILE_READERS = frozenset("cat cut file head sort tail uniq wc".split())
SUBCOMMANDS = frozenset("dir dns vhost fuzz".split())
SAFE_SCRIPTS = frozenset("default safe version banner http-title http-headers ssl-cert".split())
# Options that write files, start programs, read target lists or reroute traffic.
_RISKY_OPTION = re.compile(
    r"^-(?:o|iL|iR|S$|D$)|output|config|input|exec|shell|script|proxy|proxies|save|log|resume"
    r"|decoy|spoof|datadir|request",
)

_HOST = r"(?:[a-z0-9_](?:[a-z0-9_-]*[a-z0-9_])?\.)+[a-z][a-z0-9-]*[a-z0-9]"
_IPV4 = r"\d{1,3}(?:\.\d{1,3}){3}"
_IN_TEXT = re.compile(rf"(?<![\w.-])(?:{_IPV4}(?:/\d{{1,2}}|-\d{{1,3}})?|{_HOST})(?![\w-])", re.I)


class Scope:
    """The targets the user has named."""

    def __init__(self) -> None:
        self.networks: list[Network] = [ipaddress.ip_network("127.0.0.0/8")]
        self.hosts: set[str] = {"localhost"}

    def learn(self, text: str) -> None:
        """Add every address in something the user wrote or approved."""
        for match in _IN_TEXT.finditer(text):
            self.add(match[0])

    def add(self, target: str) -> None:
        """Add one address, network or machine name."""
        networks = _networks(target)
        if networks:
            self.networks += networks
        else:
            self.hosts.add(target.lower())

    def covers(self, target: str) -> bool:
        networks = _networks(target)
        if not networks:
            return target.lower() in self.hosts
        return all(
            any(net.version == own.version and net.subnet_of(own) for own in self.networks)
            for net in networks
        )


def _networks(target: str) -> list[Network]:
    """Addresses meant by '10.0.0.5', '10.0.0.0/24', '10.0.0.1-50' or '10.0.0.*'."""
    if match := re.fullmatch(rf"({_IPV4})-(\d{{1,3}})", target):
        try:
            first = ipaddress.IPv4Address(match[1])
            last = ipaddress.IPv4Address(match[1].rsplit(".", 1)[0] + "." + match[2])
            return list(ipaddress.summarize_address_range(first, last))
        except ValueError:
            return []
    if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){2}\.\*", target):
        target = target[:-1] + "0/24"
    try:
        return [ipaddress.ip_network(target, strict=False)]
    except ValueError:
        return []


def misuse(command: str) -> str:
    """What is wrong with the use of one of WYL's own tools, as a note for the AI; '' if nothing."""
    for segment in assess(command).segments:
        if segment[:2] != ["wyl", "tool"] or len(segment) < 4:
            continue
        name, target = segment[2], segment[3]
        if name == "audit":
            return '"wyl tool audit" takes no arguments; it only checks this Kali machine.'
        several = len(nets := _networks(target)) > 1 or any(net.num_addresses > 1 for net in nets)
        if name in SAFE_OWN_TOOLS and several:
            return (
                f'"wyl tool {name}" takes one device, not a network. '
                f'To find the devices on a network use "nmap -sn {target}".'
            )
    return ""


def _target_in(token: str) -> str | None:
    """The address in an argument, or None if the argument is something else."""
    if token.startswith(("/", "~", "./")) or re.search(r"\s", token):
        return None  # A path or a header
    text = re.sub(r"^[a-z][a-z0-9+.-]*://", "", token, flags=re.I).lstrip("@")
    is_url = "://" in token
    if _networks(text):
        return text
    text = text.split("?")[0].split("#")[0].split("/")[0].rsplit("@", 1)[-1]
    text = re.sub(r":(?:\d+|\w+)$", "", text)
    if is_url or _networks(text) or re.fullmatch(_HOST, text, re.I) or text.lower() == "localhost":
        return text
    # "10.1", "10.0.0.1,5" and the like: addresses we do not try to understand.
    return text if re.fullmatch(r"[\d*-]+(?:[.,][\d*,-]+)*\.[\d*,.-]+", text) else None


def local_addresses() -> list[tuple[str, str]]:
    """The networks this machine is in, such as ('eth0', '192.168.1.40/24')."""
    try:
        output = subprocess.run(
            ["ip", "-o", "-4", "addr", "show", "scope", "global"], capture_output=True, text=True
        ).stdout
    except OSError:
        return []
    # 2: eth0    inet 192.168.1.40/24 brd 192.168.1.255 scope global dynamic eth0 ...
    return re.findall(r"^\d+:\s+(\S+)\s+inet\s+(\S+)", output, re.MULTILINE)


def own_networks() -> str:
    """The same as text for the AI's prompt."""
    return ", ".join(f"{address} ({name})" for name, address in local_addresses()) or "unknown"


def runs_unasked(command: str, scope: Scope) -> bool:
    assessment = assess(command)
    if assessment.risk is not Risk.SAFE or not assessment.segments:
        return False
    if re.search(r"(?<!&)&(?!&)", command.replace("2>&1", "")) and "://" not in command:
        return False  # Leaves something running in the background.
    return all(_segment_is_fine(segment[0], segment[1:], scope) for segment in assessment.segments)


def _segment_is_fine(program: str, args: list[str], scope: Scope) -> bool:
    if program == "wyl":  # assess() has already checked that it is one of our own tools.
        if args[1] not in SAFE_OWN_TOOLS:
            return False
        return args[1] == "audit" or _targets_covered(args[2:], scope)
    if program in UNASKED_TOOLS:
        return not _has_risky_option(args) and _targets_covered(args, scope)
    if program in NETWORK_BASICS:
        return not _has_risky_option(args) and _targets_covered(args, scope)
    if program not in BASIC_PROGRAMS:
        return False
    words = [arg for arg in args if not arg.startswith("-") and not arg.isdecimal()]
    if program in FILE_READERS:
        return not words
    if program == "grep":
        # One word is the pattern; more would be files.
        return len(words) <= 1 and not any(re.match(r"-\w*[rRf]|--(?:file|rec)", a) for a in args)
    return True


def _has_risky_option(args: list[str]) -> bool:
    for index, arg in enumerate(args):
        if not arg.startswith("-") or not _RISKY_OPTION.search(arg.split("=")[0]):
            continue
        if arg.split("=")[0] == "--script":
            value = arg.partition("=")[2] or "".join(args[index + 1 : index + 2])
            if value and set(value.split(",")) <= SAFE_SCRIPTS:
                continue
        return True
    return False


def adds_risk(before: str, after: str) -> bool:
    """Whether a changed command does something riskier than looking that it did not do before."""

    def risky(command: str) -> bool:
        return any(_has_risky_option(segment[1:]) for segment in assess(command).segments)

    return risky(after) and not risky(before)


def _targets_covered(args: list[str], scope: Scope) -> bool:
    found = False
    after_option = False
    for arg in args:
        value = arg.partition("=")[2] if arg.startswith("-") else arg
        target = _target_in(value) if value else None
        if target is not None:
            if not scope.covers(target):
                return False
            found = True
        elif not arg.startswith("-") and not after_option and arg not in SUBCOMMANDS:
            # A lone word may be the name of a machine, such as "dc01".
            if arg.lower() in scope.hosts:
                found = True
            elif not re.fullmatch(r"[\d,-]+", arg):
                return False
        after_option = arg.startswith("-") and "=" not in arg
    return found
