import json
import time
from types import SimpleNamespace

from autopilot import brain
from autopilot import db as dbm


def con_with(*costs_hours_ago):
    con = dbm.connect(":memory:")
    for cost, hours in costs_hours_ago:
        con.execute("INSERT INTO spend(ts, job, cost) VALUES(?, 'x', ?)", (time.time() - hours * 3600, cost))
    return con


def test_daily_cap(monkeypatch):
    monkeypatch.setenv("AUTOPILOT_DAILY_CAP", "0.70")
    monkeypatch.setenv("AUTOPILOT_30D_CAP", "20")
    con = con_with((0.50, 1), (5.0, 48))  # the 2-day-old spend doesn't count for the daily cap
    assert brain.allowed(con, "plan_source", 0.20)
    assert not brain.allowed(con, "plan_source", 0.21)


def test_extras_stop_at_80_percent(monkeypatch):
    monkeypatch.setenv("AUTOPILOT_DAILY_CAP", "1.00")
    con = con_with((0.70, 1))
    assert brain.allowed(con, "plan_long", 0.25)
    assert brain.allowed(con, "review", 0.25)
    assert not brain.allowed(con, "translate", 0.15)  # 0.85 > 80% of 1.00


def test_30_day_cap(monkeypatch):
    monkeypatch.setenv("AUTOPILOT_DAILY_CAP", "0.70")
    monkeypatch.setenv("AUTOPILOT_30D_CAP", "20")
    con = con_with(*[(0.69, 24 * d + 2) for d in range(29)])  # 20.01 over 29 days
    assert not brain.allowed(con, "plan_source", 0.01)


def test_cap_math_15_days():
    # The promise to the user: at most $10.50 can go in any 15 days.
    daily, _ = brain.caps()
    assert round(daily * 15, 2) <= 10.50


def test_estimate_counts_images_and_batch_discount():
    params = {"model": brain.MODEL, "max_tokens": 1000, "system": "x" * 350,
              "messages": [{"role": "user", "content": [{"type": "text", "text": "y" * 350},
                                                         {"type": "image", "source": {}}]}]}
    full = brain.estimate(params, batch=False)
    assert abs(full - ((100 + 100 + 260) * 4 + 1000 * 20) / 1e6) < 1e-9  # system + text + one image
    assert abs(brain.estimate(params, batch=True) - full / 2) < 1e-12


def test_usage_cost():
    u = SimpleNamespace(input_tokens=1_000_000, output_tokens=100_000, cache_read_input_tokens=0, cache_creation_input_tokens=0)
    assert brain.usage_cost("claude-opus-5-5", u, batch=False) == 4.0 + 2.0
    assert brain.usage_cost("claude-opus-5-5", u, batch=True) == 3.0
    assert brain.usage_cost("some-fallback-model", u, batch=False) == 6.0  # unknown models priced as Opus


def msg(stop, text):
    return SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text=text)])


def test_parse():
    assert brain.parse(msg("end_turn", '{"a": 1}')) == {"a": 1}
    assert brain.parse(msg("refusal", '{"a": 1}')) is None
    assert brain.parse(msg("max_tokens", '{"a"')) is None


def walk(schema):
    if schema.get("type") == "object":
        assert schema["additionalProperties"] is False
        assert sorted(schema["required"]) == sorted(schema["properties"])
        for s in schema["properties"].values():
            walk(s)
    if schema.get("type") == "array":
        walk(schema["items"])


def test_schemas_are_strict():
    from autopilot.pipeline import REVIEW_SCHEMA

    for s in (brain.PLAN_SOURCE, brain.PLAN_LONG, REVIEW_SCHEMA):
        walk(s)
        json.dumps(s)


# ---------- Gemini, Ollama and the provider chain ----------

import pytest  # noqa: E402
from google.genai import errors  # noqa: E402
from google.genai.types import FinishReason  # noqa: E402

AI_ENV = ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OLLAMA_MODEL", "AI_ORDER", "GEMINI_TIER", "CLAUDE_MODEL", "GEMINI_MODEL")


@pytest.fixture(autouse=True)
def no_ai_env(monkeypatch):
    for k in AI_ENV:
        monkeypatch.delenv(k, raising=False)


def reply(text, finish=FinishReason.STOP, sites=(), searches=()):
    chunks = [SimpleNamespace(web=SimpleNamespace(domain=d, title=d)) for d in sites]
    gm = SimpleNamespace(grounding_chunks=chunks, web_search_queries=list(searches)) if sites or searches else None
    parts = [SimpleNamespace(text="thinking...", thought=True)] + [SimpleNamespace(text=t, thought=None) for t in text]
    usage = SimpleNamespace(prompt_token_count=1_000_000, candidates_token_count=50_000, thoughts_token_count=50_000,
                            tool_use_prompt_token_count=None)
    return SimpleNamespace(candidates=[SimpleNamespace(finish_reason=finish, content=SimpleNamespace(parts=parts),
                                                       grounding_metadata=gm)],
                           usage_metadata=usage, model_version="gemini-x")


P = {"model": brain.MODEL, "max_tokens": 1000, "messages": [{"role": "user", "content": "x"}]}


def test_gemini_costs_nothing_on_the_free_tier(monkeypatch):
    assert brain.estimate(P, provider="gemini") == 0 and brain.gemini_cost(reply(["{}"])) == 0
    assert brain.estimate(P, provider="ollama") == 0
    monkeypatch.setenv("GEMINI_TIER", "paid")
    assert abs(brain.estimate(P, provider="gemini") - (1000 * 7.5 + 1 / 3.5 * 1.5) / 1e6) < 1e-9
    assert abs(brain.gemini_cost(reply(["{}"])) - (1.5 + 0.75)) < 1e-9  # thinking is billed as output
    assert abs(brain.gemini_cost(reply(["{}"], searches=["a", "b"])) - (2.25 + brain.GEMINI_SEARCH_PRICE)) < 1e-9


def test_parse_gemini():
    assert brain.parse_gemini(reply(['{"a": 1}'])) == {"a": 1}  # the thought part is left out
    assert brain.parse_gemini(reply(['{"a": 1}'], FinishReason.SAFETY)) is None
    assert brain.parse_gemini(reply(['{"a"'], FinishReason.MAX_TOKENS)) is None
    assert brain.parse_gemini(SimpleNamespace(candidates=[])) is None  # prompt blocked


def test_request_becomes_gemini_call(monkeypatch):
    params = {"model": brain.MODEL, "max_tokens": 900, "system": "sys",
              "messages": [{"role": "user", "content": [
                  {"type": "text", "text": "hi"},
                  {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "AAEC"}}]}],
              "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": brain.PLAN_LONG}}}
    contents, config = brain._gemini(params)
    assert contents[0].parts[0].text == "hi" and contents[0].parts[1].inline_data.data == b"\x00\x01\x02"
    assert config.system_instruction == "sys" and config.max_output_tokens == 900
    assert config.thinking_config.thinking_level == "MEDIUM" and config.tools is None
    assert config.response_mime_type == "application/json"
    assert "additionalProperties" not in json.dumps(config.response_json_schema)
    search = dict(P, system="s", tools=[brain.WEB_SEARCH])
    _, config = brain._gemini(search)  # free tier: no Google Search, and the prompt says so
    assert config.tools is None and config.system_instruction == "s" + brain.NO_SEARCH
    monkeypatch.setenv("GEMINI_TIER", "paid")
    _, config = brain._gemini(search)
    assert config.tools[0].google_search is not None and config.system_instruction == "s"


class FakeOllama:
    def __init__(self, content='{"ok": 2}', done="stop"):
        self.sent, self.content, self.done = [], content, done

    def post(self, url, json, timeout):
        self.sent.append((url, json))
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {
            "message": {"content": self.content}, "done_reason": self.done, "prompt_eval_count": 7, "eval_count": 3})


def test_ollama_request(monkeypatch):
    import requests

    fake = FakeOllama()
    monkeypatch.setattr(requests, "post", fake.post)
    monkeypatch.setenv("OLLAMA_MODEL", "gemma3:4b")
    con = con_with()
    schema = brain._obj({"ok": brain.I})
    params = {"model": brain.MODEL, "max_tokens": 50, "system": "sys", "tools": [brain.WEB_SEARCH],
              "messages": [{"role": "user", "content": [{"type": "text", "text": "hi"},
                                                        {"type": "image", "source": {"data": "AAEC"}}]}],
              "output_config": {"format": {"schema": schema}}}
    assert brain.order() == ["ollama"] and brain.call(con, "ch", "plan_source", params) == {"ok": 2}
    url, body = fake.sent[0]
    assert url == "http://127.0.0.1:11434/api/chat" and body["model"] == "gemma3:4b" and body["format"] == schema
    assert body["messages"][0] == {"role": "system", "content": "sys" + brain.NO_SEARCH}
    assert body["messages"][1]["images"] == ["AAEC"] and body["options"]["num_predict"] == 50
    assert tuple(con.execute("SELECT model, input_tokens, output_tokens, cost FROM spend").fetchone()) == ("ollama:gemma3:4b", 7, 3, 0)
    fake.done = "length"
    assert brain.call(con, "ch", "plan_source", params) is None  # cut off


def test_order_uses_only_configured_providers(monkeypatch):
    assert brain.order() == []
    with pytest.raises(RuntimeError, match="no AI configured"):
        brain.call(con_with(), "ch", "plan_source", P)
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    assert brain.order() == ["claude", "gemini"]
    monkeypatch.setenv("AI_ORDER", "gemini, claude")
    assert brain.order() == ["gemini", "claude"]


def boom(code):
    return lambda *a: (_ for _ in ()).throw(errors.ClientError(code, {"error": {"message": "x"}}))


def test_claude_first_then_gemini(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setattr(brain, "_call_claude", lambda *a: {"by": "claude"})
    monkeypatch.setattr(brain, "_call_gemini", lambda *a: {"by": "gemini"})
    con = con_with()
    assert brain.ask_now(con, "ch", "plan_source", P) == {"by": "claude"}
    monkeypatch.setattr(brain, "_call_claude", boom(500))  # Claude down -> Gemini
    assert brain.ask_now(con, "ch", "plan_source", P) == {"by": "gemini"}
    monkeypatch.setattr(brain, "_call_claude", lambda *a: {"by": "claude"})
    monkeypatch.setenv("AUTOPILOT_DAILY_CAP", "0.001")  # Claude's cap reached -> free Gemini
    assert brain.ask_now(con, "ch", "plan_source", P) == {"by": "gemini"}
    monkeypatch.setattr(brain, "_call_gemini", boom(429))
    with pytest.raises(brain.BudgetExceeded):  # nothing can take it now: waits for the next run
        brain.ask_now(con, "ch", "plan_source", P)


class FakeClaude:
    """Just enough of anthropic.Anthropic for the Batch API."""

    def __init__(self):
        self.sent = None
        self.messages = SimpleNamespace(batches=SimpleNamespace(create=self.create, retrieve=self.retrieve, results=self.results))

    def create(self, requests):
        self.sent = requests
        return SimpleNamespace(id="msgbatch_1")

    def retrieve(self, batch_id):
        return SimpleNamespace(processing_status="ended")

    def results(self, batch_id):
        usage = SimpleNamespace(input_tokens=1000, output_tokens=100, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        message = SimpleNamespace(model="claude-opus-5-5", usage=usage, stop_reason="end_turn",
                                  content=[SimpleNamespace(type="text", text='{"by": "claude"}', citations=None)])
        return [SimpleNamespace(custom_id=r["custom_id"], result=SimpleNamespace(type="succeeded", message=message))
                for r in self.sent]


def test_batch_goes_to_claude_and_what_does_not_fit_to_gemini(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    fake = FakeClaude()
    monkeypatch.setattr(brain, "client", lambda: fake)
    monkeypatch.setattr(brain, "_call_gemini", lambda *a: {"by": "gemini"})
    con = con_with()
    small, huge = dict(P, max_tokens=1000), dict(P, max_tokens=200_000)  # $0.01 vs $2 in a batch: over the $0.70 cap
    batch_id, sent = brain.submit(con, "ch", [("a", "plan_source", small), ("b", "plan_source", huge)])
    assert batch_id == "msgbatch_1" and sent == ["a", "b"]
    assert [r["custom_id"] for r in fake.sent] == ["a"] and fake.sent[0]["params"]["model"] == "claude-opus-5-5"
    dbm.put(con, f"batch:{batch_id}", {"jobs": {}})
    assert brain.collect(con, "ch", batch_id, {"a": "plan_source"}) == {"a": {"by": "claude"}, "b": {"by": "gemini"}}
    monkeypatch.setattr(brain, "client", lambda: (_ for _ in ()).throw(ConnectionError("down")))
    assert brain.collect(con, "ch", batch_id, {}) is None  # Claude unreachable: kept for the next run


def test_sync_jobs_wait_on_rate_limit_and_replies_survive_until_rendered(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    answers = {"a": {"ok": 1}, "b": errors.ClientError(400, {"error": {"message": "bad"}}),
               "c": errors.ClientError(429, {"error": {"message": "quota"}}), "d": {"ok": 4}}

    def fake_gemini(con, channel, job, params):
        a = answers[params["id"]]
        if isinstance(a, Exception):
            raise a
        return a

    monkeypatch.setattr(brain, "_call_gemini", fake_gemini)
    con = con_with()
    batch_id, sent = brain.submit(con, "ch", [(k, "plan_source", dict(P, id=k)) for k in "abcd"])
    assert batch_id.startswith("sync-") and sent == ["a", "b"]  # b invalid (dropped); c hit the limit, c and d wait
    dbm.put(con, f"batch:{batch_id}", {"jobs": {}})
    assert brain.collect(con, "ch", batch_id, {}) == {"a": {"ok": 1}, "b": None}
    assert brain.collect(con, "ch", batch_id, {}) == {"a": {"ok": 1}, "b": None}  # kept until the batch row goes
