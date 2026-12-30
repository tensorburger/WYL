import threading
import time

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

import wyl_app
from core.agent import Stopped
from core.ai_bridge import BridgeError
from core.config import Config
from core.discovery import FoundTool
from core.screen import Item, Log, Page, cut, draw
from core.setup import Action
from wyl_app import WylApp


def wait_for(condition):
    end = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


class FakeAgent:
    """Asks one question, wants one approval, then reports."""

    def __init__(self, ui, scope):
        self.ui, self.scope, self.job, self.task, self.steps, self.unasked = ui, scope, None, "", [], None
        self.tasks, self.questions, self.log, self.actions = [], [], [], []

    def run(self, task, stop):
        self.task = task
        self.tasks.append(task)
        self.log.append(self.ui.ask("Which address?"))
        self.log.append(self.ui.approve(default=False))
        self.ui.report("all done")

    def run_action(self, title, command, trusted, stop):
        self.actions.append((command, trusted))

    def chat(self, text, question=True):
        self.questions.append(text)
        return None if not question and text.startswith("scan") else "because"

    def as_markdown(self):
        return "# saved"


TOOLS = [
    FoundTool("nmap", "The Network Mapper", ["nmap"], {"info"}, "nmap"),
    FoundTool("dnsmap", "DNS brute forcing", ["dnsmap"], {"info"}, "dnsmap"),
    FoundTool("aircrack-ng", "Wi-Fi suite", ["aircrack-ng", "airmon-ng"], {"wireless"}, "aircrack-ng"),
]


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(wyl_app, "discover", lambda: TOOLS)
    monkeypatch.setattr(wyl_app, "REPORT_DIR", tmp_path / "reports")
    monkeypatch.setattr(wyl_app, "GUARD_SECONDS", 0)
    monkeypatch.setattr(wyl_app, "local_addresses", lambda: [("eth0", "192.168.1.7/24")])
    config = Config(tmp_path / "config.json")
    config.data["setup_done"] = True
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        app = WylApp(config, lambda line: app.lines.append(line))
        app.pipe, app.lines = pipe, []
        app.agent = FakeAgent(app, app.agent.scope)
        monkeypatch.setattr(app.bridge, "find_model", lambda: "qwen-test")
        app.tools, app.scanning = TOOLS, False
        app.pages = [app._home()]
        yield app
        app.stop_work()


def shown(app):
    lines = [line for entry in app.log._entries for line in draw(entry, 200)]
    return "\n".join("".join(part[1] for part in line) for line in lines)


def labels(app):
    return [item.label for item in app.page().items]


def choose(app, label):
    page = app.page()
    page.index = next(i for i, item in enumerate(page.items) if item.label.startswith(label))
    app.enter()


def type_text(app, text):
    app.input.text = text


def waiting(app, kind):
    wait_for(lambda: app.pending is not None and app.pending.kind == kind)


# --- conversation ---------------------------------------------------------


def test_whole_conversation_with_questions_in_between(app):
    app.handle("scan my server")
    waiting(app, "question")
    app.handle("which one do you mean?")  # A question back does not count as the answer.
    app.handle("? and why")
    wait_for(lambda: len(app.agent.questions) == 2)
    assert app.pending is not None
    app.handle("10.0.0.1")
    waiting(app, "approval")
    app.handle("what does this command do")
    wait_for(lambda: len(app.agent.questions) == 3)
    app.handle("y")
    wait_for(lambda: not app.busy)
    assert app.agent.log == ["10.0.0.1", True]
    wait_for(lambda: shown(app).count("because") == 3)
    assert "all done" in shown(app)


def test_enter_means_unknown_and_no(app):
    app.handle("task")
    waiting(app, "question")
    app.enter()
    waiting(app, "approval")
    app.enter()
    wait_for(lambda: not app.busy)
    assert app.agent.log == ["", False]


def test_answers_can_be_picked(app):
    app.handle("task")
    waiting(app, "question")
    choose(app, "My network")
    waiting(app, "approval")
    choose(app, "What does")
    wait_for(lambda: len(app.agent.questions) == 1)
    assert app.pending is not None
    choose(app, "Yes")
    wait_for(lambda: not app.busy)
    assert app.agent.log == ["192.168.1.0/24", True]


def test_enter_pressed_too_early_does_not_approve(app, monkeypatch):
    monkeypatch.setattr(wyl_app, "GUARD_SECONDS", 60)
    monkeypatch.setattr(app.agent, "run", lambda task, stop: app.approve(default=True))
    app.handle("task")
    waiting(app, "approval")
    app.enter()
    assert not app.pending.done.is_set()


def test_escape_declines_an_approval_and_cancels_a_question(app, monkeypatch):
    monkeypatch.setattr(app.agent, "run", lambda task, stop: app.agent.log.append(app.approve(True)))
    app.handle("task")
    waiting(app, "approval")
    app.escape()
    wait_for(lambda: not app.busy)
    assert app.agent.log == [False]
    monkeypatch.setattr(app.agent, "run", lambda task, stop: app.ask("Which?"))
    app.handle("task")
    waiting(app, "question")
    app.escape()
    wait_for(lambda: not app.busy)
    assert "Stopped" in shown(app)


def test_path_can_be_an_answer(app):
    app.handle("task")
    waiting(app, "question")
    type_text(app, "/home/kali/list.txt")
    app.enter()
    waiting(app, "approval")
    assert app.agent.log == ["/home/kali/list.txt"]


def test_stop_and_queued_task(app, monkeypatch):
    release = threading.Event()

    def slow(task, stop):
        app.agent.tasks.append(task)
        if task == "first":
            release.wait(10)  # Like a request to the model that cannot be cancelled.
            raise Stopped

    monkeypatch.setattr(app.agent, "run", slow)
    app.handle("first")
    wait_for(lambda: app.agent.tasks == ["first"])
    app.handle("/stop")
    app.handle("second")
    release.set()
    wait_for(lambda: not app.busy)
    assert app.agent.tasks == ["first", "second"] and "Stopped" in shown(app)


@pytest.mark.parametrize(
    "error,text", [(BridgeError("ai.error_timeout", seconds=5), "5 seconds"), (KeyError("[x]"), "KeyError")]
)
def test_errors_end_the_task_not_the_app(app, monkeypatch, error, text):
    def fail(task, stop):
        raise error

    monkeypatch.setattr(app.agent, "run", fail)
    app.handle("task")
    wait_for(lambda: not app.busy)
    assert text in shown(app)


def test_busy_text_is_a_question_and_idle_text_a_task(app, monkeypatch):
    app.handle("? just asking")
    wait_for(lambda: app.agent.questions == ["just asking"])
    assert app.agent.tasks == [] and not app.busy
    monkeypatch.setattr(app.agent, "run", lambda task, stop: stop.wait(10))
    app.handle("task")
    app.handle("how long will it take")
    wait_for(lambda: app.agent.questions[-1] == "how long will it take")
    app.start_action(Action("x", "nmap 10.0.0.1"))
    assert "still working" in shown(app) and app.agent.actions == []


def test_plain_yes_approves(app, monkeypatch):
    app.i18n.set_language("tr")
    monkeypatch.setattr(app.agent, "run", lambda task, stop: app.agent.log.append(app.approve(False)))
    for text in ("yap diyorum", "yapma"):
        app.handle("task")
        waiting(app, "approval")
        app.handle(text)
        wait_for(lambda: not app.busy)
    assert app.agent.log == [True, False] and app.agent.questions == []


@pytest.mark.parametrize("asking", [True, False])
def test_new_instruction_is_done_at_once(app, monkeypatch, asking):
    def run(task, stop):
        app.agent.tasks.append(task)
        if task == "first":
            app.approve(True) if asking else stop.wait(10)
            if stop.is_set():
                raise Stopped

    monkeypatch.setattr(app.agent, "run", run)
    app.handle("first")
    wait_for(lambda: app.agent.tasks == ["first"] and (app.pending or not asking))
    app.handle("why is that")
    wait_for(lambda: "because" in shown(app))
    assert app.busy  # A question does not disturb the work.
    app.handle("scan port 80 instead")
    wait_for(lambda: app.agent.tasks == ["first", "scan port 80 instead"])
    wait_for(lambda: not app.busy)


def test_do_it_while_it_is_being_done(app, monkeypatch):
    monkeypatch.setattr(app.agent, "run", lambda task, stop: stop.wait(10))
    app.handle("task")
    app.progress("Reading the help")
    app.handle("do it")
    assert "Already on it: Reading the help" in shown(app) and app.agent.questions == [] and app.busy


# --- tools ----------------------------------------------------------------


def test_picking_a_tool_and_letting_wyl_fill_it_in(app):
    choose(app, "All tools")
    choose(app, "nmap")
    assert "$ nmap -sV ‹device›" == app.page().items[2].detail()
    choose(app, "Find out what runs")
    waiting(app, "question")
    type_text(app, "10.0.0.0/24")  # Not one device
    app.enter()
    wait_for(lambda: "does not fit" in shown(app))
    waiting(app, "question")
    type_text(app, "10.0.0.5")
    app.enter()
    wait_for(lambda: not app.busy)
    assert app.agent.actions == [("nmap -sV 10.0.0.5", True)]
    assert app.target == "10.0.0.5" and app.agent.scope.covers("10.0.0.5")
    choose(app, "Find open ports")  # The target is known now.
    wait_for(lambda: not app.busy)
    assert app.agent.actions[1] == ("nmap -F 10.0.0.5", True)


def test_found_devices_become_targets(app, monkeypatch):
    class DoneJob:
        timed_out = False

        def output(self):
            return "scan report for tv.lan (192.168.1.23)\nup 192.168.1.40\n192.168.1.255\n6.6.6.6"

    monkeypatch.setattr(app.agent, "run_action", lambda *args: app.finished_command(DoneJob(), 0))
    choose(app, "Find the devices")
    waiting(app, "question")
    choose(app, "My network")
    wait_for(lambda: not app.busy)
    assert labels(app) == ["My network (eth0)", "192.168.1.23", "192.168.1.40", "This computer"]
    choose(app, "192.168.1.23")
    assert app.target == "192.168.1.23"


@pytest.mark.parametrize("answer", ["-rf", "/no/such/file"])
def test_file_must_exist(app, tmp_path, answer):
    file = tmp_path / "my hashes.txt"
    file.write_text("x")
    app.start_action(Action("x", "john --show {file}", trusted=True))
    waiting(app, "question")
    first = app.pending
    app.handle(answer) if not answer.startswith("/") else first.done.set()
    wait_for(lambda: app.pending is not None and app.pending is not first)
    app._answer(app.pending, str(file))
    wait_for(lambda: not app.busy)
    assert app.agent.actions[0][0].endswith("my hashes.txt'")


def test_ai_sets_up_an_unknown_tool(app, monkeypatch):
    monkeypatch.setattr(app.checker, "help_for", lambda program, args: "help")
    replies = iter([BridgeError("ai.error_timeout", seconds=5), [Action("Map it", "dnsmap {domain}")]])

    def prepare(*args):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(app.setup, "prepare", prepare)
    type_text(app, "dnsm")
    assert labels(app) == ["dnsmap"]
    app.enter()
    wait_for(lambda: labels(app)[0].startswith("Could not"))
    app.enter()
    wait_for(lambda: labels(app)[0] == "Map it")
    app.set_target("site.lab")
    app.enter()
    wait_for(lambda: app.agent.actions == [("dnsmap site.lab", False)])


def test_suite_lists_its_programs(app, monkeypatch):
    monkeypatch.setattr(app.checker, "help_for", lambda program, args: "")
    type_text(app, "airmon")
    app.enter()
    choose(app, "All programs")
    assert labels(app) == ["aircrack-ng", "airmon-ng"]
    app.escape()
    app.escape()
    assert app.page() is app.pages[0]


def test_own_tools_and_add_ons(app):
    app.own_tools["mine"] = type(app.own_tools["audit"])("mine", "<x>", "My tool", print)
    app.pages = [app._home()]
    choose(app, "WYL's own")
    choose(app, "wyl mine")
    app.enter()
    waiting(app, "question")
    app.handle("a 'b c'")
    wait_for(lambda: not app.busy)
    assert app.agent.actions == [("wyl tool mine a 'b c'", False)]


# --- input ----------------------------------------------------------------


def test_sentence_goes_to_wyl_and_word_to_the_list(app):
    type_text(app, "nmap")
    assert labels(app)[0] == "nmap"
    type_text(app, "nmap is what")
    assert app.page() is app.pages[0]
    app.enter()
    waiting(app, "question")
    assert app.agent.tasks == ["nmap is what"] and app.input.text == ""


def test_commands(app, tmp_path):
    for line in ("/help", "/status", "/output", "/skip", "/stop", "/save", "/nonsense", "/host x"):
        app.handle(line)
    app.handle("/auto on")
    assert app.agent.unasked is True
    app.handle("/auto")
    assert app.agent.unasked is False
    app.agent.task = "t"
    app.handle("/save")
    assert next((tmp_path / "reports").glob("*.md")).read_text() == "# saved"
    app.handle("/target 10.0.0.9")
    app.handle("/host 10.0.0.9:11434")
    app.handle("/language turkish")
    saved = Config(app.config.path)
    assert (saved.llm["host"], saved.llm["port"], saved.language) == ("10.0.0.9", 11434, "tr")
    assert app.target == "10.0.0.9" and labels(app)[0] == "Ağımdaki cihazları bul"
    assert "Unknown command: /nonsense" in shown(app)


def test_slash_lists_commands(app):
    type_text(app, "/s")
    assert labels(app) == ["/skip", "/stop", "/status", "/save"]
    type_text(app, "/host")
    app.enter()
    assert app.input.text == "/host "


def test_first_start_asks_for_the_language(app, monkeypatch):
    monkeypatch.setenv("LANG", "tr_TR.UTF-8")
    app.config.data["setup_done"] = False
    app = WylApp(app.config)
    assert app.page().selected.label == "Türkçe"
    app.enter()
    saved = Config(app.config.path)
    assert saved.language == "tr" and saved.data["setup_done"] is True and len(app.pages) == 1


def test_ctrl_c_ends_the_smallest_thing(app):
    class FakeJob:
        stopped = 0

        def stop(self):
            self.stopped += 1

    app.agent.job = FakeJob()
    app.interrupt()
    assert app.agent.job.stopped == 1
    app.agent.job = None
    type_text(app, "half a sent")
    app.interrupt()
    assert app.input.text == ""


def test_wyl_is_not_replaced_while_it_works(app, monkeypatch):
    lines = []
    monkeypatch.setattr(app, "_run_shell", lines.append)
    monkeypatch.setattr(app.agent, "run", lambda task, stop: stop.wait(10))
    app.handle("task")
    app.handle("/update wyl")
    app.escape()
    choose(app, "Update WYL")
    assert lines == [] and shown(app).count("still working") == 2
    app.stop_work()
    wait_for(lambda: not app.busy)
    app.handle("wyl update wyl")
    app.handle("/update")
    assert lines == ["update wyl", "update"]


# --- screen ---------------------------------------------------------------


def test_real_screen(app, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda text: "")
    order = []

    def type_keys():
        wait_for(lambda: app.model)
        app.pipe.send_text("scan it\r")
        waiting(app, "question")
        app.pipe.send_text("10.0.0.1\r")
        waiting(app, "approval")
        app.pipe.send_text("y\r")
        wait_for(lambda: not app.busy)
        app.pipe.send_text("/install\r")  # Leaves the screen and comes back.
        wait_for(lambda: app.lines == ["install"])
        order.append(threading.current_thread())
        time.sleep(0.3)
        app.pipe.send_text("/exit\r")

    typist = threading.Thread(target=type_keys)
    typist.start()
    app.run()
    typist.join()
    assert app.agent.log == ["10.0.0.1", True] and order


def test_root_password_is_asked_on_the_real_terminal(app, monkeypatch):
    calls = []

    class Refused:
        returncode = 1

    monkeypatch.setattr(wyl_app.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(wyl_app.subprocess, "run", lambda *args, **kwargs: Refused)
    monkeypatch.setattr(
        wyl_app.subprocess, "call", lambda argv: calls.append((argv, threading.current_thread())) or 0
    )
    results = []

    def work():
        wait_for(lambda: app.model)
        results.append(app.get_root())
        app.leave()

    worker = threading.Thread(target=work)
    worker.start()
    app.run()
    worker.join()
    assert results == [True] and calls == [(["sudo", "-v"], threading.main_thread())]


def test_log_scrolls_and_follows(app):
    log = Log(lambda: None)
    for number in range(50):
        log.add(f"line {number}")

    def visible_lines():
        content = log.create_content(40, 10)
        return ["".join(p[1] for p in content.get_line(i)).strip() for i in range(content.line_count)]

    assert visible_lines()[-1] == "line 49"
    log.scroll(20)
    assert visible_lines()[-1] == "line 29"
    log.scroll(999)
    assert visible_lines()[0] == "line 0"
    log.add("new")
    assert visible_lines()[-1] == "new"


def test_selection_stays_inside_the_list():
    page = Page("x", [Item("a", print), Item("b", print)])
    page.move(9)
    assert page.selected.label == "b"
    page.items = []
    page.move(1)
    assert page.selected is None


@pytest.mark.parametrize("text,width,expected", [("abc", 3, "abc"), ("abcd", 3, "ab…"), ("日本語", 5, "日本…"), ("a", 0, "")])
def test_cut(text, width, expected):
    assert cut(text, width) == expected
