"""Checks the certificate and the protocol versions of a TLS server."""

from __future__ import annotations

import socket
import ssl
import time
import warnings
from concurrent.futures import ThreadPoolExecutor

from core.executor import strip_control
from core.toolkit import Context, OwnTool, ToolError

TIMEOUT = 5.0
EXPIRY_WARNING_DAYS = 21
VERSIONS = [
    ("TLS 1.0", ssl.TLSVersion.TLSv1, False),
    ("TLS 1.1", ssl.TLSVersion.TLSv1_1, False),
    ("TLS 1.2", ssl.TLSVersion.TLSv1_2, True),
    ("TLS 1.3", ssl.TLSVersion.TLSv1_3, True),
]


def handshake(host: str, port: int, context: ssl.SSLContext) -> dict:
    with socket.create_connection((host, port), timeout=TIMEOUT) as sock:
        with context.wrap_socket(sock, server_hostname=host) as tls:
            return tls.getpeercert() or {}


def context_for(version: ssl.TLSVersion) -> ssl.SSLContext:
    """A context that speaks exactly one protocol version and accepts any certificate."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)  # Old versions are the point here.
        # Without this, OpenSSL itself refuses old versions and hides a weak server.
        context.set_ciphers("DEFAULT:@SECLEVEL=0")
        context.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
        context.maximum_version = version
        context.minimum_version = version
    return context


def accepts(host: str, port: int, context: ssl.SSLContext) -> bool | None:
    """Whether the server takes this version, or None if it gave no clear answer."""
    for _ in range(2):  # One lost packet should not decide the result.
        try:
            handshake(host, port, context)
            return True
        except (ssl.SSLError, ConnectionResetError, ConnectionAbortedError):
            return False
        except OSError:  # Timeouts above all: silence is not a refusal.
            continue
    return None


def parse_target(text: str) -> tuple[str, int]:
    text = text.removeprefix("https://").split("/")[0]
    host, colon, port = text.partition(":")
    if not host or (colon and not (port.isdecimal() and 1 <= int(port) <= 65535)):
        raise ToolError("tool.usage", usage=f"wyl tool tls {TOOL.usage}")
    return host, int(port) if colon else 443


def run(ctx: Context, args: list[str]) -> None:
    if len(args) != 1:
        raise ToolError("tool.usage", usage=f"wyl tool tls {TOOL.usage}")
    host, port = parse_target(args[0])
    table = ctx.table(ctx.t("tool.verdict"), ctx.t("tool.check"), ctx.t("tool.detail"))
    with ctx.console.status(f"{host}:{port}"):
        try:
            certificate = handshake(host, port, ssl.create_default_context())
        except ssl.SSLCertVerificationError as exc:
            detail = ctx.literal(strip_control(exc.verify_message))
            table.add_row(ctx.mark(False), ctx.t("tool.tls.certificate"), detail)
        except ssl.SSLError as exc:
            # Might be an old protocol only; the version checks below will tell.
            detail = ctx.literal(exc.reason or str(exc))
            table.add_row(ctx.mark(False), ctx.t("tool.tls.handshake"), detail)
        except (OSError, UnicodeError) as exc:
            raise ToolError("tool.unreachable", host=f"{host}:{port}", detail=exc) from exc
        else:
            issuer = dict(pair[0] for pair in certificate["issuer"])
            name = issuer.get("organizationName") or issuer.get("commonName", "?")
            days = int((ssl.cert_time_to_seconds(certificate["notAfter"]) - time.time()) // 86400)
            table.add_row(
                ctx.mark(True), ctx.t("tool.tls.certificate"), ctx.literal(strip_control(name))
            )
            table.add_row(
                ctx.mark(days >= EXPIRY_WARNING_DAYS),
                ctx.t("tool.tls.expiry"),
                ctx.t("tool.tls.days", days=days),
            )
        contexts = [context_for(version) for _, version, _ in VERSIONS]
        with ThreadPoolExecutor(len(contexts)) as pool:
            results = list(pool.map(lambda context: accepts(host, port, context), contexts))
        for (label, _, modern), offered in zip(VERSIONS, results):
            # A server without TLS 1.2 or 1.3 is worth knowing about, but either one is enough.
            if offered is None:
                verdict, key = None, "tool.tls.no_answer"
            elif offered:
                verdict, key = modern, "tool.tls.offered"
            else:
                verdict, key = (None if modern else True), "tool.tls.refused"
            table.add_row(ctx.mark(verdict), label, ctx.t(key))
    ctx.console.print(f"{host}:{port}", markup=False)
    ctx.console.print(table)


TOOL = OwnTool("tls", "<host[:port]>", "Check a TLS certificate and protocol versions", run)
