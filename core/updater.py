"""Updates the installed tools, on request or automatically every few days."""

from __future__ import annotations

import datetime
import subprocess
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from rich.console import Console

from core.discovery import installed_packages
from core.executor import find_program, run_attached
from core.i18n import I18n
from core.installer import Tool, root_prefix, tools_in


def is_due(settings: dict[str, Any], today: datetime.date) -> bool:
    try:
        last = datetime.date.fromisoformat(settings["last"])
    except ValueError:
        return True
    # A date in the future means that the clock was reset, which is common in VMs.
    return not 0 <= (today - last).days < settings["interval_days"]


def source_of(tool: Tool) -> str | None:
    """How an installed tool got here: 'apt', 'go', 'pipx' or None."""
    path = find_program(tool.binary)
    if path is None:
        return None
    if tool.go and Path(path).parent == Path.home() / "go" / "bin":
        return "go"
    if tool.pipx and Path(path).parent == Path.home() / ".local" / "bin":
        return "pipx"
    return "apt"


ROOT = Path(__file__).resolve().parent.parent


class Updater:
    def __init__(self, console: Console, i18n: I18n) -> None:
        self.console = console
        self.i18n = i18n

    def update(self, found: Iterable[str] = ()) -> bool:
        """Update the catalog tools and the `found` packages, as far as they are installed.

        Returns False if a step failed.
        """
        installed = installed_packages()
        by_source: dict[str, list[Tool]] = {"apt": [], "go": [], "pipx": []}
        for tool in tools_in("all"):
            source = source_of(tool)
            if source:
                by_source[source].append(tool)
        # An "apt" tool that dpkg does not know was installed by hand; leave it alone.
        packages = {*found, *(tool.apt for tool in by_source["apt"])} & installed.keys()
        if not packages and not by_source["go"] and not by_source["pipx"]:
            self._say("update.nothing", "yellow")
            return True

        ok = self._apt(sorted(packages))
        for tool in by_source["go"]:
            ok = self._run(tool, "go", ["go", "install", str(tool.go)]) and ok
        for tool in by_source["pipx"]:
            ok = self._run(tool, "pipx", ["pipx", "upgrade", str(tool.pipx)]) and ok
        self._say("update.done" if ok else "update.failed", "green" if ok else "red")
        return ok

    def update_wyl(self) -> bool | None:
        """Fetch the newest WYL. Returns whether it changed, or None if that failed."""
        if not (ROOT / ".git").exists() or find_program("git") is None:
            self._say("update.wyl_no_git", "yellow")
            return None
        self._say("update.wyl", "cyan")
        before = self._revision()
        # Only ever moves forward; changes the user made are never overwritten.
        if run_attached(["git", "-C", str(ROOT), "pull", "--ff-only"]) != 0:
            self._say("update.wyl_failed", "red")
            return None
        if self._revision() == before:
            self._say("update.wyl_current", "green")
            return False
        if run_attached(["bash", str(ROOT / "install.sh")]) != 0:
            self._say("update.wyl_failed", "red")
            return None
        self._say("update.wyl_done", "green")
        return True

    @staticmethod
    def _revision() -> str:
        argv = ["git", "-C", str(ROOT), "rev-parse", "HEAD"]
        return subprocess.run(argv, capture_output=True, text=True).stdout.strip()

    def _apt(self, packages: list[str]) -> bool:
        if not packages:
            return True
        prefix = root_prefix()
        if prefix is None:
            self._say("install.no_sudo", "red")
            return False
        self._say("install.updating", "cyan")
        if run_attached([*prefix, "apt-get", "update"]) != 0:
            return False
        before = installed_packages()
        self._say("update.upgrading", "cyan", count=len(packages))
        # --only-upgrade: never pull in a tool the user has not installed.
        command = ["env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "install"]
        code = run_attached([*prefix, *command, "--only-upgrade", "-y", *packages])
        after = installed_packages()
        changed = False
        for package in packages:
            old, new = before.get(package), after.get(package)
            if old and new and old.version != new.version:
                changed = True
                self.console.print(
                    f"  {package}: {old.version} → {new.version}", style="green", markup=False
                )
        if code == 0 and not changed:
            self._say("update.current", "green")
        return code == 0

    def _run(self, tool: Tool, method: str, argv: list[str]) -> bool:
        self._say("update.tool", "cyan", tool=tool.binary, method=method)
        return run_attached(argv) == 0

    def _say(self, key: str, style: str, **values: object) -> None:
        self.console.print(self.i18n.t(key, **values), style=style, markup=False)
