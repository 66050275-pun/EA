from dataclasses import replace
from types import SimpleNamespace as NS

from ea.config import AIConfig
from ea.llm.client import AnthropicLLM, LLMUsage
from ea.llm.schema import STRICT_SIGNAL_SCHEMA


def block(kind, **kw):
    return NS(type=kind, **kw)


def response(content, stop_reason="end_turn", usage=None, model="claude-opus-5-5"):
    usage = usage or NS(input_tokens=1200, output_tokens=300, cache_read_input_tokens=900,
                        cache_creation_input_tokens=0, iterations=None)
    r = NS(content=content, stop_reason=stop_reason, usage=usage, model=model)
    r._request_id = "req_123"
    return r


class Endpoint:
    def __init__(self, resp):
        self.resp = resp
        self.calls = []

    def create(self, **kwargs):
        raise AssertionError("must stream: a non-streaming call can hit Cloudflare's 100 s limit at the relay")

    def stream(self, **kwargs):
        self.calls.append(kwargs)
        resp = self.resp

        class Ctx:
            def __enter__(self):
                return NS(get_final_message=lambda: resp)

            def __exit__(self, *exc):
                return False

        return Ctx()


class FakeSDK:
    def __init__(self, resp=None):
        resp = resp or response([block("text", text='{"signals": []}')])
        self.messages = Endpoint(resp)
        self.beta = NS(messages=Endpoint(resp))
        self.models = NS(list=lambda: [NS(id="claude-opus-5-5"), NS(id="claude-haiku-5-5")])


def llm(sdk, **cfg):
    return AnthropicLLM(replace(AIConfig(), **cfg), api_key="ccsk-test", client=sdk)


def test_plain_path_request_shape():
    sdk = FakeSDK()
    llm(sdk, refusal_fallback=False).complete("SYS", "USER")
    assert sdk.beta.messages.calls == []
    kw = sdk.messages.calls[0]
    assert kw["model"] == "claude-opus-5-5" and kw["max_tokens"] == 16000
    assert kw["output_config"] == {"effort": "medium", "format": {"type": "json_schema", "schema": STRICT_SIGNAL_SCHEMA}}
    assert kw["system"] == [{"type": "text", "text": "SYS", "cache_control": {"type": "ephemeral"}}]
    assert kw["messages"] == [{"role": "user", "content": "USER"}]
    assert "thinking" not in kw and "temperature" not in kw and "betas" not in kw


def test_fallback_path_uses_beta_with_default_fallbacks():
    sdk = FakeSDK()
    llm(sdk).complete("SYS", "USER")
    assert sdk.messages.calls == []
    kw = sdk.beta.messages.calls[0]
    assert kw["betas"] == ["server-side-fallback-2026-07-01"] and kw["fallbacks"] == "default"


def test_features_can_be_switched_off():
    sdk = FakeSDK()
    llm(sdk, structured_output=False, prompt_cache=False, refusal_fallback=False, effort="high").complete("S", "U")
    kw = sdk.messages.calls[0]
    assert kw["output_config"] == {"effort": "high"}
    assert kw["system"] == [{"type": "text", "text": "S"}]


def test_text_after_last_fallback_block_and_skips_thinking():
    usage = NS(input_tokens=10, output_tokens=5, cache_read_input_tokens=None, cache_creation_input_tokens=None,
               iterations=[NS(type="message"), NS(type="fallback_message")])
    content = [block("thinking", thinking=""), block("text", text='{"partial'), block("fallback"),
               block("thinking", thinking=""), block("text", text='{"signals"'), block("text", text=": []}")]
    res = llm(FakeSDK(response(content, usage=usage, model="claude-opus-4-8"))).complete("S", "U")
    assert res.text == '{"signals": []}' and res.fallback_used and res.model == "claude-opus-4-8"


def test_refusal_and_usage_mapping():
    res = llm(FakeSDK(response([], stop_reason="refusal"))).complete("S", "U")
    assert res.refused and res.stop_reason == "refusal" and res.text == "" and res.request_id == "req_123"
    assert res.usage == LLMUsage(1200, 300, 900, 0) and not res.fallback_used
    assert res.usage.to_dict() == {"input_tokens": 1200, "output_tokens": 300, "cache_read_input_tokens": 900,
                                   "cache_creation_input_tokens": 0}


def test_missing_usage_fields_default_to_zero():
    res = llm(FakeSDK(response([block("text", text="x")], usage=NS(input_tokens=5, output_tokens=1)))).complete("S", "U")
    assert res.usage == LLMUsage(5, 1, 0, 0)


def test_list_models_returns_ids():
    assert llm(FakeSDK()).list_models() == ["claude-opus-5-5", "claude-haiku-5-5"]


def test_real_sdk_client_is_built_with_base_url_and_no_retries():
    import pytest

    anthropic = pytest.importorskip("anthropic")
    real = AnthropicLLM(AIConfig(), api_key="ccsk-test")
    assert isinstance(real._client, anthropic.Anthropic)
    assert str(real._client.base_url).rstrip("/") == "https://api.maxplus-ai.cc/claude-native"
    assert real._client.max_retries == 0


def test_real_sdk_sends_expected_http_request():
    """Real anthropic SDK against a local stub server: proves the kwargs are accepted and land on the wire."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    import pytest

    pytest.importorskip("anthropic")
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            seen.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
            assert body.get("stream") is True, "client must stream"
            events = [
                ("message_start", {"type": "message_start", "message": {
                    "id": "msg_1", "type": "message", "role": "assistant", "model": body["model"], "content": [],
                    "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 7, "output_tokens": 0}}}),
                ("content_block_start", {"type": "content_block_start", "index": 0,
                                         "content_block": {"type": "text", "text": ""}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                         "delta": {"type": "text_delta", "text": '{"signals": []}'}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                                   "usage": {"output_tokens": 3}}),
                ("message_stop", {"type": "message_stop"}),
            ]
            payload = "".join(f"event: {e}\ndata: {json.dumps(d)}\n\n" for e, d in events).encode()
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("request-id", "req_local")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_port}/claude-native"
        for fallback in (True, False):
            cfg = replace(AIConfig(), base_url=base, refusal_fallback=fallback, timeout_seconds=10)
            res = AnthropicLLM(cfg, api_key="ccsk-test").complete("SYS", "USER")
            assert res.text == '{"signals": []}' and res.usage.input_tokens == 7 and res.request_id == "req_local"
    finally:
        server.shutdown()

    beta, plain = seen
    assert beta["path"].startswith("/claude-native/v1/messages") and plain["path"].startswith("/claude-native/v1/messages")
    # SDK 2.x sends the key as a bearer token; the relay accepts x-api-key or Authorization: Bearer
    sent = beta["headers"].get("x-api-key") or beta["headers"].get("authorization", "").removeprefix("Bearer ")
    assert sent == "ccsk-test"
    assert "server-side-fallback-2026-07-01" in beta["headers"]["anthropic-beta"]
    assert beta["body"]["fallbacks"] == "default" and "fallbacks" not in plain["body"]
    assert beta["body"]["output_config"]["format"]["type"] == "json_schema"
    assert beta["body"]["system"][0]["cache_control"] == {"type": "ephemeral"}


# ---------------------------------------------------------------- Task 5: ai-check
from ea.llm.check import ai_check  # noqa: E402
from ea.llm.client import LLMResult  # noqa: E402

PING_OK = '{"signals": [{"symbol": "TEST", "action": "HOLD", "entry": null, "stop_loss": null, "take_profit": null, "confidence": 1, "rationale": "ping"}]}'


class CheckLLM:
    def __init__(self, cfg, fail_when=lambda cfg: False, models=("claude-opus-5-5", "claude-haiku-5-5")):
        self.cfg, self.fail_when, self.models = cfg, fail_when, models

    def list_models(self):
        return list(self.models)

    def complete(self, system, user):
        if self.fail_when(self.cfg):
            class BadRequestError(Exception):
                status_code = 400
            raise BadRequestError("rejected ccsk-secret")
        return LLMResult(PING_OK, "end_turn", self.cfg.model, "req_9", LLMUsage(50, 20, 0, 0), False, False)


def test_ai_check_without_key():
    ok, lines = ai_check(AIConfig(), None, lambda c: CheckLLM(c))
    assert not ok and lines == ["no API key: set the MAXPLUS_API_KEY environment variable"]


def test_ai_check_reports_models_and_ping():
    ok, lines = ai_check(AIConfig(), "ccsk-x", lambda c: CheckLLM(c))
    text = "\n".join(lines)
    assert ok
    assert "models: claude-opus-5-5, claude-haiku-5-5" in text and "claude-opus-5-5: available" in text
    assert "ping: stop_reason=end_turn model=claude-opus-5-5" in text and "TEST signal parsed: yes" in text


def test_ai_check_flags_model_missing_from_relay():
    ok, lines = ai_check(replace(AIConfig(), model="claude-opus-9"), "ccsk-x", lambda c: CheckLLM(c))
    assert "claude-opus-9: NOT in the relay's model list" in "\n".join(lines)


def test_ai_check_suggests_disabling_unsupported_feature():
    ok, lines = ai_check(AIConfig(), "ccsk-x", lambda c: CheckLLM(c, fail_when=lambda cfg: cfg.refusal_fallback))
    assert not ok
    assert "ping failed: BadRequestError (HTTP 400)" in lines
    assert "set refusal_fallback = false in [ai]" in lines


def test_ai_check_disables_features_cumulatively():
    fails = lambda cfg: cfg.refusal_fallback or cfg.structured_output  # noqa: E731
    ok, lines = ai_check(AIConfig(), "ccsk-x", lambda c: CheckLLM(c, fail_when=fails))
    assert "set refusal_fallback = false in [ai]" in lines and "set structured_output = false in [ai]" in lines
    assert "set prompt_cache = false in [ai]" not in lines


def test_ai_check_never_prints_key():
    ok, lines = ai_check(AIConfig(), "ccsk-secret", lambda c: CheckLLM(c, fail_when=lambda cfg: True))
    assert not ok and "ccsk-secret" not in "\n".join(lines)
    assert lines[-1] == "the relay rejected every feature combination: check the key, model and base_url"


def test_ai_check_auth_failure_points_at_the_key_without_feature_retries():
    calls = []

    class AuthenticationError(Exception):
        status_code = 401

    class AuthFail(CheckLLM):
        def complete(self, system, user):
            calls.append(self.cfg)
            raise AuthenticationError("bad key")

    ok, lines = ai_check(AIConfig(), "ccsk-x", lambda c: AuthFail(c))
    assert not ok and len(calls) == 1
    assert lines[-1] == "the relay rejected the API key: check MAXPLUS_API_KEY"


def test_ai_check_auth_error_during_feature_retries_does_not_crash():
    class BadRequestError(Exception):
        status_code = 400

    class AuthenticationError(Exception):
        status_code = 401

    class Mixed(CheckLLM):
        def complete(self, system, user):
            raise (BadRequestError if self.cfg.refusal_fallback else AuthenticationError)("x")

    ok, lines = ai_check(AIConfig(), "ccsk-x", lambda c: Mixed(c))
    assert not ok and lines[-1] == "the relay rejected every feature combination: check the key, model and base_url"


def test_ai_check_403_is_not_reported_as_a_bad_key():
    class PermissionDeniedError(Exception):
        status_code = 403

    class Blocked(CheckLLM):
        def complete(self, system, user):
            raise PermissionDeniedError("cloudflare")

    ok, lines = ai_check(AIConfig(), "ccsk-x", lambda c: Blocked(c))
    assert not ok and "check MAXPLUS_API_KEY" not in lines[-1]
    assert lines[-1] == ("the relay refused the request (HTTP 403): the key may lack access to this model, "
                         "or a firewall (e.g. Cloudflare) is blocking this machine")
