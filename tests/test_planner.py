import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from energy_agent.planner import Load, PlanError, plan
from energy_agent.prices import Slot, parse_rates

T0 = datetime(2026, 12, 11, 16, 0, tzinfo=timezone.utc)


def slots(prices, start=T0):
    return [Slot(start + timedelta(minutes=30 * i), p) for i, p in enumerate(prices)]


DISHWASHER = Load("dishwasher", "block", 1.2, duration_h=1.0)  # 2 slots


def test_block_load_picks_cheapest_contiguous_window():
    prices = slots([30, 30, 10, 40, 12, 11, 30])
    p = plan(DISHWASHER, prices, T0, T0 + timedelta(hours=4))
    assert [s.pence_per_kwh for s in p.slots] == [12, 11]  # 23 beats 10+40
    assert p.runs == [(T0 + timedelta(hours=2), T0 + timedelta(hours=3))]


def test_cost_and_saving():
    prices = slots([40, 40, 10, 10])
    p = plan(DISHWASHER, prices, T0, T0 + timedelta(hours=2))
    assert p.kwh == 1.2
    assert p.cost_p == pytest.approx(0.6 * 10 + 0.6 * 10)
    assert p.cost_now_p == pytest.approx(0.6 * 40 * 2)
    assert p.saving_p == pytest.approx(36.0)
    assert "saves £0.36" in p.explanation


def test_energy_load_splits_across_cheapest_slots():
    ev = Load("ev", "energy", 7.0, kwh=8.0)  # 3.5 kWh per slot -> 3 slots, last partial
    prices = slots([30, 5, 30, 6, 30, 7, 30])
    p = plan(ev, prices, T0, T0 + timedelta(hours=4))
    assert sorted(s.pence_per_kwh for s in p.slots) == [5, 6, 7]
    # partial 1 kWh lands on the dearest chosen slot (7p)
    assert p.cost_p == pytest.approx(3.5 * 5 + 3.5 * 6 + 1.0 * 7)
    assert len(p.runs) == 3


def test_deadline_respected():
    prices = slots([20, 20, 20, 1, 1])
    p = plan(DISHWASHER, prices, T0, T0 + timedelta(hours=1.5))
    assert all(s.end <= T0 + timedelta(hours=1.5) for s in p.slots)


def test_not_enough_known_prices():
    with pytest.raises(PlanError, match="4pm"):
        plan(DISHWASHER, slots([10]), T0, T0 + timedelta(hours=5))


def test_block_skips_gaps_in_prices():
    prices = slots([10, 10]) [:1] + slots([10, 50], T0 + timedelta(hours=1))
    p = plan(DISHWASHER, prices, T0, T0 + timedelta(hours=3))
    assert p.slots[0].start == T0 + timedelta(hours=1)


def test_starts_from_current_half_hour():
    prices = slots([1, 50, 50, 50])
    p = plan(DISHWASHER, prices, T0 + timedelta(minutes=40), T0 + timedelta(hours=2))
    assert p.slots[0].start >= T0 + timedelta(minutes=30)


def test_negative_prices_called_out():
    prices = slots([20, -2, -1, 20])
    p = plan(DISHWASHER, prices, T0, T0 + timedelta(hours=2))
    assert p.cost_p < 0
    assert "paid to use power" in p.explanation


def test_parse_octopus_payload_sorted_and_filtered():
    payload = json.loads((Path(__file__).parent / "fixtures" / "sample_prices.json").read_text())
    payload["results"].append({**payload["results"][0], "payment_method": "NON_DIRECT_DEBIT",
                               "value_inc_vat": 999})
    s = parse_rates(payload)
    assert len(s) == 48
    assert s[0].start < s[-1].start
    assert max(x.pence_per_kwh for x in s) < 999
