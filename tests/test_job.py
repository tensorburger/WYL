import shlex
import sys
import threading
import time

import pytest

from core import job as job_module
from core.job import Job


def python(code):
    return f"{shlex.quote(sys.executable.replace(chr(92), '/'))} -c {shlex.quote(code)}"


@pytest.fixture(autouse=True)
def short_grace(monkeypatch):
    monkeypatch.setattr(job_module, "GRACE_SECONDS", 0.5)
    monkeypatch.setattr(job_module, "KILL_SECONDS", 0.5)


def wait_for(condition):
    end = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


def test_result_and_no_input():
    code = "import sys; print(repr(sys.stdin.read())); print('e', file=sys.stderr); sys.exit(4)"
    result = Job(python(code), 1000, 30).run()
    assert result.exit_code == 4 and not result.interrupted
    assert sorted(result.output.split()) == ["''", "e"]


def test_output_is_readable_while_running_and_stop_ends_it():
    job = Job(python("import time; print('first', flush=True); time.sleep(8)"), 1000, 60)
    results = []
    thread = threading.Thread(target=lambda: results.append(job.run()))
    thread.start()
    wait_for(lambda: "first" in job.output())
    job.stop()
    job.stop()
    thread.join(5)
    assert results and results[0].interrupted and "first" in results[0].output


@pytest.mark.skipif(sys.platform == "win32", reason="Windows ends the process at once")
def test_stubborn_program_is_killed_with_its_children():
    job = Job("trap '' INT; (trap '' INT; sleep 60) | cat", 1000, 1)
    start = time.monotonic()
    result = job.run()
    assert job.timed_out and result.interrupted and time.monotonic() - start < 10


def test_timeout():
    job = Job(python("import time; time.sleep(8)"), 1000, 1)
    assert job.run().interrupted and job.timed_out


def test_missing_program():
    with pytest.raises(OSError):
        Job("wyl-no-such-program", 1000, 5).run()
