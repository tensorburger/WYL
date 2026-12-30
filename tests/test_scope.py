import pytest

from core import scope as scope_module
from core.scope import Scope, misuse, own_networks, runs_unasked


@pytest.fixture
def scope():
    scope = Scope()
    scope.learn("192.168.1.10 adresini, 10.0.0.0/24 ağını ve https://example.lab/login sitesini incele")
    return scope


@pytest.mark.parametrize(
    "target,covered",
    [
        ("192.168.1.10", True),
        ("192.168.1.11", False),
        ("192.168.1.0/24", False),
        ("10.0.0.77", True),
        ("10.0.0.5-20", True),
        ("10.0.0.*", True),
        ("10.0.0.0/16", False),
        ("example.lab", True),
        ("EXAMPLE.lab", True),
        ("www.example.lab", False),
        ("example.lab.evil.com", False),
        ("127.0.0.1", True),
    ],
)
def test_scope(scope, target, covered):
    assert scope.covers(target) is covered


@pytest.mark.parametrize(
    "command",
    [
        "ip -brief addr",
        "ss -tuln | grep LISTEN | head -5",
        "nmap -sV 192.168.1.10",
        "nmap -p 1-1000 --open -T4 10.0.0.0/24 2>/dev/null",
        "nmap -sC --script=default,safe 192.168.1.10",
        "whatweb http://example.lab/",
        "gobuster dir -u http://example.lab -w /usr/share/wordlists/dirb/common.txt",
        "dig example.lab",
        "ping -c 3 192.168.1.10",
        "wyl tool ports 192.168.1.10 1-100",
        "wyl tool tls example.lab:443",
        "wyl tool audit",
    ],
)
def test_runs_unasked(scope, command):
    assert runs_unasked(command, scope)


@pytest.mark.parametrize(
    "command",
    [
        # Targets the user did not name
        "nmap 8.8.8.8",
        "nmap 192.168.1.10 8.8.8.8",
        "nmap 192.168.1.10,11",
        "nmap 192.168.1.1/24",
        "nmap -sV",
        "nmap dc01 192.168.1.10",
        "nmap 134744072 -sV",
        "ping -c 1 evil.com",
        "dig secret.evil.com",
        "dig @8.8.8.8 example.lab",
        "whatweb http://example.lab@evil.com/",
        "whatweb --url=http://evil.com",
        "wyl tool ports 8.8.8.8",
        "wyl tool headers http://evil.com/?x=example.lab",
        "nmap -iR 100 192.168.1.10",
        # Options that do more than look
        "nmap -oN /home/x/.bashrc 192.168.1.10",
        "nmap --script=http-shellshock 192.168.1.10",
        "nmap --script vuln 192.168.1.10",
        "nmap -iL /etc/passwd 192.168.1.10",
        "ffuf -input-cmd id -u http://example.lab/FUZZ",
        "nikto -h example.lab -output x",
        # Files, which would be sent to the AI
        "cat /home/x/.ssh/id_rsa",
        "head -5 notes.txt",
        "grep -r password /home",
        "grep key /etc/x",
        # Everything assess() already questions
        "sudo nmap 192.168.1.10",
        "nmap 192.168.1.10 > out.txt",
        "nmap $(id) 192.168.1.10",
        "sqlmap -u http://example.lab",
        "rm -rf /",
        "ping 192.168.1.10 & ls",
        "",
    ],
)
def test_asks(scope, command):
    assert not runs_unasked(command, scope)


def test_own_networks(monkeypatch):
    class Output:
        stdout = (
            "2: eth0    inet 192.168.1.40/24 brd 192.168.1.255 scope global dynamic eth0\\ valid_lft 1sec\n"
            "5: tun0    inet 10.8.0.2/24 scope global tun0\n"
        )

    monkeypatch.setattr(scope_module.subprocess, "run", lambda *args, **options: Output)
    assert own_networks() == "192.168.1.40/24 (eth0), 10.8.0.2/24 (tun0)"

    def missing(*args, **options):
        raise FileNotFoundError

    monkeypatch.setattr(scope_module.subprocess, "run", missing)
    assert own_networks() == "unknown"


@pytest.mark.parametrize(
    "command,wrong",
    [
        ("wyl tool ports 192.168.1.0/24", True),
        ("wyl tool ports 192.168.1.1-50", True),
        ("sudo wyl tool audit 192.168.1.0/24", True),
        ("wyl tool ports 192.168.1.5 1-1024", False),
        ("wyl tool headers https://site.lab/a", False),
        ("wyl tool audit", False),
        ("nmap -sn 192.168.1.0/24", False),
        ("", False),
    ],
)
def test_misuse_of_own_tools(command, wrong):
    assert bool(misuse(command)) is wrong
