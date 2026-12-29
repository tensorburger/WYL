"""A command that runs in the background while the user keeps the keyboard."""

from __future__ import annotations

import codecs
import os
import signal
import subprocess
import threading
import time

from core.executor import Capture, Result, command_argv, search_path, strip_control

GRACE_SECONDS = 5.0  # Between asking a command to end and killing it
KILL_SECONDS = 2.0  # How long to wait for the end after that


class Job:
    """Runs one approved command. run() blocks; the other methods may be called from any thread."""

    def __init__(self, command: str, limit: int, timeout: float) -> None:
        self.command = command
        self.started = time.monotonic()
        self.timed_out = False
        self._capture = Capture(limit)
        self._timeout = timeout
        self._stopped = threading.Event()
        self._stopped_at: float | None = None
        self._process: subprocess.Popen | None = None

    def run(self) -> Result:
        """Raises OSError if the program cannot be started."""
        # Same session as ours, so that a root permission given to sudo before counts here,
        # but a process group of its own, so that stop() reaches everything it started.
        options = {"process_group": 0} if os.name == "posix" else {}
        process = subprocess.Popen(
            command_argv(self.command),
            stdin=subprocess.DEVNULL,  # The keyboard belongs to the chat.
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
            env={**os.environ, "PATH": search_path()},
            **options,
        )
        self._process = process
        if self._stopped.is_set():  # stop() was called while the program was starting.
            self._signal(kill=True)
        timer = threading.Timer(self._timeout, self._on_timeout)
        timer.daemon = True
        timer.start()
        # Reading happens in a thread of its own: a descendant that escaped the kill may
        # keep the pipe open, and then the read would never return.
        reader = threading.Thread(target=self._read, args=(process,), daemon=True)
        reader.start()
        while reader.is_alive() and not self._given_up():
            reader.join(0.1)
        timer.cancel()
        try:
            exit_code = process.wait(timeout=1 if self._stopped.is_set() else None)
        except subprocess.TimeoutExpired:
            exit_code = None
        return Result(exit_code, self.output(), self._stopped.is_set())

    def _read(self, process: subprocess.Popen) -> None:
        assert process.stdout is not None
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        with process.stdout as stdout:
            while chunk := stdout.read(4096):
                self._capture.add(decoder.decode(chunk))

    def _given_up(self) -> bool:
        return self._stopped_at is not None and (
            time.monotonic() - self._stopped_at > GRACE_SECONDS + KILL_SECONDS
        )

    def output(self) -> str:
        """What the command has printed so far."""
        return strip_control(self._capture.text())

    def seconds(self) -> int:
        return int(time.monotonic() - self.started)

    def stop(self) -> None:
        """Ask the command to end, as Ctrl+C would; kill it if it does not."""
        if self._stopped.is_set():
            return
        self._stopped.set()
        self._stopped_at = time.monotonic()
        self._signal(kill=False)
        timer = threading.Timer(GRACE_SECONDS, self._signal, kwargs={"kill": True})
        timer.daemon = True
        timer.start()

    def _on_timeout(self) -> None:
        self.timed_out = True
        self.stop()

    def _signal(self, kill: bool) -> None:
        process = self._process
        if process is None or process.poll() is not None:
            return
        if os.name != "posix":
            process.kill()
            return
        number = signal.SIGKILL if kill else signal.SIGINT
        try:
            os.killpg(process.pid, number)
        except ProcessLookupError:
            pass
        except PermissionError:
            # The group runs as root. sudo still remembers the permission given for it,
            # and "-n" makes it fail instead of asking.
            subprocess.run(
                ["sudo", "-n", "kill", f"-{int(number)}", "--", f"-{process.pid}"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
            )
