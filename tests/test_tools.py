import contextlib
import http.server
import io
import shutil
import socket
import ssl
import subprocess
import sys
import threading

import httpx
import pytest
from rich.console import Console

from core.ai_bridge import AIBridge
from core.config import Config
from core.executor import SAFE_OWN_TOOLS
from core.i18n import I18n
from core.toolkit import Context, ToolError, load_tools
from main import App, Command

TOOLS, ERRORS = load_tools()



def run(name, *args):
    console = Console(file=io.StringIO(), width=140)
    TOOLS[name].run(Context(console, I18n()), list(args))
    return console.file.getvalue()


def test_built_in_tools_load_and_are_translated():
    assert ERRORS == {} and set(TOOLS) == SAFE_OWN_TOOLS
    for name in TOOLS:
        assert I18n("tr").t(f"tool.{name}.description") != f"tool.{name}.description"


def test_broken_add_on_is_reported(tmp_path):
    (tmp_path / "broken.py").write_text("1 / 0")
    (tmp_path / "empty.py").write_text("")
    (tmp_path / "_helper.py").write_text("1 / 0")
    (tmp_path / "good.py").write_text(
        "from core.toolkit import OwnTool\n"
        "TOOL = OwnTool('good', '', 'x', lambda ctx, args: ctx.console.print('hi'))\n"
    )
    tools, errors = load_tools(tmp_path)
    assert list(tools) == ["good"] and set(errors) == {"broken.py", "empty.py"}


@pytest.fixture
def app(tmp_path):
    return App(Config(tmp_path / "config.json"), Console(file=io.StringIO(), width=140))


@pytest.mark.parametrize(
    "argument,ok,text",
    [
        ("", True, "wyl tool ports <host>"),
        ("nope", False, "Unknown tool: nope"),
        ("ports", False, "Usage: wyl tool ports"),
        ("ports 127.0.0.1 99999", False, "Invalid port list"),
        ("ports 'unbalanced", False, "Unknown tool"),
    ],
)
def test_tool_command(app, argument, ok, text):
    assert app.dispatch(Command("tool", argument)) is ok
    assert text in app.console.file.getvalue()


def test_crashing_tool_does_not_end_the_session(app, monkeypatch):
    def crash(ctx, args):
        raise RuntimeError("[oops]")

    monkeypatch.setitem(app.tools, "bad", type(TOOLS["ports"])("bad", "", "x", crash))
    assert app.dispatch(Command("tool", "bad")) is False
    assert "RuntimeError: [oops]" in app.console.file.getvalue()


def test_planner_knows_the_tools(app):
    seen = []

    def handler(request):
        seen.append(request.content.decode())
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})

    bridge = AIBridge({**app.config.llm, "model": "m"}, transport=httpx.MockTransport(handler))
    bridge.own_tools = app.bridge.own_tools
    bridge.plan("x", "English")
    assert "wyl tool tls <host[:port]>: Check a TLS certificate" in seen[0]


# --- ports -----------------------------------------------------------------


def test_ports_finds_service_and_banner():
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]

        def serve():
            connection, _ = server.accept()
            with connection:
                connection.sendall(b"SSH-2.0-\x1b[31mtest [bold]\r\nmore")

        threading.Thread(target=serve, daemon=True).start()
        shown = run("ports", "127.0.0.1", str(port))
    assert f"{port}/tcp" in shown and "SSH-2.0-test [bold]" in shown and "1 of 1" in shown


@pytest.mark.parametrize("text", ["", "0", "5-1", "1-", "-5", "a", "1,,2", "65536", "²"])
def test_ports_rejects_bad_lists(text):
    with pytest.raises(ToolError):
        run("ports", "127.0.0.1", text)


# --- headers ---------------------------------------------------------------


def test_headers_against_local_server():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
            self.send_header("Set-Cookie", "sid=topsecret; HttpOnly")
            self.end_headers()

        def log_message(self, *args):
            pass

    with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        shown = run("headers", f"127.0.0.1:{server.server_port}")
        server.shutdown()
    lines = {line.split("│")[2].strip(): line for line in shown.splitlines() if line.count("│") > 3}
    assert "✓" in lines["content-security-policy"] and "✓" in lines["x-frame-options"]
    assert "✗" in lines["referrer-policy"] and "- samesite" in lines["cookie sid"]
    assert "•" in lines["server"]
    assert "topsecret" not in shown and "strict-transport" not in shown


# --- tls -------------------------------------------------------------------


@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")
def test_tls_against_local_server(tmp_path):
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "key.pem",
         "-out", "cert.pem", "-days", "9", "-subj", "/CN=localhost"],
        cwd=tmp_path, check=True, capture_output=True,
    )  # fmt: skip
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / "cert.pem", tmp_path / "key.pem")
    context.maximum_version = ssl.TLSVersion.TLSv1_2
    with socket.create_server(("127.0.0.1", 0)) as server:

        def serve():
            while True:
                try:
                    connection, _ = server.accept()
                except OSError:
                    return
                with connection, contextlib.suppress(OSError):
                    context.wrap_socket(connection, server_side=True).close()

        threading.Thread(target=serve, daemon=True).start()
        shown = run("tls", f"127.0.0.1:{server.getsockname()[1]}")
    lines = {line.split("│")[2].strip(): line for line in shown.splitlines() if line.count("│") > 3}
    assert "✗" in lines["Certificate"]
    assert "not offered" not in lines["TLS 1.2"] and "not offered" in lines["TLS 1.3"]


@pytest.mark.parametrize(
    "error,offered",
    [(None, True), (ssl.SSLError("alert"), False), (ConnectionResetError(), False), (TimeoutError(), None)],
)
def test_tls_silence_is_not_a_refusal(monkeypatch, error, offered):
    tls = TOOLS["tls"].run.__globals__

    def handshake(*args):
        if error:
            raise error

    monkeypatch.setitem(tls, "handshake", handshake)
    assert tls["accepts"]("host", 443, None) is offered


@pytest.mark.parametrize("text", ["", ":443", "host:0", "host:x", "a:1:2"])
def test_tls_rejects_bad_targets(text):
    with pytest.raises(ToolError):
        run("tls", text)


# --- audit -----------------------------------------------------------------

audit = TOOLS["audit"].run.__globals__


def test_audit_accounts(tmp_path):
    (tmp_path / "passwd").write_text("root:x:0:0::/root:/bin/sh\nevil:x:0:0::/:/bin/sh\nbob:x:1000:1::/:\n")
    (tmp_path / "shadow").write_text("root:!:1::\nbob::1::\nevil:$y$x:1::\n")
    uid0, empty = audit["check_accounts"](tmp_path)
    assert uid0 == (False, "tool.audit.uid0", "evil")
    assert empty == (False, "tool.audit.empty_passwords", "bob")


def test_audit_ssh_first_value_wins(tmp_path):
    assert audit["check_ssh"](tmp_path) == []
    drop_in = tmp_path / "ssh" / "sshd_config.d"
    drop_in.mkdir(parents=True)
    (drop_in / "10-local.conf").write_text("PasswordAuthentication no\n")
    (tmp_path / "ssh" / "sshd_config").write_text(
        "Include /etc/ssh/sshd_config.d/*.conf\n#PermitRootLogin no\nPermitRootLogin yes\n"
        "PasswordAuthentication yes\nMatch User bob\n  PermitRootLogin no\n"
    )
    root, password = audit["check_ssh"](tmp_path)
    assert (root[0], root[2]) == (False, "PermitRootLogin yes")
    assert (password[0], password[2]) == (True, "PasswordAuthentication no")


def test_audit_exposed_services():
    output = """\
udp   UNCONN 0 0          0.0.0.0:68        0.0.0.0:*
tcp   LISTEN 0 128      127.0.0.1:631       0.0.0.0:*
tcp   LISTEN 0 128  127.0.0.53%lo:53        0.0.0.0:*
tcp   LISTEN 0 128          [::1]:5432         [::]:*
tcp   LISTEN 0 128           [::]:22           [::]:*
tcp   LISTEN 0 128              *:8080            *:*
"""
    assert audit["exposed_services"](output) == ["22/tcp", "68/udp", "8080/tcp"]
