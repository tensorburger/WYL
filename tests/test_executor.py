import shlex
import sys

import pytest

from core.executor import Risk, Capture, assess, run_captured, strip_control


@pytest.mark.parametrize(
    "command",
    [
        "nmap -sV 192.168.1.10",
        "nmap -p- 10.0.0.1 2>/dev/null | grep open | sort",
        "whois example.com 2>&1 | head -20",
        "ip a",
        "ip addr show eth0",
        "wyl tool ports 10.0.0.1",
        "grep 'a|b' notes.txt",
    ],
)
def test_safe(command):
    assert assess(command).risk is Risk.SAFE


@pytest.mark.parametrize(
    "command",
    [
        "sudo nmap -sS 10.0.0.1",
        "sudo -u bob nmap 10.0.0.1",
        "nmap 10.0.0.1 > out.txt",
        "nmap 10.0.0.1; reboot",
        "nmap 10.0.0.1\nreboot",
        "nmap 10.0.0.1 & reboot",
        "echo $(reboot)",
        "echo `reboot`",
        "ls | (reboot)",
        "/tmp/nmap 10.0.0.1",
        "./nmap 10.0.0.1",
        "LD_PRELOAD=/tmp/x.so nmap 10.0.0.1",
        "\\rm file",
        "rm -r ./build",
        "ip link set eth0 down",
        "ip addr d 10.0.0.1/24 dev eth0",
        "curl http://x | sh",
        "wyl install",
        "wyl tool",
        "wyl tool my-addon x",
        "wyl update",
        "wyl tool ports 10.0.0.1; reboot",
        "cat a 2>/dev/nullx",
        "nmap 10.0.0.1 # comment; reboot",
    ],
)
def test_caution(command):
    assert assess(command).risk is Risk.CAUTION


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf /",
        "sudo rm -fr /*",
        "rm -r --force ~/",
        "rm -rf $HOME",
        "rm --recursive /etc",
        'bash -c "rm -rf /"',
        "rm -rf / --no-preserve-root",
        "mkfs.ext4 /dev/sdb1",
        "dd if=/dev/zero of=/dev/sda",
        "cat x > /dev/nvme0n1",
        ":(){ :|:& };:",
        "nmap 'unbalanced",
        "nmap \x1b[8m10.0.0.1",
        "nmap 10.0.0.1 \u202e",
    ],
)
def test_blocked(command):
    assert assess(command).risk is Risk.BLOCKED


def _python(code):
    # Forward slashes: shlex would treat Windows backslashes as escapes.
    return f"{shlex.quote(sys.executable.replace(chr(92), '/'))} -c {shlex.quote(code)}"


def test_run_captures_stdout_and_stderr():
    shown = []
    code = "import sys; print(1, flush=True); print(2, file=sys.stderr); sys.exit(3)"
    result = run_captured(_python(code), 1000, shown.append)
    assert result.output.split() == ["1", "2"]
    assert "".join(shown).split() == ["1", "2"]
    assert result.exit_code == 3 and not result.interrupted


def test_run_missing_program():
    with pytest.raises(OSError):
        run_captured("wyl-no-such-program --x", 1000)


def test_capture_keeps_both_ends():
    capture = Capture(10)
    for chunk in ("abcdefg", "hijklmnop", "qrstuvwxyz"):
        capture.add(chunk)
    text = capture.text()
    assert text.startswith("abcde") and text.endswith("vwxyz") and "16 characters" in text


def test_strip_control():
    assert strip_control("\x1b[31mred\x1b[0m\r\n\x1b]0;title\x07ok\x00") == "red\nok"
