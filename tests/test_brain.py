import json
import time
from types import SimpleNamespace

from google.genai.types import FinishReason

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


def test_estimate_counts_images():
    params = {"model": brain.MODEL, "max_tokens": 1000, "system": "x" * 350,
              "messages": [{"role": "user", "content": [{"type": "text", "text": "y" * 350},
                                                         {"type": "image", "source": {}}]}]}
    assert abs(brain.estimate(params) - ((100 + 100 + 260) * 0.5 + 1000 * 3) / 1e6) < 1e-9  # system + text + one image


def reply(text, finish=FinishReason.STOP, sites=(), searches=()):
    chunks = [SimpleNamespace(web=SimpleNamespace(domain=d, title=d)) for d in sites]
    gm = SimpleNamespace(grounding_chunks=chunks, web_search_queries=list(searches)) if sites or searches else None
    parts = [SimpleNamespace(text="thinking...", thought=True)] + [SimpleNamespace(text=t, thought=None) for t in text]
    usage = SimpleNamespace(prompt_token_count=1_000_000, candidates_token_count=50_000, thoughts_token_count=50_000,
                            tool_use_prompt_token_count=None)
    return SimpleNamespace(candidates=[SimpleNamespace(finish_reason=finish, content=SimpleNamespace(parts=parts),
                                                       grounding_metadata=gm)],
                           usage_metadata=usage, model_version="gemini-x")


def test_usage_cost():
    assert abs(brain.usage_cost(reply(["{}"])) - (0.5 + 0.3)) < 1e-9  # thinking is billed as output
    assert abs(brain.usage_cost(reply(["{}"], searches=["a", "b"])) - (0.8 + 2 * brain.SEARCH_PRICE)) < 1e-9


def test_parse():
    assert brain.parse(reply(['{"a": 1}'])) == {"a": 1}  # the thought part is left out
    assert brain.parse(reply(['{"a": 1}'], FinishReason.SAFETY)) is None
    assert brain.parse(reply(['{"a"'], FinishReason.MAX_TOKENS)) is None
    assert brain.parse(SimpleNamespace(candidates=[])) is None  # prompt blocked


def test_request_becomes_gemini_call():
    req = brain._obj({"ok": brain.B})
    params = {"model": brain.MODEL, "max_tokens": 900, "system": "sys",
              "messages": [{"role": "user", "content": [
                  {"type": "text", "text": "hi"},
                  {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "AAEC"}}]}],
              "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": {"type": "object", "properties": {"x": req}}}}}
    contents, config = brain._gemini(params)
    assert [p.text for p in contents[0].parts][:1] == ["hi"] and contents[0].parts[1].inline_data.data == b"\x00\x01\x02"
    assert config.system_instruction == "sys" and config.max_output_tokens == 900
    assert config.thinking_config.thinking_level == "MEDIUM" and config.tools is None
    assert config.response_mime_type == "application/json"
    assert "additionalProperties" not in json.dumps(config.response_json_schema)
    _, config = brain._gemini({"model": brain.MODEL, "max_tokens": 9, "messages": [{"role": "user", "content": "x"}],
                               "tools": [brain.WEB_SEARCH]})
    assert config.tools[0].google_search is not None and config.response_json_schema is None


def test_submit_keeps_replies_and_leaves_rest_on_rate_limit(monkeypatch):
    from google.genai import errors

    con = con_with()
    answers = {"a": {"ok": 1}, "b": errors.ClientError(400, {"error": {"message": "bad"}}),
               "c": errors.ClientError(429, {"error": {"message": "quota"}}), "d": {"ok": 4}}

    def fake_call(con, channel, job, params):
        a = answers[params["id"]]
        if isinstance(a, Exception):
            raise a
        return a

    monkeypatch.setattr(brain, "call", fake_call)
    p = {"model": brain.MODEL, "max_tokens": 10, "messages": [{"role": "user", "content": "x"}]}
    batch_id, sent = brain.submit(con, "ch", [(k, "plan_source", dict(p, id=k)) for k in "abcd"])
    assert sent == ["a", "b"]  # b was invalid (dropped), c hit the limit, so c and d wait for the next run
    dbm.put(con, f"batch:{batch_id}", {"jobs": {}})
    assert brain.collect(con, "ch", batch_id, {}) == {"a": {"ok": 1}, "b": None}
    assert brain.collect(con, "ch", batch_id, {}) == {"a": {"ok": 1}, "b": None}  # still there until the batch row goes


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
