"""Translations, loaded from locales/*.json.

Every locale file carries a "_meta" section with its code, native name, English
name and aliases, so adding a language only means adding a file.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

LOCALES_DIR = Path(__file__).resolve().parent.parent / "locales"
FALLBACK = "en"


class UnknownLanguage(ValueError):
    pass


class I18n:
    def __init__(self, language: str = FALLBACK, directory: Path = LOCALES_DIR) -> None:
        self._locales: dict[str, dict[str, Any]] = {}
        for path in sorted(directory.glob("*.json")):
            self._locales[path.stem] = json.loads(path.read_text(encoding="utf-8"))
        if FALLBACK not in self._locales:
            raise RuntimeError(f"missing locale file: {directory / (FALLBACK + '.json')}")
        self.code = FALLBACK
        try:
            self.set_language(language)
        except UnknownLanguage:
            pass  # A stale config value must not prevent startup.

    def resolve(self, name: str) -> str:
        """Map 'turkish', 'Türkçe' or 'tr' to a locale code."""
        wanted = _fold(name)
        for code, locale in self._locales.items():
            meta = locale["_meta"]
            names = [code, meta["name"], meta["english_name"], *meta["aliases"]]
            if wanted in map(_fold, names):
                return code
        raise UnknownLanguage(name)

    def set_language(self, name: str) -> str:
        self.code = self.resolve(name)
        return self.code

    @property
    def name(self) -> str:
        """Native name of the active language."""
        return self._locales[self.code]["_meta"]["name"]

    @property
    def english_name(self) -> str:
        """English name of the active language; used in LLM prompts."""
        return self._locales[self.code]["_meta"]["english_name"]

    def available(self) -> list[str]:
        return [loc["_meta"]["english_name"].lower() for loc in self._locales.values()]

    def t(self, key: str, **values: Any) -> str:
        text = self._lookup(key)
        return text.format(**values) if values else text

    def words(self, key: str) -> list[str]:
        """A list-valued entry, such as the accepted spellings of 'yes'."""
        return self._lookup(key)

    def yes_no(self, answer: str) -> bool | None:
        """Read a yes or no in the active language or English; None if it is neither."""
        answer = answer.strip().lower()
        if answer in ("y", "yes", *self.words("confirm.yes")):
            return True
        if answer in ("n", "no", *self.words("confirm.no")):
            return False
        return None

    def _lookup(self, key: str) -> Any:
        for code in (self.code, FALLBACK):
            if key in self._locales[code]:
                return self._locales[code][key]
        return key


def _fold(text: str) -> str:
    # "İ".lower() yields "i" plus a combining dot; drop it so "İngilizce" matches.
    return text.strip().lower().replace("\u0307", "")
