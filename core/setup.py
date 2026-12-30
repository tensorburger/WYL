"""Sets up tools, so that the user only picks what they want and never an option.

An action is a goal in plain words plus a command with blanks such as {host}.
Common tools have built-in actions. For every other tool the AI reads the tool's
own help and writes them; each one is checked against that help before it is shown.
The blanks are filled from the user's target and from what the system tells.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path

from core.ai_bridge import AIBridge
from core.executor import Risk, assess
from core.helptext import shorten, undocumented

CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "wyl" / "actions.json"
MAX_HELP_CHARS = 9000
BLANK = re.compile(r"\{(\w+)\}")

# Blanks taken from the target, found on the system, or asked for.
TARGET_BLANKS = ("target", "network", "host", "url", "domain")
SYSTEM_BLANKS = ("interface", "wordlist", "passwords")
ASKED_BLANKS = ("file", "text", "username", "args")
BLANKS = frozenset(TARGET_BLANKS + SYSTEM_BLANKS + ASKED_BLANKS)

WORDLISTS = (
    "/usr/share/wordlists/dirb/common.txt",
    "/usr/share/dirb/wordlists/common.txt",
    "/usr/share/seclists/Discovery/Web-Content/common.txt",
    "/usr/share/wordlists/dirbuster/directory-list-2.3-small.txt",
)
PASSWORD_LISTS = (
    "/usr/share/wordlists/rockyou.txt",
    "/usr/share/john/password.lst",
    "/usr/share/wordlists/fasttrack.txt",
)

# Translation key of the goal ("action.<key>") and the command that reaches it.
RECIPES: dict[str, list[tuple[str, str]]] = {
    "nmap": [
        ("devices", "nmap -sn {network}"),
        ("ports", "nmap -F {target}"),
        ("services", "nmap -sV {host}"),
        ("all_ports", "nmap -p- -T4 {host}"),
        ("known_flaws", "nmap -sV --script=vuln {host}"),
    ],
    "masscan": [("ports_fast", "sudo masscan {network} -p1-1000 --rate=1000")],
    "arp-scan": [("devices", "sudo arp-scan --localnet")],
    "netdiscover": [("devices", "sudo netdiscover -P -r {network}")],
    "nbtscan": [("windows_names", "nbtscan {network}")],
    "dnsrecon": [("dns", "dnsrecon -d {domain}")],
    "dnsenum": [("dns", "dnsenum --noreverse {domain}")],
    "whois": [("owner", "whois {domain}")],
    "subfinder": [("subdomains", "subfinder -silent -d {domain}")],
    "theharvester": [("subdomains", "theHarvester -d {domain} -b crtsh")],
    "sherlock": [("username", "sherlock --timeout 10 {username}")],
    "whatweb": [("web_tech", "whatweb {url}")],
    "wafw00f": [("firewall", "wafw00f {url}")],
    "nikto": [("web_flaws", "nikto -h {url} -maxtime 10m -ask no")],
    "gobuster": [("hidden_pages", "gobuster dir -u {url} -w {wordlist} -q")],
    "ffuf": [("hidden_pages", "ffuf -s -u {url}/FUZZ -w {wordlist}")],
    "dirb": [("hidden_pages", "dirb {url} {wordlist} -S -r")],
    "sqlmap": [("sql_flaws", "sqlmap -u {url} --batch --forms --crawl=2")],
    "wpscan": [
        ("wordpress", "wpscan --url {url} --no-update"),
        ("wordpress_users", "wpscan --url {url} --no-update --enumerate u"),
    ],
    "sslscan": [("encryption", "sslscan {host}")],
    "smbmap": [("shares", "smbmap -H {host}")],
    "smbclient": [("shares", "smbclient -N -L {host}")],
    "enum4linux": [("windows_info", "enum4linux -a {host}")],
    "exploitdb": [("exploit_search", "searchsploit {text}")],
    "hashid": [("hash_type", "hashid {text}")],
    "john": [
        ("crack", "john --wordlist={passwords} {file}"),
        ("cracked", "john --show {file}"),
    ],
    "binwalk": [("file_inside", "binwalk {file}")],
    "libimage-exiftool-perl": [("metadata", "exiftool {file}")],
    "aircrack-ng": [("crack_wifi", "aircrack-ng -w {passwords} {file}")],
    "tcpdump": [("traffic", "sudo tcpdump -i {interface} -c 50 -nn")],
    "lynis": [("audit", "sudo lynis audit system --quick --no-colors")],
    # WYL's own tools
    "wyl ports": [("ports", "wyl tool ports {host}")],
    "wyl headers": [("web_headers", "wyl tool headers {url}")],
    "wyl tls": [("encryption", "wyl tool tls {host}")],
    "wyl audit": [("audit", "wyl tool audit")],
}


@dataclass(frozen=True)
class Action:
    title: str
    command: str
    trusted: bool = False  # Built in, as opposed to written by the AI

    @property
    def blanks(self) -> list[str]:
        return list(dict.fromkeys(BLANK.findall(self.command)))


# Small models name a blank after the help's "<target-domain>" or fill in a path they remember.
_SIMILAR = [
    ("domain", "domain"), ("url", "url"), ("word", "wordlist"), ("dict", "wordlist"),
    ("pass", "passwords"), ("user", "username"), ("interface", "interface"), ("iface", "interface"),
    ("net", "network"), ("host", "host"), ("ip", "host"), ("address", "host"), ("target", "target"),
    ("file", "file"),
]


def normalize(command: str) -> str:
    """Turn blanks that are only spelled differently into the ones WYL can fill."""

    def known(match: re.Match[str]) -> str:
        name = match[1].lower()
        if name in BLANKS:
            return "{" + name + "}"
        parts = re.split(r"[\W_]+", name)
        for part, blank in _SIMILAR:
            if any(word.startswith(part) for word in parts):
                return "{" + blank + "}"
        return match[0]

    command = re.sub(r"\{([\w -]+)\}", known, command)
    return re.sub(r"(?<=[\s=])/\S*(?:wordlist|words)\S*", "{wordlist}", command)


def usable(command: str, commands: list[str], help_text: str) -> bool:
    """Whether a command written by the AI may become an action of a tool."""
    if not set(BLANK.findall(command)) <= BLANKS:
        return False
    example = BLANK.sub("x", command)
    if re.search(r"[|;&<>$`\n<>{}]", example):
        return False  # One plain command; leftovers such as "<ip>" are blanks we cannot fill.
    assessment = assess(example)
    if assessment.risk is Risk.BLOCKED or len(assessment.segments) != 1:
        return False
    program, *args = assessment.segments[0]
    if any(re.search(r"(?:^|=)[~/]|\d+(?:\.\d+){3}|example\.|://", arg) for arg in args):
        return False  # An example value; it would run against something the user never named.
    return program in commands and not undocumented(args, help_text)


class ToolSetup:
    """Actions for a tool, written once by the AI and then remembered."""

    def __init__(self, bridge: AIBridge, cache: Path = CACHE) -> None:
        self.bridge = bridge
        self._cache = cache

    def prepare(self, name: str, commands: list[str], help_text: str, language: str) -> list[Action]:
        """Raises BridgeError if the AI is needed but cannot be reached."""
        help_hash = hashlib.sha256(help_text.encode()).hexdigest()[:16]
        saved = self._load()
        entry = saved.get(f"{language}/{name}")
        # A new version of the tool has a new help, and gets new actions.
        if not isinstance(entry, dict) or entry.get("help") != help_hash:
            text = shorten(help_text, [], MAX_HELP_CHARS)
            found = [
                [title, normalize(command)]
                for title, command in self.bridge.configure(name, commands, text, language)
            ]
            entry = {"help": help_hash, "actions": found}
            if any(usable(command, commands, help_text) for _, command in found):
                saved[f"{language}/{name}"] = entry
                self._save(saved)
        actions = {}
        for title, command in entry.get("actions", []):
            if usable(command, commands, help_text):
                actions.setdefault(command, Action(title, command))
        return list(actions.values())

    def _load(self) -> dict:
        try:
            data = json.loads(self._cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, data: dict) -> None:
        try:
            self._cache.parent.mkdir(parents=True, exist_ok=True)
            self._cache.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass  # Only costs asking the AI again.


# --- filling the blanks ----------------------------------------------------


def clean_target(text: str) -> str:
    """The target in what the user typed; '' if it cannot be one."""
    text = text.strip().strip("'\"")
    if not text or text.startswith("-") or re.search(r"\s", text):
        return ""
    return text.rstrip("/") if not re.fullmatch(r"[a-z]+:/*", text, re.I) else ""


def is_network(target: str) -> bool:
    try:
        return ipaddress.ip_network(target, strict=False).num_addresses > 1
    except ValueError:
        return bool(re.fullmatch(r"[\d.]+(?:-\d+|\.\*)", target))


def _is_address(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def host_of(target: str) -> str:
    """'https://site.lab:8443/a?b' -> 'site.lab'"""
    if _is_address(target):
        return target
    text = re.sub(r"^[a-z][a-z0-9+.-]*://", "", target, flags=re.I)
    text = re.split(r"[/?#]", text)[0].rsplit("@", 1)[-1]
    return re.sub(r":\d+$", "", text)


def from_target(blank: str, target: str) -> str:
    """What the target means for a blank; '' if it does not fit, so the user has to say."""
    if not target:
        return ""
    if blank == "target":
        return target if is_network(target) else host_of(target)
    if blank == "network":
        return target if is_network(target) else ""
    if is_network(target):
        return ""
    if blank == "url":
        return target if "://" in target else f"http://{target}"
    host = host_of(target)
    if blank == "domain":
        return "" if _is_address(host) or "." not in host else host
    return host


def from_system(blank: str) -> str:
    if blank == "interface":
        return default_interface()
    paths = WORDLISTS if blank == "wordlist" else PASSWORD_LISTS
    return next((path for path in paths if Path(path).is_file()), "")


def default_interface() -> str:
    try:
        output = subprocess.run(
            ["ip", "-o", "route", "show", "default"], capture_output=True, text=True
        ).stdout
    except OSError:
        return ""
    match = re.search(r"\bdev (\S+)", output)
    return match[1] if match else ""


def fill(command: str, values: dict[str, str]) -> str:
    """Put the values in, quoted, so that they always stay one argument."""

    def value(match: re.Match[str]) -> str:
        text = values[match[1]]
        if match[1] == "args":
            return shlex.join(shlex.split(text))
        return shlex.quote(text)

    return BLANK.sub(value, command)
