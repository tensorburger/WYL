"""Hands WYL to a Kali machine on the same network, for a one-line installation.

Run it on Windows; it prints the command to type on Kali. Standard library only.
Nothing but the installer and the program is served, and only to private addresses.
"""

from __future__ import annotations

import http.server
import io
import ipaddress
import json
import locale
import re
import socket
import sys
import tarfile
from pathlib import Path

from core.config import Config
from core.i18n import I18n, UnknownLanguage

ROOT = Path(__file__).resolve().parent
PORT = 8765
FILES = ("main.py", "wyl_app.py", "requirements.txt", "install.sh", "README.md")
FOLDERS = {"core": "*.py", "tools": "*.py", "locales": "*.json", "bin": "*"}
HOST_HEADER = re.compile(r"[A-Za-z0-9.-]{1,253}(?::\d{1,5})?")


def build_bundle(ai_host: str) -> bytes:
    """A tar.gz of the program, set up to use the AI server on this computer."""
    paths = [ROOT / name for name in FILES]
    for folder, pattern in FOLDERS.items():
        paths += sorted(path for path in (ROOT / folder).glob(pattern) if path.is_file())

    config = Config(ROOT / "config.json")
    config.llm["host"] = ai_host
    config.llm["api_key"] = ""  # Never sent over the network.
    config.update["last"] = ""

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for path in paths:
            name = path.relative_to(ROOT).as_posix()
            # Bash does not understand Windows line endings.
            data = path.read_bytes().replace(b"\r\n", b"\n")
            _add(archive, name, data, executable=name == "install.sh" or name.startswith("bin/"))
        _add(archive, "config.json", json.dumps(config.data, indent=2).encode(), executable=False)
    return buffer.getvalue()


def _add(archive: tarfile.TarFile, name: str, data: bytes, executable: bool) -> None:
    entry = tarfile.TarInfo(name)
    entry.size = len(data)
    entry.mode = 0o755 if executable else 0o644
    archive.addfile(entry, io.BytesIO(data))


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        # The address Kali used to get here is also the one that leads to the AI server.
        host = self.headers.get("Host", "")
        if not ipaddress.ip_address(self.client_address[0]).is_private:
            self.send_error(403)
        elif not HOST_HEADER.fullmatch(host):  # It becomes part of a shell script.
            self.send_error(400)
        elif self.path == "/kur":
            script = (ROOT / "get.sh").read_text(encoding="utf-8").replace("@BASE@", f"http://{host}")
            self._send(script.encode(), "text/plain; charset=utf-8")
        elif self.path == "/wyl.tar.gz":
            self._send(build_bundle(host.split(":")[0]), "application/gzip")
        else:
            self.send_error(404)

    def _send(self, data: bytes, kind: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def own_addresses() -> list[str]:
    """Private IPv4 addresses of this computer, the most likely one for a bridged VM first."""
    found = {info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    usable = [
        address
        for address in found
        if ipaddress.ip_address(address).is_private and not address.startswith(("127.", "169.254."))
    ]
    # 192.168.56.x is VirtualBox's own network, which only host-only VMs see.
    return sorted(usable, key=lambda a: (a.startswith("192.168.56."), not a.startswith("192."), a))


def system_language() -> str:
    """'Turkish' on Windows ('Turkish_Türkiye'), 'tr' on Linux ('tr_TR')."""
    locale.setlocale(locale.LC_CTYPE, "")
    return (locale.getlocale(locale.LC_CTYPE)[0] or "").split("_")[0]


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    i18n = I18n()
    try:
        i18n.set_language(system_language())
    except UnknownLanguage:
        pass
    try:
        server = http.server.ThreadingHTTPServer(("", PORT), Handler)
    except OSError as exc:
        sys.exit(i18n.t("share.port_in_use", port=PORT, error=exc))

    # A VM behind VirtualBox's NAT reaches this computer under a fixed address.
    first, *others = [*own_addresses(), "10.0.2.2"]
    print(i18n.t("share.ready"))
    print(f"\n    curl -fsSL http://{first}:{PORT}/kur | bash\n")
    print(i18n.t("share.others"))
    for address in others:
        print(f"    curl -fsSL http://{address}:{PORT}/kur | bash")
    print("\n" + i18n.t("share.firewall"))
    print(i18n.t("share.stop"))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
