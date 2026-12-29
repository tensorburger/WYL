"""Category based installation of the usual Kali tools."""

from __future__ import annotations

import os
from dataclasses import dataclass

import questionary
from rich.console import Console
from rich.table import Table

from core.executor import find_program, run_attached
from core.i18n import I18n


@dataclass(frozen=True)
class Tool:
    binary: str
    apt: str
    # Used only when apt cannot provide the package.
    go: str | None = None
    pipx: str | None = None


CATEGORIES: dict[str, list[Tool]] = {
    "network": [
        Tool("nmap", "nmap"),
        Tool("masscan", "masscan"),
        Tool("arp-scan", "arp-scan"),
        Tool("netdiscover", "netdiscover"),
        Tool("dnsrecon", "dnsrecon"),
        Tool("dnsenum", "dnsenum"),
    ],
    "web": [
        Tool("gobuster", "gobuster", go="github.com/OJ/gobuster/v3@latest"),
        Tool("nikto", "nikto"),
        Tool("whatweb", "whatweb"),
        Tool("ffuf", "ffuf", go="github.com/ffuf/ffuf/v2@latest"),
        Tool("wafw00f", "wafw00f", pipx="wafw00f"),
        Tool("sqlmap", "sqlmap", pipx="sqlmap"),
    ],
    "osint": [
        Tool("theHarvester", "theharvester"),
        Tool("recon-ng", "recon-ng"),
        Tool("amass", "amass"),
        Tool(
            "subfinder",
            "subfinder",
            go="github.com/projectdiscovery/subfinder/v2/cmd/subfinder@latest",
        ),
        Tool("sherlock", "sherlock", pipx="sherlock-project"),
        Tool("whois", "whois"),
    ],
    "wireless": [
        Tool("aircrack-ng", "aircrack-ng"),
        Tool("reaver", "reaver"),
        Tool("wifite", "wifite"),
        Tool("hcxdumptool", "hcxdumptool"),
        Tool("hcxpcapngtool", "hcxtools"),
    ],
}


def tools_in(category: str) -> list[Tool]:
    if category == "all":
        return [tool for tools in CATEGORIES.values() for tool in tools]
    return CATEGORIES[category]


def missing_from(tools: list[Tool]) -> list[Tool]:
    return [tool for tool in tools if find_program(tool.binary) is None]


def root_prefix() -> list[str] | None:
    """What to put before a command that needs root; None if root is out of reach."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return []
    return ["sudo"] if find_program("sudo") else None


class Installer:
    def __init__(self, console: Console, i18n: I18n) -> None:
        self.console = console
        self.i18n = i18n

    def choose_category(self) -> str | None:
        """Show the category menu. Returns None if the user cancels."""
        t = self.i18n.t
        return questionary.select(
            t("install.choose"),
            choices=[
                questionary.Choice(t(f"category.{key}"), value=key) for key in [*CATEGORIES, "all"]
            ],
            use_shortcuts=True,  # Number keys work in addition to the arrows.
            use_arrow_keys=True,
            instruction=" ",
        ).ask(kbi_msg="")

    def show_status(self, tools: list[Tool]) -> None:
        t = self.i18n.t
        missing = missing_from(tools)
        table = Table(border_style="cyan")
        table.add_column(t("install.tool"), style="bold")
        table.add_column(t("install.status"))
        for tool in tools:
            if tool in missing:
                table.add_row(tool.binary, f"[yellow]✗ {t('install.missing')}[/]")
            else:
                table.add_row(tool.binary, f"[green]✓ {t('install.installed')}[/]")
        self.console.print(table)

    def install(self, tools: list[Tool]) -> list[Tool]:
        """Install the given tools and return those that are still missing."""
        t = self.i18n.t
        if find_program("apt-get") is None:
            self.console.print(t("install.unsupported"), style="red")
            return tools
        prefix = root_prefix()
        if prefix is None:
            self.console.print(t("install.no_sudo"), style="red")
            return tools

        self.console.print(t("install.updating"), style="cyan")
        if run_attached([*prefix, "apt-get", "update"]) != 0:
            self.console.print(t("install.update_failed"), style="yellow")

        self._apt(prefix, tools)
        remaining = missing_from(tools)
        # One unknown package makes apt reject the whole batch, so retry singly.
        if len(tools) > 1:
            for tool in remaining:
                self._apt(prefix, [tool])
            remaining = missing_from(remaining)
        for tool in remaining:
            self._fallback(prefix, tool)
        return missing_from(remaining)

    def _apt(self, prefix: list[str], tools: list[Tool]) -> None:
        self._announce(", ".join(tool.binary for tool in tools), "apt")
        # Without this, packages such as macchanger stop to ask questions.
        environment = ["env", "DEBIAN_FRONTEND=noninteractive"]
        packages = [tool.apt for tool in tools]
        run_attached([*prefix, *environment, "apt-get", "install", "-y", *packages])

    def _fallback(self, prefix: list[str], tool: Tool) -> None:
        if tool.go:
            helper, package, argv = "go", "golang-go", ["go", "install", tool.go]
        elif tool.pipx:
            # Kali's Python is externally managed (PEP 668), so plain pip is refused.
            helper, package, argv = "pipx", "pipx", ["pipx", "install", tool.pipx]
        else:
            return
        if find_program(helper) is None:
            self._apt(prefix, [Tool(helper, package)])
        if find_program(helper) is not None:
            self._announce(tool.binary, helper)
            run_attached(argv)

    def _announce(self, tool: str, method: str) -> None:
        self.console.print(self.i18n.t("install.trying", tool=tool, method=method), style="cyan")
