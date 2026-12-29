import io

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from core import installer
from core.i18n import I18n
from core.installer import CATEGORIES, Installer, Tool, tools_in


@pytest.fixture
def system(monkeypatch):
    """A fake machine: `present` holds programs, `repo` maps apt packages to them."""

    class System:
        present = {"apt-get", "sudo"}
        repo: dict = {}
        calls: list = []

        def run(self, argv):
            self.calls.append(argv)
            if "apt-get" in argv and "install" in argv:
                packages = argv[argv.index("-y") + 1 :]
                if not all(p in self.repo for p in packages):
                    return 100
                self.present.update(self.repo[p] for p in packages)
            elif argv[0] == "go":
                self.present.add(argv[2].split("/")[2])
            elif argv[0] == "pipx":
                self.present.add(argv[2])
            return 0

    fake = System()
    fake.present, fake.repo, fake.calls = set(System.present), {}, []
    monkeypatch.setattr(installer, "find_program", lambda name: name if name in fake.present else None)
    monkeypatch.setattr(installer, "run_attached", fake.run)
    monkeypatch.setattr(installer.os, "geteuid", lambda: 1000, raising=False)
    return fake


def make():
    return Installer(Console(file=io.StringIO()), I18n())


def test_batch_install_uses_sudo(system):
    system.repo = {"nmap": "nmap", "theharvester": "theHarvester"}
    tools = [Tool("nmap", "nmap"), Tool("theHarvester", "theharvester")]
    assert make().install(tools) == []
    assert len(system.calls) == 2  # update + one install
    assert all(call[0] == "sudo" for call in system.calls)


def test_unknown_package_does_not_block_the_rest(system):
    system.repo = {"nmap": "nmap", "golang-go": "go", "pipx": "pipx"}
    tools = [
        Tool("nmap", "nmap"),
        Tool("ffuf", "ffuf", go="github.com/ffuf/ffuf"),
        Tool("wafw00f", "wafw00f", pipx="wafw00f"),
        Tool("ghost", "ghost"),
    ]
    assert [t.binary for t in make().install(tools)] == ["ghost"]
    assert system.calls[-1][0] != "sudo"  # go and pipx run as the user


def test_root_needs_no_sudo(system, monkeypatch):
    monkeypatch.setattr(installer.os, "geteuid", lambda: 0, raising=False)
    system.repo = {"nmap": "nmap"}
    assert make().install([Tool("nmap", "nmap")]) == []
    assert not any("sudo" in call for call in system.calls)


def test_refuses_without_apt_or_sudo(system):
    tools = [Tool("nmap", "nmap")]
    system.present = {"sudo"}
    assert make().install(tools) == tools
    system.present = {"apt-get"}
    assert make().install(tools) == tools
    assert system.calls == []


def test_catalog():
    assert len(tools_in("all")) == sum(map(len, CATEGORIES.values()))
    texts = I18n()
    for key in [*CATEGORIES, "all"]:
        assert texts.t(f"category.{key}") != f"category.{key}"


@pytest.mark.parametrize(
    "keys,category",
    [("\r", "network"), ("\x1b[B\r", "web"), ("5\r", "all"), ("\x03", None)],
)
def test_menu_accepts_arrows_and_numbers(keys, category):
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        pipe.send_text(keys)
        assert make().choose_category() == category
