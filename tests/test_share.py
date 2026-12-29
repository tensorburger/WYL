import io
import json
import tarfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import share
from core.config import Config


def test_bundle_is_complete_and_clean(monkeypatch, tmp_path):
    config = Config(tmp_path / "config.json")
    config.llm["api_key"] = "secret"
    monkeypatch.setattr(share, "Config", lambda path: config)
    data = share.build_bundle("192.168.1.6")
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        members = {m.name: m for m in archive}
        saved = json.load(archive.extractfile("config.json"))
        for name in ("install.sh", "bin/wyl", "bin/wyl-ai"):
            assert members[name].mode == 0o755
            assert b"\r" not in archive.extractfile(name).read()
    assert {"main.py", "wyl_ai.py", "core/agent.py", "tools/ports.py", "locales/tr.json"} <= set(members)
    assert not any(part in name for name in members for part in ("tests", "CLAUDE", "__pycache__", ".."))
    assert saved["llm"]["host"] == "192.168.1.6" and saved["llm"]["api_key"] == ""


@pytest.fixture
def url(monkeypatch):
    monkeypatch.setattr(share.Handler, "log_message", lambda *args: None)
    with ThreadingHTTPServer(("127.0.0.1", 0), share.Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{server.server_port}"
        server.shutdown()


def test_installer_points_back_to_the_address_that_was_used(url):
    script = urllib.request.urlopen(f"{url}/kur").read().decode()
    assert f'base="{url}"' in script and "@BASE@" not in script
    assert urllib.request.urlopen(f"{url}/wyl.tar.gz").read(2) == b"\x1f\x8b"


@pytest.mark.parametrize(
    "path,host,status",
    [("/kur", 'x"; reboot; "', 400), ("/kur", "$(id)", 400), ("/config.json", "a", 404), ("/../share.py", "a", 404)],
)
def test_refuses_everything_else(url, path, host, status):
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(urllib.request.Request(url + path, headers={"Host": host}))
    assert error.value.code == status
