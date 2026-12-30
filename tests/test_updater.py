import datetime
import io

import pytest
from rich.console import Console

import main
from core import installer, updater
from core.config import Config
from core.discovery import Package
from core.i18n import I18n
from core.updater import Updater, is_due
from main import App, Command

TODAY = datetime.date(2026, 12, 29)


@pytest.mark.parametrize(
    "last,due",
    [("2026-12-29", False), ("2026-12-23", False), ("2026-12-22", True), ("2027-05-01", True), ("x", True)],
)
def test_is_due(last, due):
    assert is_due({"last": last, "interval_days": 7}, TODAY) is due


@pytest.fixture
def machine(monkeypatch, tmp_path):
    """nmap comes from apt, ffuf from go, wafw00f from pipx; nothing else is installed."""

    class Machine:
        versions = {"nmap": "7.95", "wpscan": "3.8"}
        calls: list = []
        fail = ""
        paths = {
            "nmap": "/usr/bin/nmap",
            "ffuf": str(tmp_path / "go" / "bin" / "ffuf"),
            "wafw00f": str(tmp_path / ".local" / "bin" / "wafw00f"),
            "sudo": "/usr/bin/sudo",
        }

        def run(self, argv):
            self.calls.append(argv)
            if self.fail and self.fail in argv:
                return 1
            if "--only-upgrade" in argv:
                self.versions["nmap"] = "7.96"
            return 0

    fake = Machine()
    fake.versions, fake.calls, fake.paths = dict(fake.versions), [], dict(fake.paths)
    for module in (installer, updater):
        monkeypatch.setattr(module, "find_program", fake.paths.get)
    monkeypatch.setattr(updater, "run_attached", fake.run)
    monkeypatch.setattr(
        updater,
        "installed_packages",
        lambda: {name: Package(version, "") for name, version in fake.versions.items()},
    )
    monkeypatch.setattr(updater.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(installer.os, "geteuid", lambda: 1000, raising=False)
    return fake


def run_update(*found):
    console = Console(file=io.StringIO(), width=100)
    return Updater(console, I18n()).update(found), console.file.getvalue()


def test_each_tool_is_updated_the_way_it_was_installed(machine):
    ok, shown = run_update()
    assert ok and "nmap: 7.95 → 7.96" in shown
    update, upgrade, go, pipx = machine.calls
    assert update == ["sudo", "apt-get", "update"]
    assert upgrade[0] == "sudo" and upgrade[-3:] == ["--only-upgrade", "-y", "nmap"]
    assert go[:2] == ["go", "install"] and pipx == ["pipx", "upgrade", "wafw00f"]


def test_discovered_packages_are_updated_too(machine):
    assert run_update("wpscan", "nmap", "not-installed")[0]
    assert machine.calls[1][-2:] == ["nmap", "wpscan"]


def test_a_program_unknown_to_dpkg_is_left_alone(machine):
    del machine.versions["nmap"]
    assert run_update()[0]
    assert [call[0] for call in machine.calls] == ["go", "pipx"]


@pytest.mark.parametrize("step", ["update", "--only-upgrade", "go", "pipx"])
def test_a_failed_step_is_reported_but_the_others_run(machine, step):
    machine.fail = step
    ok, shown = run_update()
    assert not ok and "did not finish" in shown
    assert machine.calls[-1][0] == "pipx"


def test_nothing_installed(machine):
    machine.paths.clear()
    ok, shown = run_update()
    assert ok and machine.calls == [] and "wyl install" in shown


@pytest.fixture
def app(tmp_path, monkeypatch):
    app = App(Config(tmp_path / "config.json"), Console(file=io.StringIO(), width=100))
    app.runs, app.outcome = 0, True

    def update(found):
        app.runs += 1
        if isinstance(app.outcome, BaseException):
            raise app.outcome
        return app.outcome

    monkeypatch.setattr(app.updater, "update", update)
    monkeypatch.setattr(main, "find_program", lambda name: name)
    return app


def test_auto_update_waits_a_week_after_first_start(app):
    today = datetime.date.today()
    app.auto_update()
    assert app.runs == 0 and Config(app.config.path).update["last"] == today.isoformat()
    app.config.update["last"] = (today - datetime.timedelta(days=8)).isoformat()
    app.auto_update()
    app.auto_update()
    assert app.runs == 1


@pytest.mark.parametrize("outcome,runs", [(False, 2), (KeyboardInterrupt(), 1)])
def test_auto_update_retries_failures_but_not_skips(app, outcome, runs):
    app.config.update["last"] = "2020-01-01"
    app.outcome = outcome
    app.auto_update()
    app.auto_update()
    assert app.runs == runs


def test_auto_update_can_be_turned_off(app):
    app.dispatch(Command("update", "auto off"))
    app.config.update["last"] = "2020-01-01"
    app.auto_update()
    assert app.runs == 0 and Config(app.config.path).update["auto"] is False
    app.dispatch(Command("update", ""))
    assert app.runs == 1


@pytest.fixture
def checkout(machine, monkeypatch, tmp_path):
    (tmp_path / ".git").mkdir()
    machine.paths["git"] = "/usr/bin/git"
    monkeypatch.setattr(updater, "ROOT", tmp_path)

    def build(*revisions):
        replies = iter(revisions)
        monkeypatch.setattr(Updater, "_revision", staticmethod(lambda: next(replies)))
        return Updater(Console(file=io.StringIO()), I18n())

    return build


def programs(machine):
    return [argv[0] for argv in machine.calls]


def test_wyl_updates_itself(checkout, machine):
    assert checkout("a", "b").update_wyl() is True
    assert programs(machine) == ["git", "bash"] and "--ff-only" in machine.calls[0]


def test_wyl_is_current(checkout, machine):
    assert checkout("a", "a").update_wyl() is False
    assert programs(machine) == ["git"]


@pytest.mark.parametrize("fail", ["pull", "bash"])
def test_failed_update_of_wyl_is_no_success(checkout, machine, fail):
    machine.fail = fail
    assert checkout("a", "b").update_wyl() is None


def test_copy_without_git_is_left_alone(checkout, machine, tmp_path):
    (tmp_path / ".git").rmdir()
    assert checkout().update_wyl() is None and machine.calls == []
