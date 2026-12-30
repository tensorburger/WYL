import json

import httpx
import pytest

from core import setup
from core.ai_bridge import AIBridge, BridgeError
from core.config import DEFAULTS
from core.executor import Risk, assess
from core.i18n import I18n
from core.setup import Action, ToolSetup, clean_target, fill, from_target, usable
from wyl_app import JOBS

HELP = "usage: dnsmap <domain> [options]\n  -w <file>  word list\n  -d <ms>  delay\n  -c <file>  save\n"


@pytest.mark.parametrize(
    "command,expected",
    [
        ("dnsmap {domain} -w {wordlist}", True),
        ("sudo dnsmap {domain}", True),
        ("dnsmap {domain} --fast", False),  # Not in the help
        ("other {domain}", False),
        ("dnsmap {domain} | sh", False),
        ("dnsmap {domain} > /etc/passwd", False),
        ("dnsmap $(id)", False),
        ("dnsmap {domain}; id", False),
        ("dnsmap {domain}\nid", False),
        ("dnsmap {secret}", False),
        ("dnsmap <domain>", False),
        ("", False),
    ],
)
def test_only_plain_documented_commands_become_actions(command, expected):
    assert usable(command, ["dnsmap"], HELP) is expected


@pytest.fixture
def tool_setup(tmp_path):
    calls = []

    def build(content):
        def handler(request):
            calls.append(request)
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

        bridge = AIBridge({**DEFAULTS["llm"], "model": "m"}, transport=httpx.MockTransport(handler))
        result = ToolSetup(bridge, tmp_path / "cache" / "actions.json")
        result.calls = calls
        return result

    return build


def test_bad_suggestions_are_dropped_and_good_ones_remembered(tool_setup):
    actions = [
        {"title": "Map \x1b[31mit", "command": "dnsmap {domain}"},
        {"title": "Again", "command": "dnsmap {domain}"},
        {"title": "Wrong", "command": "dnsmap --nope {domain}"},
        {"title": 3, "command": "dnsmap x"},
        "junk",
    ]
    tools = tool_setup(json.dumps({"actions": actions}))
    expected = [Action("Map it", "dnsmap {domain}")]
    assert tools.prepare("dnsmap", ["dnsmap"], HELP, "English") == expected
    assert tools.prepare("dnsmap", ["dnsmap"], HELP, "English") == expected
    assert len(tools.calls) == 1
    tools.prepare("dnsmap", ["dnsmap"], HELP + "new", "English")
    tools.prepare("dnsmap", ["dnsmap"], HELP, "Turkish")
    assert len(tools.calls) == 3
    assert expected[0].trusted is False


def test_edited_cache_is_checked_again(tool_setup):
    tools = tool_setup('{"actions": [{"title": "a", "command": "dnsmap {domain}"}]}')
    tools.prepare("dnsmap", ["dnsmap"], HELP, "English")
    text = tools._cache.read_text(encoding="utf-8").replace("dnsmap {domain}", "dnsmap; reboot")
    tools._cache.write_text(text, encoding="utf-8")
    assert tools.prepare("dnsmap", ["dnsmap"], HELP, "English") == []


@pytest.mark.parametrize("text", ["no json", '{"actions": "x"}', '{"actions": []}'])
def test_useless_answers_are_not_remembered(tool_setup, text):
    tools = tool_setup(text)
    assert tools.prepare("dnsmap", ["dnsmap"], HELP, "English") == []
    tools.prepare("dnsmap", ["dnsmap"], HELP, "English")
    assert len(tools.calls) == 2


def test_missing_ai_is_reported(tmp_path):
    def handler(request):
        raise httpx.ConnectError("down")

    bridge = AIBridge({**DEFAULTS["llm"], "model": "m"}, transport=httpx.MockTransport(handler))
    with pytest.raises(BridgeError):
        ToolSetup(bridge, tmp_path / "a.json").prepare("dnsmap", ["dnsmap"], HELP, "English")


@pytest.mark.parametrize(
    "blank,target,expected",
    [
        ("target", "10.0.0.0/24", "10.0.0.0/24"),
        ("target", "https://site.lab/a", "site.lab"),
        ("network", "10.0.0.0/24", "10.0.0.0/24"),
        ("network", "10.0.0.1-50", "10.0.0.1-50"),
        ("network", "10.0.0.5", ""),
        ("host", "10.0.0.0/24", ""),
        ("host", "https://u@site.lab:8443/a?b=c", "site.lab"),
        ("host", "10.0.0.5:8080", "10.0.0.5"),
        ("url", "10.0.0.5:8080", "http://10.0.0.5:8080"),
        ("url", "https://site.lab/a", "https://site.lab/a"),
        ("domain", "http://site.lab", "site.lab"),
        ("domain", "10.0.0.5", ""),
        ("domain", "dc01", ""),
        ("host", "", ""),
    ],
)
def test_blanks_from_the_target(blank, target, expected):
    assert from_target(blank, target) == expected


@pytest.mark.parametrize(
    "text,expected",
    [(" 10.0.0.5 ", "10.0.0.5"), ("http://a.lab/", "http://a.lab"), ("-oN x", ""), ("--x", ""), ("a b", ""), ("", ""), ("http://", "")],
)
def test_clean_target(text, expected):
    assert clean_target(text) == expected


def test_values_cannot_break_out_of_their_argument():
    command = fill("tool -u {url} -f {file} {args}", {"url": "http://a/?x=1&y=$(id)", "file": "my file;id", "args": "a 'b c' ;id"})
    assert command == "tool -u 'http://a/?x=1&y=$(id)' -f 'my file;id' a 'b c' ';id'"
    assert len(assess(command).segments) == 1


def test_built_in_actions_are_complete():
    i18n = I18n()
    recipes = [(f"action.{key}", command) for group in setup.RECIPES.values() for key, command in group]
    for key, command in [*recipes, *((f"job.{key}", command) for key, command in JOBS)]:
        assert i18n.t(key) != key, key
        blanks = Action("", command).blanks
        assert set(blanks) <= setup.BLANKS, command
        for blank in blanks:
            assert i18n.t(f"value.{blank}") != f"value.{blank}" and i18n.t(f"blank.{blank}")
        assert assess(fill(command, dict.fromkeys(blanks, "x"))).risk is not Risk.BLOCKED


@pytest.mark.parametrize(
    "command,expected",
    [
        ("dnsmap {target-domain}", "dnsmap {domain}"),
        ("dnsmap {Target Domain} -w {word_list}", "dnsmap {domain} -w {wordlist}"),
        ("dnsmap {domain} -w /usr/share/wordlists/dnsmap.txt", "dnsmap {domain} -w {wordlist}"),
        ("dnsmap {ip_address}", "dnsmap {host}"),
        ("dnsmap {secret}", "dnsmap {secret}"),
        ("dnsmap {domain}", "dnsmap {domain}"),
    ],
)
def test_blanks_spelled_differently(command, expected):
    assert setup.normalize(command) == expected


@pytest.mark.parametrize("value", ["/tmp/out", "8.8.8.8", "example.com", "http://a.lab", "~/x"])
def test_values_invented_by_the_ai_are_refused(value):
    assert not usable(f"dnsmap {value}", ["dnsmap"], HELP)
    assert not usable(f"dnsmap {{domain}} -w {value}", ["dnsmap"], HELP)
