"""TCP connect scan of one host with banner grabbing. Needs neither root nor nmap."""

from __future__ import annotations

import socket
from concurrent.futures import ThreadPoolExecutor

from core.executor import strip_control
from core.toolkit import Context, OwnTool, ToolError

COMMON_PORTS = [
    21, 22, 23, 25, 53, 80, 81, 88, 110, 111, 135, 139, 143, 161, 389, 443, 445, 465, 514, 515,
    548, 554, 587, 631, 636, 873, 902, 993, 995, 1080, 1433, 1521, 1723, 1883, 2049, 2375, 2376,
    3000, 3128, 3306, 3389, 4444, 5000, 5060, 5432, 5601, 5672, 5900, 5985, 5986, 6379, 6443, 7001,
    8000, 8008, 8080, 8081, 8443, 8888, 9000, 9090, 9100, 9200, 10000, 11211, 27017,
]  # fmt: skip
TIMEOUT = 1.0
WORKERS = 100


def parse_ports(text: str) -> list[int]:
    """Read '22,80,8000-8100'."""
    ports: set[int] = set()
    for part in text.split(","):
        first, dash, last = part.partition("-")
        if not first.isdecimal() or (dash and not last.isdecimal()):
            raise ToolError("tool.ports.bad_ports", text=text)
        low, high = int(first), int(last) if dash else int(first)
        if not 1 <= low <= high <= 65535:
            raise ToolError("tool.ports.bad_ports", text=text)
        ports.update(range(low, high + 1))
    return sorted(ports)


def probe(family: int, address: tuple, port: int) -> str | None:
    """Return the banner ('' if the service stays silent), or None if the port is not open."""
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.settimeout(TIMEOUT)
        try:
            sock.connect((address[0], port, *address[2:]))
        except OSError:
            return None
        try:
            data = sock.recv(200)
        except OSError:
            return ""
    lines = strip_control(data.decode("utf-8", "replace")).strip().splitlines()
    return lines[0] if lines else ""


def service_name(port: int) -> str:
    try:
        return socket.getservbyport(port, "tcp")
    except OSError:
        return "?"


def run(ctx: Context, args: list[str]) -> None:
    if len(args) not in (1, 2):
        raise ToolError("tool.usage", usage=f"wyl tool ports {TOOL.usage}")
    host = args[0]
    ports = parse_ports(args[1]) if len(args) == 2 else COMMON_PORTS
    try:
        family, _, _, _, address = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)[0]
    except (OSError, UnicodeError) as exc:
        raise ToolError("tool.unreachable", host=host, detail=exc) from exc

    pool = ThreadPoolExecutor(WORKERS)
    try:
        with ctx.console.status(ctx.t("tool.ports.scanning", count=len(ports), host=host)):
            results = list(pool.map(lambda port: probe(family, address, port), ports))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    found = [(port, banner) for port, banner in zip(ports, results) if banner is not None]
    ctx.console.print(
        ctx.t("tool.ports.result", host=address[0], open=len(found), count=len(ports)), markup=False
    )
    if found:
        table = ctx.table(ctx.t("tool.ports.port"), ctx.t("tool.ports.service"), "Banner")
        for port, banner in found:
            table.add_row(f"{port}/tcp", service_name(port), ctx.literal(banner))
        ctx.console.print(table)


TOOL = OwnTool("ports", "<host> [22,80,8000-8100]", "Find open TCP ports and read banners", run)
