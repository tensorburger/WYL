import io

import pytest
from rich.console import Console

import main
import wyl_app
from core import checker
from core.ai_bridge import BridgeError, Plan, parse_address
from core.config import Config
from core.executor import Result
from main import App, Command, parse


@pytest.mark.parametrize(
    "line,expected",
    [
        ("  ", None),
        ("wyl", Command("help")),
        ("wyl install", Command("install")),
        ("install", Command("install")),
        ("wyl language.turkish", Command("language", "turkish")),
        ("language.german", Command("language", "german")),
        ("wyl language turkish", Command("language", "turkish")),
        ("wyl ai scan 10.0.0.1", Command("ai", "scan 10.0.0.1")),
        ("wyl ai", Command("ai", "")),
        ("wyl host 10.0.2.2:1234", Command("host", "10.0.2.2:1234")),
        ("wyl host", Command("host", "")),
        ("install nmap please", Command("ai", "install nmap please")),
        ("host discovery on my lan", Command("ai", "host discovery on my lan")),
        ("ağımdaki cihazları bul", Command("ai", "ağımdaki cihazları bul")),
        ("wyl foo bar", Command("unknown", "foo bar")),
        ("quit", Command("exit")),
        ("wyl update", Command("update")),
        ("wyl update auto off", Command("update", "auto off")),
        ("update nmap please", Command("ai", "update nmap please")),
        ("tools", Command("tool")),
        ("wyl tool ports 10.0.0.1 22", Command("tool", "ports 10.0.0.1 22")),
    ],
)
def test_parse(line, expected):
    assert parse(line) == expected


@pytest.mark.parametrize("text", ["10.0.0.1", "10.0.0.1:0", "10.0.0.1:99999", "a b:1", "x@y:80"])
def test_bad_address(text):
    assert parse_address(text) is None


HELP = "Usage: nmap [options] target\n  -sV  versions\n  -p <ports>  ports\n  --open  only open\n"


class FakeBridge:
    base_url = "http://test/v1"
    corrected = None  # Default: the check finds nothing to correct.

    def __init__(self, command):
        self.command = command

    def find_model(self):
        raise BridgeError("ai.error_connection", url=self.base_url)

    def plan(self, request, language):
        return Plan(self.command, "because [bold]x[/nope]")

    def check(self, request, command, help_text, options, language):
        self.checked = (command, help_text, options)
        if isinstance(self.corrected, Exception):
            raise self.corrected
        return Plan(command if self.corrected is None else self.corrected, "checked")

    def replace_last_plan(self, plan):
        self.final = plan.command

    def summarize(self, *args):
        return "all **good**"


@pytest.fixture
def app(tmp_path, monkeypatch):
    app = App(Config(tmp_path / "config.json"), Console(file=io.StringIO(), width=100))
    app.ran = []

    def run(command, limit):
        app.ran.append(command)
        return Result(0, "output")

    monkeypatch.setattr(main, "run_captured", run)
    monkeypatch.setattr(main, "find_program", lambda name: name)
    monkeypatch.setattr(main, "discover", lambda: [])
    monkeypatch.setattr(checker, "find_program", lambda name: name)
    monkeypatch.setattr(checker, "read_help", lambda program, args, known: HELP)
    return app


def ask(app, monkeypatch, command, *answers, corrected=None):
    replies = iter(answers)
    monkeypatch.setattr(app.console, "input", lambda prompt: next(replies))
    app.bridge = app.checker.bridge = FakeBridge(command)
    app.bridge.corrected = corrected
    app.dispatch(Command("ai", "request"))
    return app.console.file.getvalue()


@pytest.mark.parametrize(
    "command,answers,runs",
    [
        ("nmap 10.0.0.1", ["y"], True),
        ("nmap 10.0.0.1", [""], True),
        ("nmap 10.0.0.1", ["n"], False),
        ("nmap 10.0.0.1", ["what", "n"], False),
        ("sudo nmap 10.0.0.1", [""], False),
        ("sudo nmap 10.0.0.1", ["y"], True),
        ("rm -rf /", [], False),
        ("nmap \x1b[8mx", [], False),
        ("", [], False),
    ],
)
def test_nothing_runs_without_approval(app, monkeypatch, command, answers, runs):
    ask(app, monkeypatch, command, *answers)
    assert app.ran == ([command] if runs else [])


def test_turkish_answers(app, monkeypatch):
    app.i18n.set_language("tr")
    assert "Özet" in ask(app, monkeypatch, "sudo nmap 10.0.0.1", "E")
    ask(app, monkeypatch, "nmap 10.0.0.1", "H")
    assert app.ran == ["sudo nmap 10.0.0.1"]


def test_command_is_corrected_before_approval(app, monkeypatch):
    shown = ask(app, monkeypatch, "nmap -Z 10.0.0.1", "", corrected="nmap -sV 10.0.0.1")
    assert app.bridge.checked == ("nmap -Z 10.0.0.1", HELP, "-Z : NOT IN THE HELP, must not be used")
    assert app.ran == ["nmap -sV 10.0.0.1"] and app.bridge.final == "nmap -sV 10.0.0.1"
    assert "First attempt: nmap -Z 10.0.0.1" in shown


@pytest.mark.parametrize(
    "corrected",
    ["reboot", "nmap x; reboot", "sudo rm -rf /", "", "nmap --script=vuln 10.0.0.1", "nmap -oN x 10.0.0.1"],
)
def test_correction_cannot_do_more_than_the_command(app, monkeypatch, corrected):
    ask(app, monkeypatch, "nmap 10.0.0.1", "y", corrected=corrected)
    assert app.ran == ["nmap 10.0.0.1"]


def test_correction_is_assessed_again(app, monkeypatch):
    shown = ask(app, monkeypatch, "nmap 10.0.0.1", "", corrected="sudo nmap 10.0.0.1")
    assert app.ran == [] and "root" in shown


@pytest.mark.parametrize(
    "help_text,corrected,note",
    [
        (HELP, "nmap --magic 10.0.0.1", "not in the help of nmap: --magic"),
        (HELP, BridgeError("ai.error_timeout", seconds=1), "could not be checked"),
        ("", None, "could not be read"),
    ],
)
def test_unverified_command_needs_an_explicit_yes(app, monkeypatch, help_text, corrected, note):
    monkeypatch.setattr(checker, "read_help", lambda *args: help_text)
    shown = ask(app, monkeypatch, "nmap 10.0.0.1", "", corrected=corrected)
    assert note in shown and app.ran == []


def test_basic_commands_and_own_tools_are_not_checked(app, monkeypatch):
    for command in ("ls -la", "wyl tool ports 10.0.0.1"):
        ask(app, monkeypatch, command, "")
        assert not hasattr(app.bridge, "checked")
    assert len(app.ran) == 2


def test_missing_tool_is_reported(app, monkeypatch):
    monkeypatch.setattr(main, "find_program", lambda name: None)
    assert "nmap is not installed" in ask(app, monkeypatch, "nmap 10.0.0.1")
    assert app.ran == []


def test_language_is_applied_and_saved(app):
    app.bridge = FakeBridge("")
    app.dispatch(Command("language", "turkish"))
    assert "Dil: Türkçe" in app.console.file.getvalue()
    assert Config(app.config.path).language == "tr"
    app.dispatch(Command("language", "klingon"))
    assert Config(app.config.path).language == "tr"


def test_unwritable_config_is_reported(app, monkeypatch):
    def fail():
        raise PermissionError("read-only")

    monkeypatch.setattr(app.config, "save", fail)
    app.bridge = FakeBridge("")
    app.dispatch(Command("language", "german"))
    assert "read-only" in app.console.file.getvalue()


@pytest.fixture
def screens(app, monkeypatch):
    """Every screen that was opened, as [config, shell]."""
    opened = []

    class FakeScreen:
        def __init__(self, *args):
            opened.append(args)

        def run(self):
            pass

    monkeypatch.setattr(wyl_app, "WylApp", FakeScreen)
    monkeypatch.setattr(app, "auto_update", lambda: opened.append("update"))
    return opened


def test_wyl_alone_opens_the_screen(app, screens):
    main.open_screen(app)
    app.dispatch(Command("ai"))
    assert screens[0] == screens[2] == "update"
    assert screens[1][0] is screens[3][0] is app.config


def test_command_typed_on_the_screen(app, screens, capsys):
    main.open_screen(app)
    shell = screens[1][1]
    shell("tool")
    shell("ai")  # Must not open a screen inside the screen.
    assert "wyl tool audit" in capsys.readouterr().out and len(screens) == 2


@pytest.mark.parametrize("changed,restarts", [(True, 1), (False, 0), (None, 0)])
def test_new_version_is_started(app, screens, monkeypatch, changed, restarts):
    started = []
    monkeypatch.setattr(main, "restart", lambda: started.append(1))
    monkeypatch.setattr(main.Updater, "update_wyl", lambda self: changed)
    main.open_screen(app)
    screens[1][1]("update wyl")
    assert len(started) == restarts
