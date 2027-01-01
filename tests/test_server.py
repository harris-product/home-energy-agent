import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from energy_agent import server
from energy_agent.actuators import DryRunActuator, Switch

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


def test_unknown_appliance_lists_the_known_ones():
    r = call("plan_load", {"appliance": "kettle", "deadline": "07:00"})
    assert "dishwasher" in r["error"] and "ev" in r["error"]


def test_rejects_zero_or_negative_kwh_instead_of_using_default():
    for bad in (0, -5):
        r = call("plan_load", {"appliance": "ev", "deadline": "07:30", "kwh": bad})
        assert r["ok"] is False
        assert "more than 0" in r["error"]
    assert server._state.plans == {}


def test_energy_load_without_kwh_or_default_is_a_clear_error():
    cfg = {**CFG, "appliances": {"battery": {"kind": "energy", "power_kw": 3.0}}}
    server._state.cfg = cfg
    r = call("plan_load", {"appliance": "battery", "deadline": "07:00"})
    assert r["ok"] is False
    assert "needs a kwh amount" in r["error"]


def test_unreadable_deadline_says_what_format_to_use():
    for bad in ("7am", "25:00", "tomorrow"):
        r = call("plan_load", {"appliance": "dishwasher", "deadline": bad})
        assert r["ok"] is False
        assert "HH:MM" in r["error"], bad


def test_past_iso_deadline_says_so_rather_than_blaming_unpublished_prices():
    r = call("plan_load", {"appliance": "dishwasher", "deadline": "2026-12-12T09:00"})
    assert r["ok"] is False
    assert "already passed" in r["error"]
    assert "4pm" not in r["error"]


def test_iso_deadline_still_works():
    r = call("plan_load", {"appliance": "dishwasher", "deadline": "2026-12-13T07:00"})
    assert r["ok"]


def test_second_commit_for_same_appliance_is_refused_not_stacked():
    first = call("plan_load", {"appliance": "dishwasher", "deadline": "07:00"})
    assert call("commit_plan", {"plan_id": first["plan_id"]})["ok"]
    again = call("plan_load", {"appliance": "dishwasher", "deadline": "09:00"})
    c = call("commit_plan", {"plan_id": again["plan_id"]})
    assert c["ok"] is False
    assert "already scheduled" in c["error"] and "replace=true" in c["error"]
    assert len(call("get_schedule", {})["items"]) == 1
    # The refused plan is kept so the agent can confirm and retry with the same id.
    assert again["plan_id"] in server._state.plans


def test_replace_swaps_the_upcoming_run_for_the_new_plan():
    first = call("plan_load", {"appliance": "ev", "deadline": "07:30"})
    call("commit_plan", {"plan_id": first["plan_id"]})
    again = call("plan_load", {"appliance": "ev", "deadline": "07:30", "kwh": 5})
    c = call("commit_plan", {"plan_id": again["plan_id"], "replace": True})
    assert c["ok"] and c["replaced"] >= 1
    items = call("get_schedule", {})["items"]
    assert [(i["on"], i["off"]) for i in items] == [(r["from"], r["to"]) for r in again["runs"]]


def test_other_appliances_and_finished_runs_dont_block_a_commit():
    w = call("plan_load", {"appliance": "washing_machine", "deadline": "07:00"})
    assert call("commit_plan", {"plan_id": w["plan_id"]})["ok"]
    d = call("plan_load", {"appliance": "dishwasher", "deadline": "07:00"})
    assert call("commit_plan", {"plan_id": d["plan_id"]})["ok"]
    # Once last night's dishwasher run is over, tonight's can be committed without replace.
    end = datetime.fromisoformat(server._state.actuator.scheduled()[-1]["off_at"])
    server._state.clock = lambda: end + timedelta(hours=12)
    server._state._prices = None  # re-date the sample day to the new clock
    d2 = call("plan_load", {"appliance": "dishwasher", "deadline": "07:00"})
    assert call("commit_plan", {"plan_id": d2["plan_id"]})["ok"]
    assert len(server._state.actuator.scheduled()) == 3


def test_actuator_cancel_ending_after_keeps_history():
    a = DryRunActuator(None)
    t = datetime(2026, 12, 12, 1, 0, tzinfo=timezone.utc)
    a.schedule([Switch("p", t, t + timedelta(hours=1)),
                Switch("p", t + timedelta(days=1), t + timedelta(days=1, hours=1))])
    assert a.cancel("p", ending_after=t + timedelta(hours=2)) == 1
    assert len(a.scheduled()) == 1


def test_cancel_unknown_appliance_is_an_error_not_a_silent_zero():
    r = call("cancel", {"appliance": "kettle"})
    assert r["ok"] is False
    assert "Unknown appliance" in r["error"] and "dishwasher" in r["error"]


def test_cancel_with_nothing_upcoming_says_so():
    r = call("cancel", {"appliance": "dishwasher"})
    assert r["ok"] and r["cancelled"] == 0
    assert "nothing upcoming" in r["note"]


def test_cancel_keeps_finished_runs_on_record():
    d = call("plan_load", {"appliance": "dishwasher", "deadline": "07:00"})
    call("commit_plan", {"plan_id": d["plan_id"]})
    end = datetime.fromisoformat(server._state.actuator.scheduled()[0]["off_at"])
    server._state.clock = lambda: end + timedelta(hours=12)
    server._state._prices = None
    d2 = call("plan_load", {"appliance": "dishwasher", "deadline": "07:00"})
    call("commit_plan", {"plan_id": d2["plan_id"]})
    r = call("cancel", {"appliance": "dishwasher"})
    assert r["ok"] and r["cancelled"] == 1
    assert [(x["on"], x["off"]) for x in r["runs"]] == [(x["from"], x["to"]) for x in d2["runs"]]
    # Last night's finished run is still there for the savings history.
    left = server._state.actuator.scheduled()
    assert len(left) == 1 and datetime.fromisoformat(left[0]["off_at"]) == end
