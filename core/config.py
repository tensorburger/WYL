"""Loading and saving of config.json."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"

DEFAULTS: dict[str, Any] = {
    "language": "en",
    "setup_done": False,  # Whether the user has chosen a language
    "llm": {
        "host": "192.168.56.1",
        "port": 1234,
        "model": "auto",
        "api_key": "",
        "thinking": False,
        "temperature": 0.2,
        "timeout": 300,
        "max_output_chars": 12000,
    },
    "agent": {
        "max_steps": 20,
        "command_minutes": 15,
    },
    "update": {
        "auto": True,
        "interval_days": 7,
        "last": "",
    },
}


class Config:
    def __init__(self, path: Path = CONFIG_PATH) -> None:
        self.path = path
        self.data = copy.deepcopy(DEFAULTS)
        # Set when the file exists but cannot be used; the UI reports it.
        self.load_error: str | None = None
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            self.load_error = str(exc)
            return
        if not isinstance(raw, dict):
            self.load_error = "expected a JSON object"
            return

        bad: list[str] = []
        for key in ("language", "setup_done"):
            if key in raw:
                self._take(raw, self.data, key, "", bad)
        for section in ("llm", "agent", "update"):
            values = raw.get(section, {})
            if not isinstance(values, dict):
                bad.append(section)
                continue
            for key in DEFAULTS[section]:
                if key in values:
                    self._take(values, self.data[section], key, f"{section}.", bad)
        if bad:
            self.load_error = "invalid value: " + ", ".join(bad)

    @staticmethod
    def _take(source: dict, target: dict, key: str, prefix: str, bad: list[str]) -> None:
        """Copy one value if its type matches the default, else keep the default."""
        value, default = source[key], target[key]
        if isinstance(default, (str, bool)):
            valid = isinstance(value, type(default))
        else:
            valid = isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0
            if valid and isinstance(default, int):
                value = int(value)
        if valid:
            target[key] = value
        else:
            bad.append(prefix + key)

    @property
    def language(self) -> str:
        return self.data["language"]

    @property
    def llm(self) -> dict[str, Any]:
        return self.data["llm"]

    @property
    def agent(self) -> dict[str, Any]:
        return self.data["agent"]

    @property
    def update(self) -> dict[str, Any]:
        return self.data["update"]

    def save(self) -> None:
        """Write the config. Raises OSError if the file is not writable."""
        text = json.dumps(self.data, indent=2, ensure_ascii=False) + "\n"
        self.path.write_text(text, encoding="utf-8")
