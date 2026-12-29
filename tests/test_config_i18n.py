import json
import string

import pytest

from core.config import DEFAULTS, Config
from core.i18n import LOCALES_DIR, I18n, UnknownLanguage

LOCALES = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in LOCALES_DIR.glob("*.json")}


def _fields(text):
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


@pytest.mark.parametrize("code", LOCALES)
def test_locales_match_english(code):
    english, other = LOCALES["en"], LOCALES[code]
    assert other.keys() == english.keys()
    for key, value in english.items():
        assert type(other[key]) is type(value), key
        if isinstance(value, str):
            assert _fields(other[key]) == _fields(value), key


@pytest.mark.parametrize(
    "name,code",
    [("turkish", "tr"), ("Türkçe", "tr"), ("TR", "tr"), ("İngilizce", "en"), ("german", "de")],
)
def test_language_aliases(name, code):
    assert I18n().resolve(name) == code


def test_unknown_language_keeps_current_one():
    i18n = I18n("tr")
    with pytest.raises(UnknownLanguage):
        i18n.set_language("klingon")
    assert i18n.code == "tr"
    assert I18n("klingon").code == "en"


def test_config_round_trip(tmp_path):
    path = tmp_path / "config.json"
    config = Config(path)
    assert config.language == "en" and config.load_error is None
    config.data["language"] = "tr"
    config.llm["port"] = 11434
    config.save()
    again = Config(path)
    assert (again.language, again.llm["port"]) == ("tr", 11434)
    assert DEFAULTS["llm"]["port"] == 1234


@pytest.mark.parametrize("text", ["{broken", "[]", '{"llm": 3}', '{"llm": {"port": "abc"}}', '{"llm": {"thinking": 1}}'])
def test_bad_config_falls_back_to_defaults(tmp_path, text):
    path = tmp_path / "config.json"
    path.write_text(text, encoding="utf-8")
    config = Config(path)
    assert config.load_error
    assert config.data == DEFAULTS
