import io
import threading
import time

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

import wyl_ai
from core.agent import Stopped
from core.ai_bridge import BridgeError
from core.config import Config
from wyl_ai import ChatApp, Pending


def wait_for(condition):
    end = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


class FakeAgent:
    """Asks one question, wants one approval, then reports."""

    def __init__(self, ui):
        self.ui, self.job, self.task, self.steps, self.unasked = ui, None, "", [], False
        self.tasks, self.questions, self.log = [], [], []

    def run(self, task, stop):
        self.task = task
        self.tasks.append(task)
        self.log.append(self.ui.ask("Which address?"))
        self.log.append(self.ui.approve(default=False))
        self.ui.report("all done")

    def chat(self, question):
        self.questions.append(question)
        return "because"

    def as_markdown(self):
        return "# saved"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(wyl_ai, "discover", lambda: [])
    monkeypatch.setattr(wyl_ai, "REPORT_DIR", tmp_path / "reports")
    app = ChatApp(Config(tmp_path / "config.json"), Console(file=io.StringIO(), width=200))
    app.agent = FakeAgent(app)
    monkeypatch.setattr(app.bridge, "find_model", lambda: "qwen-test")
    yield app
    app.stop_work()


def shown(app):
    return app.console.file.getvalue()


def waiting(app, kind):
    wait_for(lambda: app.pending is not None and app.pending.kind == kind)


def test_whole_conversation_with_questions_in_between(app):
    app.handle("scan my server")
    waiting(app, "approval")  # The one-time consent
    app.handle("")
    waiting(app, "question")
    assert app.agent.unasked is True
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
    app._consent_asked = True
    app.handle("task")
    waiting(app, "question")
    app.handle("")
    waiting(app, "approval")
    app.handle("")
    wait_for(lambda: not app.busy)
    assert app.agent.log == ["", False]


def test_path_can_be_an_answer(app):
    app._consent_asked = True
    app.handle("task")
    waiting(app, "question")
    app.handle("/home/kali/list.txt")
    waiting(app, "approval")
    assert app.agent.log == ["/home/kali/list.txt"]


def test_stop_and_queued_task(app, monkeypatch):
    app._consent_asked = True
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

    app._consent_asked = True
    monkeypatch.setattr(app.agent, "run", fail)
    app.handle("task")
    wait_for(lambda: not app.busy)
    assert text in shown(app)


def test_busy_text_is_a_question_and_idle_text_a_task(app, monkeypatch):
    app._consent_asked = True
    app.handle("? just asking")
    wait_for(lambda: app.agent.questions == ["just asking"])
    assert app.agent.tasks == [] and not app.busy
    monkeypatch.setattr(app.agent, "run", lambda task, stop: stop.wait(10))
    app.handle("task")
    app.handle("how long will it take")
    wait_for(lambda: app.agent.questions[-1] == "how long will it take")


def test_ctrl_c_ends_the_smallest_thing(app):
    class FakeJob:
        stopped = 0

        def stop(self):
            self.stopped += 1

    app.agent.job = FakeJob()
    app.interrupt()
    assert app.agent.job.stopped == 1
    app.agent.job = None
    app.pending = Pending("approval", default=True)
    app.interrupt()
    assert app.pending.done.is_set() and app.pending.approved is False


def test_commands(app, tmp_path):
    for line in ("/help", "/status", "/output", "/skip", "/stop", "/save", "/nonsense", "/host x"):
        assert app.handle(line)
    app.handle("/auto on")
    assert app.agent.unasked and app._consent_asked
    app.agent.task = "t"
    app.handle("/save")
    assert next((tmp_path / "reports").glob("*.md")).read_text() == "# saved"
    app.handle("/host 10.0.0.9:11434")
    app.handle("/language turkish")
    saved = Config(app.config.path)
    assert (saved.llm["host"], saved.llm["port"], saved.language) == ("10.0.0.9", 11434, "tr")
    assert app.handle("/exit") is False
    assert "Unknown command: /nonsense" in shown(app)


def test_real_input_loop(app):
    app._consent_asked = True
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):

        def type_keys():
            pipe.send_text("scan it\r")
            waiting(app, "question")
            pipe.send_text("10.0.0.1\r")
            waiting(app, "approval")
            pipe.send_text("y\r")
            wait_for(lambda: not app.busy)
            pipe.send_text("/exit\r")

        typist = threading.Thread(target=type_keys)
        typist.start()
        app.run()
        typist.join()
    assert app.agent.log == ["10.0.0.1", True]
    assert "qwen-test" in shown(app) and "Goodbye!" in shown(app)
