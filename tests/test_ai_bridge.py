import copy
import json

import httpx
import pytest

from core.ai_bridge import AIBridge, BridgeError, Plan, parse_plan
from core.config import DEFAULTS


def make_bridge(handler, **settings):
    config = {**copy.deepcopy(DEFAULTS["llm"]), **settings}
    return AIBridge(config, transport=httpx.MockTransport(handler))


def models(*ids):
    return httpx.Response(200, json={"data": [{"id": name} for name in ids]})


def answer(text):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


@pytest.mark.parametrize(
    "text,command",
    [
        ('{"command": "ip a", "explanation": "x"}', "ip a"),
        ('Sure!\n```json\n{"command": "ip a", "explanation": "x"}\n```', "ip a"),
        ('{note} {"command": " ip a "}', "ip a"),
        ("Run this:\n```bash\nrm -rf x\n```", ""),
        ('{"command": 5}', ""),
        ('{"command": "ip', ""),
    ],
)
def test_parse_plan(text, command):
    assert parse_plan(text).command == command


def test_parse_plan_cleans_explanation_only():
    plan = parse_plan('{"command": "ls \\u001b[8m", "explanation": "a\\u001b[31mb"}')
    assert plan.explanation == "ab"
    assert "\x1b" in plan.command  # assess() must see it and block the command


def test_prefers_qwen_and_skips_embeddings():
    def handler(request):
        if request.url.path == "/v1/models":
            return models("text-embedding-qwen", "llama-3", "qwen3-8b")
        return httpx.Response(404)

    assert make_bridge(handler).find_model() == "qwen3-8b"


def test_prefers_model_loaded_in_lm_studio():
    def handler(request):
        if request.url.path == "/v1/models":
            return models("qwen-30b", "qwen-4b")
        entries = [{"id": "qwen-30b", "state": "not-loaded"}, {"id": "qwen-4b", "state": "loaded"}]
        return httpx.Response(200, json={"data": entries})

    assert make_bridge(handler).find_model() == "qwen-4b"


def test_no_model():
    with pytest.raises(BridgeError) as error:
        make_bridge(lambda request: models()).find_model()
    assert error.value.key == "ai.no_model"


def test_plan_retries_without_schema_and_remembers():
    seen = []

    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        if "response_format" in body:
            return httpx.Response(400, text="unsupported")
        return answer('<think>{"command": "bad"}</think>{"command": "ip a", "explanation": "x"}')

    bridge = make_bridge(handler, model="m", api_key="k")
    assert bridge.plan("show ip", "Turkish").command == "ip a"
    assert "Turkish" in seen[1]["messages"][0]["content"]
    assert seen[0]["reasoning_effort"] == "none" and "reasoning_effort" not in seen[1]
    bridge.plan("again", "Turkish")
    assert [m["role"] for m in seen[3]["messages"]] == ["system", "user", "assistant", "user"]


def test_check_sends_help_and_updates_history():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content)["messages"])
        return answer('{"command": "tool -u x", "explanation": "e"}')

    bridge = make_bridge(handler, model="m")
    bridge.plan("find x", "Turkish")
    plan = bridge.check("find x", "tool -t x", "HELPTEXT", "-t : THREADS", "Turkish")
    assert plan.command == "tool -u x"
    content = seen[1][1]["content"]
    assert all(part in content for part in ("find x", "tool -t x", "HELPTEXT", "-t : THREADS"))
    bridge.replace_last_plan(Plan("tool -u FINAL", "e"))
    bridge.plan("again", "Turkish")
    assert "tool -u FINAL" in seen[2][2]["content"]


def test_thinking_can_be_enabled():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return answer("fine")

    bridge = make_bridge(handler, model="m", thinking=True)
    assert bridge.summarize("x", "ls", 0, "out", "English") == "fine"
    assert "reasoning_effort" not in seen[0] and "ls" in seen[0]["messages"][1]["content"]


@pytest.mark.parametrize(
    "failure,key",
    [
        (httpx.ConnectError("x"), "ai.error_connection"),
        (httpx.ConnectTimeout("x"), "ai.error_connection"),
        (httpx.ReadTimeout("x"), "ai.error_timeout"),
        (httpx.Response(500, text="boom"), "ai.error_response"),
        (httpx.Response(200, text="<html>"), "ai.error_response"),
        (httpx.Response(200, json=[]), "ai.error_response"),
        (httpx.Response(200, json={"choices": []}), "ai.error_response"),
    ],
)
def test_errors(failure, key):
    def handler(request):
        if isinstance(failure, Exception):
            raise failure
        return failure

    with pytest.raises(BridgeError) as error:
        make_bridge(handler, model="m").plan("x", "English")
    assert error.value.key == key
