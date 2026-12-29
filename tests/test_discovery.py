import io
import sys

import pytest
from rich.console import Console

import main
from core import discovery
from core.ai_bridge import AIBridge
from core.config import Config
from core.discovery import FoundTool, Package, _menu_words, discover, installed_packages, select
from main import App, Command, parse

DPKG = """\
ii \tnmap\t7.95\tThe Network Mapper
ii \tsleuthkit\t4.12\tdisk forensics tools
ii \thydra\t9.5\tfast login cracker
ii \twhois\t5.6\twhois client
ii \tkali-menu\t2026\tmenu
ii \tbash\t5.2\tGNU shell
rc \tnikto\t2.5\tremoved, only its settings are left
"""

APT_DEPENDS = """\
kali-tools-information-gathering
  Depends: nmap
 |Depends: whois
  Depends: <virtual-thing>
    bash
  Depends: masscan
kali-tools-top10
  Depends: hydra
  Depends: kali-tools-web
"""


def desktop(package, command, categories, comment=""):
    return (
        f"[Desktop Entry]\nName=x\nName[de]=y\nComment={comment}\nExec={command}\n"
        f"Categories={categories}\nX-Kali-Package={package}\n"
    )


def in_shell(command):
    return f'/usr/share/kali-menu/exec-in-shell "{command}"'


@pytest.fixture
def system(tmp_path, monkeypatch):
    menu, info, user = (tmp_path / name for name in ("menu", "info", "bin"))
    for directory in (menu, info, user):
        directory.mkdir()
    entries = {
        "kali-nmap": desktop("nmap", in_shell("nmap -h"), "kali-network-information;", "Scanner"),
        "kali-mmls": desktop("sleuthkit", in_shell("mmls"), "kali-sleuth-kit-suite", "Partitions"),
        "kali-fls": desktop("sleuthkit", in_shell("sudo fls -h"), "kali-forensics", "Files"),
        "kali-hydra": desktop("hydra", "/usr/share/kali-menu/helper-scripts/hydra.sh", "kali-brute-force"),
        "kali-nikto": desktop("nikto", in_shell("nikto"), "kali-web-scanning"),
        "kali-docs": desktop("kali-menu", "x-www-browser https://www.kali.org", "kali-offsec-links"),
        "kali-bash-installer": desktop("bash", "bash", ""),
    }
    for name, text in entries.items():
        (menu / f"{name}.desktop").write_text(text)
    # dpkg adds the architecture to some names; Windows does not allow the colon.
    hydra = "hydra.list" if sys.platform == "win32" else "hydra:amd64.list"
    (info / hydra).write_text("/.\n/usr/bin\n/usr/bin/pw-inspector\n/usr/bin/hydra\n/usr/share/x\n")
    (info / "whois.list").write_text("/usr/bin/whois\n/usr/share/man/man1/whois.1.gz\n")
    for name in ("nuclei", "nmap", "wyl"):
        (user / name).write_text("#!/bin/sh\n")
    monkeypatch.setattr(discovery.os, "access", lambda path, mode: True)
    monkeypatch.setattr(discovery, "find_program", lambda name: name)

    def output(argv):
        if argv[0] == "dpkg-query":
            return DPKG
        return "kali-tools-top10\nkali-tools-information-gathering\n" if "pkgnames" in argv else APT_DEPENDS

    monkeypatch.setattr(discovery, "_output", output)
    return lambda: discover(menu, info, [user, tmp_path / "missing"], output)


def test_installed_packages(system):
    packages = installed_packages()
    assert packages["nmap"] == Package("7.95", "The Network Mapper")
    assert "nikto" not in packages


def test_discover_combines_all_sources(system):
    tools = {tool.name: tool for tool in system()}
    assert set(tools) == {"nmap", "sleuthkit", "hydra", "whois", "nuclei"}
    assert tools["nmap"].description == "Scanner"
    assert tools["sleuthkit"].commands == ["fls", "mmls"]
    assert tools["sleuthkit"].help_options == {"fls": "-h"}
    assert tools["sleuthkit"].description == "disk forensics tools"
    assert tools["hydra"].commands == ["hydra", "pw-inspector"]  # Own name first
    assert tools["whois"].groups == {"info"} and tools["whois"].commands == ["whois"]
    assert tools["nuclei"].package is None and tools["nuclei"].groups == {"other"}


@pytest.mark.parametrize(
    "line,words",
    [
        (in_shell("nmap -h"), ["nmap", "-h"]),
        (in_shell("sudo mdk3 --help"), ["mdk3", "--help"]),
        ("pkexec guymager", ["guymager"]),
        ("chirpw %F", ["chirpw", "%F"]),
        ("x-www-browser https://x", []),
        ("/usr/share/kali-menu/helper-scripts/john.sh", []),
        ("/usr/share/kali-menu/install-packages maltego", []),
        ("'broken", []),
        ("", []),
    ],
)
def test_menu_words(line, words):
    assert _menu_words(line) == words


def test_select_by_group_or_text(system):
    tools = system()
    assert [t.name for t in select(tools, "forensics")] == ["sleuthkit"]
    assert [t.name for t in select(tools, "PW-insp")] == ["hydra"]
    assert [t.name for t in select(tools, "mapper")] == []
    assert [t.name for t in select(tools, "scanner")] == ["nmap"]


@pytest.fixture
def app(tmp_path, monkeypatch):
    app = App(Config(tmp_path / "config.json"), Console(file=io.StringIO(), width=140))
    app.scans = 0

    def scan():
        app.scans += 1
        return [
            FoundTool("nmap", "Scanner [bold]", ["nmap"], {"info"}, "nmap"),
            FoundTool("seclists", "Word lists", [], {"passwords"}, "seclists"),
            FoundTool("nuclei", "", ["nuclei"], {"other"}),
        ]

    monkeypatch.setattr(main, "discover", scan)
    return app


def test_discover_command(app):
    assert parse("wyl discover web") == Command("discover", "web")
    assert parse("discover hosts on my lan") == Command("ai", "discover hosts on my lan")
    assert app.dispatch(Command("discover"))
    assert app.dispatch(Command("discover", "info"))
    assert not app.dispatch(Command("discover", "zzz"))
    shown = app.console.file.getvalue()
    assert "3 tools" in shown and "Scanner [bold]" in shown and "matches 'zzz'" in shown


def test_scan_is_remembered_and_shared(app, monkeypatch):
    updated = []
    monkeypatch.setattr(app.updater, "update", lambda found: updated.append(found) or True)
    app.found_tools()
    app.found_tools()
    assert app.scans == 1 and app.bridge.installed == ["nmap", "nuclei"]
    app.dispatch(Command("update"))
    assert updated == [["nmap", "seclists"]]
    app.found_tools()
    assert app.scans == 2  # Versions and tools may have changed


def test_long_tool_list_is_cut_at_a_name():
    bridge = AIBridge({})
    assert bridge._installed_text() == "unknown"
    bridge.installed = [f"tool{number}" for number in range(2000)]
    text = bridge._installed_text()
    assert len(text) < 5100 and text.endswith(", and others")
    assert all(name.startswith("tool") for name in text.split(", ")[:-1])
