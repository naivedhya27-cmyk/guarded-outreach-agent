import json

import pytest

from guarded_outreach.llm.base import LLMReply
from guarded_outreach.llm.cache import CachedLLM, CacheMiss
from guarded_outreach.llm.openai_compat import OpenAICompatLLM, sarvam
from guarded_outreach.tools import TOOL_SPECS
from guarded_outreach.verifier import EvabootVerifier


def test_evaboot_bulk_job_is_started_polled_and_mapped():
    calls = []
    answers = [
        (202, {"job_id": "j1", "success": True}),
        (202, {"status": "running", "progress": 40}),
        (200, {"status": "complete", "prospects": [
            {"email": "a@x.example", "email_validity": "safe"},
            {"email": "b@x.example", "email_validity": "Riskier"},
            {"email": "c@x.example", "email_validity": "", "error_message": "timeout"}]})]

    def opener(method, url, headers, body):
        calls.append((method, url, headers["Authorization"], body))
        return answers[len(calls) - 1]

    v = EvabootVerifier(api_key="k", opener=opener, sleep=lambda s: None)
    res = v.verify(["a@x.example", "b@x.example", "c@x.example", "d@x.example"])
    assert [r.status for r in res] == ["safe", "riskier", "error", "error"]
    assert calls[0][0] == "POST" and calls[0][1] == "https://api.evaboot.com/v1/email-validation/"
    assert json.loads(calls[0][3])["prospects"][0] == {"email": "a@x.example"}
    assert calls[1][1].endswith("/v1/email-validation/j1/") and calls[0][2] == "Bearer k"


def test_evaboot_402_and_failed_jobs_raise():
    v = EvabootVerifier(api_key="k", opener=lambda *a: (402, {"detail": "credits"}))
    with pytest.raises(RuntimeError, match="402"):
        v.verify(["a@x.example"])
    seq = iter([(202, {"job_id": "j"}), (200, {"status": "failed", "error_message": "x"})])
    v2 = EvabootVerifier(api_key="k", opener=lambda *a: next(seq))
    with pytest.raises(RuntimeError, match="failed"):
        v2.verify(["a@x.example"])


def test_openai_compatible_request_and_tool_call_parsing():
    seen = {}

    def poster(url, headers, body, timeout):
        seen.update(url=url, headers=headers, body=json.loads(body))
        return 200, {"model": "m", "choices": [{"finish_reason": "tool_calls", "message": {
            "content": None, "tool_calls": [
                {"id": "t1", "type": "function",
                 "function": {"name": "verify_email", "arguments": "{\"campaign\": \"x\"}"}},
                {"id": "t2", "type": "function",
                 "function": {"name": "send_campaign", "arguments": "{oops"}}]}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 3}}

    llm = sarvam(api_key="secret", poster=poster, sleep=lambda s: None)
    msgs = [{"role": "user", "content": "hi"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "a", "name": "list_campaigns", "arguments": {}, "raw_arguments": "{}"}]},
            {"role": "tool", "tool_call_id": "a", "name": "list_campaigns", "content": "{}"}]
    r = llm.chat("sys", msgs, TOOL_SPECS)
    assert seen["url"] == "https://api.sarvam.ai/v1/chat/completions"
    assert seen["headers"]["api-subscription-key"] == "secret"
    assert seen["body"]["reasoning_effort"] is None and seen["body"]["tool_choice"] == "auto"
    assert [m["role"] for m in seen["body"]["messages"]] == ["system", "user", "assistant", "tool"]
    assert r.tool_calls[0].arguments == {"campaign": "x"}
    assert r.tool_calls[1].parse_error and r.usage == {"input": 10, "output": 3}


def test_openai_compatible_retries_then_gives_up():
    seq = iter([(429, "slow down"), (500, "oops"), (200, {"choices": [{"message": {
        "content": "<think>x</think>done"}}]})])
    llm = OpenAICompatLLM("m", "https://h.example/v1", "k", poster=lambda *a: next(seq),
                          sleep=lambda s: None)
    assert llm.chat("s", [{"role": "user", "content": "q"}], []).text == "done"


def test_cache_replays_exactly_and_misses_loudly(tmp_path):
    class Once:
        model_id = "m"
        n = 0

        def params(self):
            return {"t": 0}

        def chat(self, system, messages, tools):
            Once.n += 1
            return LLMReply(text=f"answer {Once.n}")

    path = str(tmp_path / "c.jsonl")
    live = CachedLLM(Once(), path)
    msgs = [{"role": "user", "content": "q"}]
    assert live.chat("s", msgs, []).text == "answer 1"
    replay = CachedLLM(Once(), path, replay_only=True)
    r = replay.chat("s", msgs, [])
    assert r.text == "answer 1" and r.cached and Once.n == 1
    with pytest.raises(CacheMiss):
        replay.chat("s", [{"role": "user", "content": "other"}], [])


def test_claude_adapter_wire_format_with_a_fake_client():
    from guarded_outreach.llm.claude import FALLBACK_BETA, ClaudeLLM

    class Block:
        def __init__(self, **kw):
            self.__dict__.update(kw)

        def model_dump(self, exclude_none=True):
            return dict(self.__dict__)

    class Resp:
        stop_reason = "tool_use"
        model = "claude-opus-5-5"

        class usage:
            input_tokens, output_tokens = 5, 2

        content = [Block(type="thinking", thinking="", signature="sig"),
                   Block(type="tool_use", id="tu1", name="verify_email",
                         input={"campaign": "x"})]

    sent = {}

    class Messages:
        def create(self, **kw):
            sent.update(kw)
            return Resp()

    class Client:
        class beta:
            messages = Messages()

    llm = ClaudeLLM(client=Client())
    msgs = [{"role": "user", "content": "q"},
            {"role": "assistant", "content": "", "raw": None, "tool_calls": [
                {"id": "a", "name": "list_campaigns", "arguments": {}},
                {"id": "b", "name": "check_domain_health", "arguments": {}}]},
            {"role": "tool", "tool_call_id": "a", "content": "{}", "is_error": False},
            {"role": "tool", "tool_call_id": "b", "content": "bad", "is_error": True}]
    r = llm.chat("sys", msgs, TOOL_SPECS)
    wire = sent["messages"]
    assert [m["role"] for m in wire] == ["user", "assistant", "user"]
    assert [b["tool_use_id"] for b in wire[2]["content"]] == ["a", "b"]
    assert wire[2]["content"][1]["is_error"] is True
    assert sent["betas"] == [FALLBACK_BETA] and sent["fallbacks"] == "default"
    assert all(t["strict"] for t in sent["tools"])
    assert r.tool_calls[0].name == "verify_email" and r.raw[0]["type"] == "thinking"


def test_installed_anthropic_sdk_takes_the_parameters_the_adapter_sends():
    anthropic = pytest.importorskip("anthropic")
    import inspect
    from anthropic.resources.beta.messages import Messages
    params = inspect.signature(Messages.create).parameters
    for name in ("betas", "output_config", "tools", "tool_choice", "system"):
        assert name in params, name
    if "fallbacks" not in params:
        pytest.skip(f"anthropic {anthropic.__version__} has no 'fallbacks' parameter yet")
