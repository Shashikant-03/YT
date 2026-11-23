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
