"""Pick the cheapest half-hours for a load, and say why in plain English.

Two kinds of load:
  block   runs in one uninterrupted stretch (dishwasher, washing machine)
  energy  needs N kWh by a deadline and can be split (EV, home battery)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

from .prices import SLOT, Slot


class PlanError(ValueError):
    pass


@dataclass(frozen=True)
class Load:
    name: str
    kind: str  # block | energy
    power_kw: float
    duration_h: float | None = None
    kwh: float | None = None

    def slots_needed(self) -> int:
        hours = self.duration_h if self.kind == "block" else self.kwh / self.power_kw
        return math.ceil(round(hours * 2, 6))


@dataclass
class Plan:
    load: str
    slots: list[Slot]
    kwh: float
    cost_p: float
    cost_now_p: float
    avg_price_p: float
    explanation: str = ""
    runs: list[tuple[datetime, datetime]] = field(default_factory=list)

    @property
    def saving_p(self) -> float:
        return round(self.cost_now_p - self.cost_p, 1)


def half_hour_start(t: datetime) -> datetime:
    """Start of the half-hour that t falls in."""
    return t.replace(minute=0 if t.minute < 30 else 30, second=0, microsecond=0)


def _window(prices: list[Slot], start: datetime, deadline: datetime) -> list[Slot]:
    """Known half-hours from the one we're in now up to the deadline."""
    first = half_hour_start(start)
    return [s for s in prices if s.start >= first and s.end <= deadline]


def _energy_per_slot(load: Load, n: int, total_kwh: float) -> list[float]:
    full = load.power_kw * 0.5
    out = [full] * n
    out[-1] = round(total_kwh - full * (n - 1), 6)
    return out


def _runs(slots: list[Slot]) -> list[tuple[datetime, datetime]]:
    runs: list[list[datetime]] = []
    for s in sorted(slots, key=lambda x: x.start):
        if runs and runs[-1][1] == s.start:
            runs[-1][1] = s.end
        else:
            runs.append([s.start, s.end])
    return [(a, b) for a, b in runs]


def plan(load: Load, prices: list[Slot], start: datetime, deadline: datetime,
         tz: str = "Europe/London") -> Plan:
    window = _window(prices, start, deadline)
    n = load.slots_needed()
    if n == 0:
        raise PlanError("Nothing to schedule.")
    if len(window) < n:
        raise PlanError(
            f"Only {len(window)} half-hours of known prices before the deadline; "
            f"{load.name} needs {n}. Prices for tomorrow usually appear around 4pm."
        )
    total_kwh = load.power_kw * (load.duration_h or 0) if load.kind == "block" else load.kwh

    if load.kind == "block":
        best_i, best_cost = None, math.inf
        for i in range(len(window) - n + 1):
            seg = window[i : i + n]
            if seg[-1].start - seg[0].start != SLOT * (n - 1):
                continue  # gap in published prices
            cost = sum(s.pence_per_kwh for s in seg)
            if cost < best_cost:
                best_i, best_cost = i, cost
        if best_i is None:
            raise PlanError("No unbroken stretch of known prices long enough.")
        chosen = window[best_i : best_i + n]
        now_seg = window[:n]
    else:
        chosen = sorted(window, key=lambda s: (s.pence_per_kwh, s.start))[:n]
        chosen.sort(key=lambda s: s.start)
        now_seg = window[:n]

    per_slot = _energy_per_slot(load, n, total_kwh)
    # For energy loads, put the partial slot on the most expensive chosen half-hour.
    if load.kind == "energy":
        order = sorted(range(n), key=lambda i: chosen[i].pence_per_kwh)
        alloc = [0.0] * n
        for rank, i in enumerate(order):
            alloc[i] = per_slot[rank]
        per_slot = alloc
    cost = sum(e * s.pence_per_kwh for e, s in zip(per_slot, chosen, strict=True))
    cost_now = sum(e * s.pence_per_kwh
                   for e, s in zip(_energy_per_slot(load, n, total_kwh), now_seg, strict=True))

    p = Plan(load.name, chosen, round(total_kwh, 2), round(cost, 1), round(cost_now, 1),
             round(cost / total_kwh, 2), runs=_runs(chosen))
    p.explanation = explain(p, window, ZoneInfo(tz))
    return p


def explain(p: Plan, window: list[Slot], tz: ZoneInfo) -> str:
    def hm(t: datetime) -> str:
        return t.astimezone(tz).strftime("%H:%M")

    runs = ", ".join(f"{hm(a)}–{hm(b)}" for a, b in p.runs)
    prices = [s.pence_per_kwh for s in window]
    lo, hi = min(prices), max(prices)
    peak = max(window, key=lambda s: s.pence_per_kwh)
    parts = [f"Run {p.load} {runs}: {p.kwh:g} kWh at an average {p.avg_price_p:.1f}p/kWh, "
             f"costing about £{p.cost_p / 100:.2f}."]
    if p.saving_p > 0.5:
        parts.append(f"Starting now would cost £{p.cost_now_p / 100:.2f}, "
                     f"so this saves £{p.saving_p / 100:.2f}.")
    else:
        parts.append("Now is already about as cheap as it gets before your deadline.")
    parts.append(f"Prices before the deadline range from {lo:.1f}p to {hi:.1f}p, "
                 f"peaking at {hm(peak.start)}.")
    if any(s.pence_per_kwh < 0 for s in p.slots):
        parts.append("Some chosen half-hours have negative prices: you're paid to use power.")
    return " ".join(parts)
