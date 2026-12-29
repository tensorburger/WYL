import sys
import time

import pytest

from core import helptext
from core.helptext import options_of, read_help, shorten, undocumented

NMAP = """\
Usage: nmap [Scan Type(s)] [Options] {target specification}
  -sL: List Scan
  -sS/sT/sA/sW/sM: TCP SYN/Connect()/ACK/Window/Maimon scans
  -sC: equivalent to --script=default
  -sV: Probe open ports
  -p <port ranges>: Only scan specified ports
  -T<0-5>: Set timing template
  -Pn: Treat all hosts as online
  --[no-]color: colours
  -v: Increase verbosity level (use -vv or more for greater effect)
"""


@pytest.mark.parametrize(
    "command,unknown",
    [
        ("-sV -p80 -T4 -Pn -vv 10.0.0.1", []),
        ("-sCV -p- 10.0.0.1", []),
        ("--script=default --no-color --color x", []),
        ("--aggressive -Z x", ["--aggressive", "-Z"]),
        ("--scrip x", ["--scrip"]),
        ("-- --not-an-option", []),
        ("-1 -", []),
    ],
)
def test_undocumented(command, unknown):
    assert undocumented(command.split(), NMAP) == unknown


def test_go_style_options():
    assert undocumented(["--silent", "-silent"], "Flags:\n  -silent  quiet") == []


def test_options_of():
    assert options_of(["dir", "-u", "http://x", "--x=1", "-"]) == ["-u", "--x"]


def test_shorten_keeps_lines_about_used_options():
    text = "Usage\n" + "filler\n" * 2000 + "  -z NUM  the wanted one\n     more\n" + "filler\n" * 50
    short = shorten(text, ["-z", "3"], 1000)
    assert len(short) < 1100 and "the wanted one\n     more" in short
    assert shorten("short", ["-z"], 1000) == "short"


@pytest.fixture
def programs(monkeypatch):
    """Maps command lines to outputs and records what would have been started."""

    class Programs(dict):
        started: list = []

        def capture(self, argv):
            self.started.append(" ".join(argv))
            return self.get(" ".join(argv), "")

    fake = Programs()
    fake.started = []
    monkeypatch.setattr(helptext, "_capture", fake.capture)
    return fake


def test_unknown_program_is_never_started(programs):
    programs["man -- curl"] = NMAP
    assert read_help("curl", [], {"nmap": "-h"}) == NMAP.strip()
    assert read_help("reboot", [], {}) == ""
    assert programs.started == ["man -- curl", "man -- reboot"]


def test_order_of_sources(programs):
    programs["nmap -h"] = programs["a --help"] = NMAP
    programs["a -x"] = "error: unknown option"
    assert read_help("nmap", [], {"nmap": "-h"})
    assert programs.started == ["nmap -h"]
    programs.started.clear()
    assert read_help("a", [], {"a": None})
    assert programs.started == ["man -- a", "a --help"]


def test_subcommand_help_only_if_listed(programs):
    programs["gobuster -h"] = "COMMANDS:\n   dir   Directories\n   dns   DNS\n  -a -b --help"
    programs["gobuster dir --help"] = "  --url, -u  target\n  --wordlist, -w  list"
    known = {"gobuster": "-h"}
    assert "--wordlist" in read_help("gobuster", ["dir", "-u", "x"], known)
    programs.started.clear()
    read_help("gobuster", ["localhost"], known)
    assert programs.started == ["gobuster -h"]


def python(code):
    return [sys.executable, "-c", code]


def test_capture_isolates_the_program(monkeypatch):
    monkeypatch.setenv("DISPLAY", ":0")
    code = (
        "import os, sys; print('IN', repr(sys.stdin.read()), 'DISPLAY' in os.environ,"
        " len(os.listdir('.'))); print('\\x1b[1mERR\\x1b[0m B\\bBold', file=sys.stderr)"
    )
    shown = helptext._capture(python(code))
    assert "IN '' False 0" in shown and "ERR Bold" in shown
    assert helptext._capture(["wyl-no-such-program"]) == ""


@pytest.mark.parametrize("code", ["import time; time.sleep(60)", "while True: print('x' * 999)"])
def test_capture_ends_programs_that_do_not_stop(monkeypatch, code):
    monkeypatch.setattr(helptext, "TIMEOUT", 1.0)
    start = time.monotonic()
    assert len(helptext._capture(python(code))) <= helptext.MAX_BYTES
    assert time.monotonic() - start < 10
