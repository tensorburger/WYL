"""Read-only security check of the machine WYL runs on."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

from core.toolkit import Context, OwnTool, ToolError

Finding = tuple[bool | None, str, str]  # verdict, translation key of the check, detail


def check_accounts(etc: Path) -> list[Finding]:
    findings: list[Finding] = []
    rows = [line.split(":") for line in (etc / "passwd").read_text().splitlines()]
    extra = [row[0] for row in rows if len(row) > 2 and row[2] == "0" and row[0] != "root"]
    findings.append((not extra, "tool.audit.uid0", ", ".join(extra)))

    shadow = etc / "shadow"
    try:
        lines = shadow.read_text().splitlines()
    except PermissionError:
        findings.append((None, "tool.audit.empty_passwords", "tool.audit.needs_root"))
    except FileNotFoundError:
        pass
    else:
        empty = [line.split(":")[0] for line in lines if line.split(":")[1:2] == [""]]
        findings.append((not empty, "tool.audit.empty_passwords", ", ".join(empty)))
    return findings


def sshd_settings(etc: Path) -> dict[str, str] | None:
    """Effective global sshd options, or None without a server. The first value wins."""
    main = etc / "ssh" / "sshd_config"
    if not main.exists():
        return None
    settings: dict[str, str] = {}

    def read(path: Path) -> None:
        for line in path.read_text(errors="replace").splitlines():
            words = line.split("#")[0].replace("=", " ").split()
            if len(words) < 2:
                continue
            name = words[0].lower()
            if name == "match":
                return  # Conditional options from here on.
            if name == "include":
                for pattern in words[1:]:
                    pattern = pattern.removeprefix("/etc/ssh/")
                    if not pattern.startswith("/"):
                        for included in sorted((etc / "ssh").glob(pattern)):
                            read(included)
            else:
                settings.setdefault(name, words[1].strip('"').lower())

    read(main)
    return settings


def check_ssh(etc: Path) -> list[Finding]:
    try:
        settings = sshd_settings(etc)
    except PermissionError:
        return [(None, "tool.audit.ssh_root", "tool.audit.needs_root")]
    if settings is None:
        return []
    root = settings.get("permitrootlogin", "prohibit-password")
    password = settings.get("passwordauthentication", "yes")
    return [
        (root != "yes", "tool.audit.ssh_root", f"PermitRootLogin {root}"),
        (password != "yes", "tool.audit.ssh_password", f"PasswordAuthentication {password}"),
    ]


def check_path(path: str) -> list[Finding]:
    """Directories in PATH where any user could plant a program."""
    bad = []
    for entry in filter(None, path.split(os.pathsep)):
        try:
            mode = os.stat(entry).st_mode
        except OSError:
            continue
        if mode & stat.S_IWOTH:
            bad.append(entry)
    return [(not bad, "tool.audit.path", ", ".join(bad))]


def check_aslr(proc: Path) -> list[Finding]:
    try:
        value = (proc / "sys/kernel/randomize_va_space").read_text().strip()
    except OSError:
        return []
    return [(value == "2", "tool.audit.aslr", f"randomize_va_space = {value}")]


def exposed_services(ss_output: str) -> list[str]:
    """Sockets from 'ss -tulnH' that accept connections from other machines."""
    found = set()
    for line in ss_output.splitlines():
        fields = line.split()
        if len(fields) < 5:
            continue
        address, _, port = fields[4].rpartition(":")
        address = address.split("%")[0].strip("[]")
        if not address.startswith("127.") and address not in ("::1", "::ffff:127.0.0.1"):
            found.add(f"{port}/{fields[0]}")
    return sorted(found, key=lambda item: (int(item.split("/")[0]), item))


def check_services() -> list[Finding]:
    try:
        output = subprocess.run(["ss", "-tulnH"], capture_output=True, text=True).stdout
    except OSError:
        return []
    services = exposed_services(output)
    return [(None if services else True, "tool.audit.services", ", ".join(services))]


def run(ctx: Context, args: list[str]) -> None:
    if args:
        raise ToolError("tool.usage", usage="wyl tool audit")
    if sys.platform != "linux":
        raise ToolError("tool.audit.linux_only")
    etc = Path("/etc")
    findings = [
        *check_services(),
        *check_accounts(etc),
        *check_ssh(etc),
        *check_path(os.environ.get("PATH", "")),
        *check_aslr(Path("/proc")),
    ]
    table = ctx.table(ctx.t("tool.verdict"), ctx.t("tool.check"), ctx.t("tool.detail"))
    for verdict, key, detail in findings:
        # t() returns text it does not know unchanged.
        table.add_row(ctx.mark(verdict), ctx.t(key), ctx.literal(ctx.t(detail) if detail else ""))
    ctx.console.print(table)


TOOL = OwnTool("audit", "", "Check the security of this machine (read-only)", run)
