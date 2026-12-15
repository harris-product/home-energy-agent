import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from energy_agent import server
from energy_agent.actuators import DryRunActuator

CFG = yaml.safe_load((Path(__file__).parent.parent / "config" / "home.yaml").read_text())
NOW = datetime(2026, 12, 12, 16, 10, tzinfo=timezone.utc)


def call(name, args):
    r = asyncio.run(server.mcp.call_tool(name, args))
    return json.loads(r.content[0].text)


def setup_function():
    server._state = server.State(CFG, sample=True, actuator=DryRunActuator(None),
                                 clock=lambda: NOW)


def test_prices_summary():
    r = call("get_prices", {"hours": 24})
    assert r["source"] == "sample day"
    assert len(r["slots"]) == 48
    assert r["cheapest"]["p_per_kwh"] < 0 < r["dearest"]["p_per_kwh"]


def test_plan_then_commit_dishwasher_overnight():
    r = call("plan_load", {"appliance": "dishwasher", "deadline": "07:00"})
    assert r["ok"] and r["saving_gbp"] > 0
    assert "Run dishwasher" in r["explanation"]
    c = call("commit_plan", {"plan_id": r["plan_id"]})
    assert c["ok"] and c["dry_run"]
    assert call("get_schedule", {})["items"][0]["plug"] == "kitchen-dishwasher"
    assert call("commit_plan", {"plan_id": r["plan_id"]})["ok"] is False


def test_ev_custom_kwh():
    r = call("plan_load", {"appliance": "ev", "deadline": "07:30", "kwh": 30})
    assert r["kwh"] == 30


def test_unknown_appliance_and_cancel():
    assert call("plan_load", {"appliance": "kettle", "deadline": "07:00"})["ok"] is False
    r = call("plan_load", {"appliance": "washing_machine", "deadline": "07:00"})
    call("commit_plan", {"plan_id": r["plan_id"]})
    assert call("cancel", {"appliance": "washing_machine"})["cancelled"] == 1


def _plan_start(plan_id):
    return min(sl.start for sl in server._state.plans[plan_id].slots)


def test_commit_refuses_plan_whose_window_has_started_passing():
    r = call("plan_load", {"appliance": "dishwasher", "deadline": "07:00"})
    start = _plan_start(r["plan_id"])
    # Person agrees an hour after the planned start: the window is half over.
    server._state.clock = lambda: start + timedelta(minutes=65)
    c = call("commit_plan", {"plan_id": r["plan_id"]})
    assert c["ok"] is False
    assert "plan_load again" in c["error"]
    assert call("get_schedule", {})["items"] == []


def test_commit_allowed_within_the_plans_first_half_hour():
    r = call("plan_load", {"appliance": "ev", "deadline": "07:30"})
    start = _plan_start(r["plan_id"])
    server._state.clock = lambda: start + timedelta(minutes=10)
    assert call("commit_plan", {"plan_id": r["plan_id"]})["ok"]
    assert len(call("get_schedule", {})["items"]) >= 1
