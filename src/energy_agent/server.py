"""MCP server: cheapest-time planning for household loads on Octopus Agile.

    energy-agent config/home.yaml            # live prices
    energy-agent config/home.yaml --sample   # bundled sample day, works offline
"""

from __future__ import annotations

import argparse
import json
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from mcp.server.mcpserver import MCPServer

from .actuators import DryRunActuator, Switch
from .planner import Load, Plan, PlanError, half_hour_start, plan
from .prices import Slot, fetch_agile, parse_rates

SAMPLE = Path(__file__).parent / "sample_prices.json"

mcp = MCPServer(
    "home-energy-agent",
    instructions=(
        "Plans when to run household loads on a half-hourly electricity tariff. Use plan_load to "
        "find the cheapest time before the person's deadline, show them the explanation, and "
        "only call commit_plan once they agree. If they agree only after the plan's first "
        "half-hour is over, commit_plan refuses: call plan_load again. If the appliance is "
        "already scheduled, commit_plan refuses unless replace=true; ask the person first. "
        "Prices are in pence per "
        "kWh including VAT. Times are UK local time."
    ),
)


class State:
    def __init__(self, cfg: dict, sample: bool, actuator: DryRunActuator,
                 clock=lambda: datetime.now(timezone.utc)) -> None:
        self.cfg, self.sample, self.actuator, self.clock = cfg, sample, actuator, clock
        self.tz = ZoneInfo(cfg.get("timezone", "Europe/London"))
        self.plans: dict[str, Plan] = {}
        self._prices: list[Slot] | None = None
        self._fetched: datetime | None = None

    def prices(self) -> list[Slot]:
        now = self.clock()
        if self.sample:
            if self._prices is None:
                self._prices = sample_prices(now)
            return self._prices
        if self._prices is None or now - self._fetched > timedelta(minutes=30):
            t = self.cfg.get("tariff", {})
            self._prices = fetch_agile(t.get("region", "C"), t.get("product", "auto"), now=now)
            self._fetched = now
        return self._prices

    def local(self, t: datetime) -> str:
        return t.astimezone(self.tz).strftime("%a %H:%M")


def sample_prices(now: datetime) -> list[Slot]:
    """The bundled sample day, re-dated to start at the current half-hour."""
    slots = parse_rates(json.loads(SAMPLE.read_text()))
    first = half_hour_start(now)
    shift = first - slots[0].start
    return [Slot(s.start + shift, s.pence_per_kwh) for s in slots]


_state: State | None = None


def _s() -> State:
    if _state is None:
        raise RuntimeError("Server not initialised")
    return _state


def _parse_deadline(text: str, s: State) -> datetime:
    """Accepts 'HH:MM' (next occurrence, UK time) or an ISO datetime.

    Raises ValueError with a message the agent can act on, rather than the parser's own.
    """
    now = s.clock()
    now_local = now.astimezone(s.tz)
    text = text.strip()
    if ":" in text and len(text) <= 5:
        try:
            hh, mm = (int(x) for x in text.split(":"))
            d = now_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        except ValueError:
            raise ValueError(
                f"Deadline {text!r} isn't a valid time. Use 24-hour 'HH:MM', e.g. '07:00'."
            ) from None
        if d <= now_local:
            d += timedelta(days=1)
        return d.astimezone(timezone.utc)
    try:
        d = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(
            f"Couldn't read deadline {text!r}. Use 24-hour 'HH:MM' (e.g. '07:00' for 7am) "
            "or an ISO datetime such as '2026-12-21T07:00'."
        ) from None
    d = (d if d.tzinfo else d.replace(tzinfo=s.tz)).astimezone(timezone.utc)
    if d <= now:
        raise ValueError(f"Deadline {s.local(d)} has already passed.")
    return d


@mcp.tool()
async def get_prices(hours: int = 24) -> dict:
    """Upcoming half-hourly prices (p/kWh inc VAT), with the cheapest and dearest slots."""
    s = _s()
    try:
        prices = s.prices()
    except OSError as e:
        return {"ok": False, "error": f"Couldn't fetch prices: {e}"}
    now = s.clock()
    upcoming = [p for p in prices if p.end > now][: hours * 2]
    if not upcoming:
        return {"ok": False, "error": "No upcoming prices published yet."}
    cheap = min(upcoming, key=lambda p: p.pence_per_kwh)
    dear = max(upcoming, key=lambda p: p.pence_per_kwh)
    return {
        "ok": True,
        "source": "sample day" if s.sample else "Octopus Agile",
        "cheapest": {"at": s.local(cheap.start), "p_per_kwh": cheap.pence_per_kwh},
        "dearest": {"at": s.local(dear.start), "p_per_kwh": dear.pence_per_kwh},
        "slots": [{"at": s.local(p.start), "p_per_kwh": p.pence_per_kwh} for p in upcoming],
    }


@mcp.tool()
async def list_appliances() -> dict:
    """Loads the agent can schedule, from config."""
    return {"appliances": _s().cfg["appliances"]}


@mcp.tool()
async def plan_load(appliance: str, deadline: str, kwh: float | None = None) -> dict:
    """Find the cheapest time to run an appliance before a deadline.

    deadline: 'HH:MM' UK time (next occurrence) or an ISO datetime.
    kwh: for energy loads such as an EV, how much to add (defaults from config).
    """
    s = _s()
    spec = s.cfg["appliances"].get(appliance)
    if spec is None:
        known = ", ".join(sorted(s.cfg["appliances"]))
        return {"ok": False, "error": f"Unknown appliance {appliance!r}. Known: {known}."}
    if kwh is not None and kwh <= 0:
        return {"ok": False, "error": f"kwh must be more than 0 (got {kwh:g})."}
    if spec["kind"] == "energy":
        kwh = kwh if kwh is not None else spec.get("default_kwh")
        if kwh is None:
            return {"ok": False, "error": (
                f"{appliance} needs a kwh amount: none was given and config has no default_kwh."
            )}
    load = Load(appliance, spec["kind"], spec["power_kw"], spec.get("duration_h"), kwh)
    try:
        p = plan(load, s.prices(), s.clock(), _parse_deadline(deadline, s), str(s.tz))
    except (PlanError, OSError, ValueError) as e:
        return {"ok": False, "error": str(e)}
    pid = secrets.token_hex(3)
    s.plans[pid] = p
    return {
        "ok": True,
        "plan_id": pid,
        "runs": [{"from": s.local(a), "to": s.local(b)} for a, b in p.runs],
        "kwh": p.kwh,
        "cost_gbp": round(p.cost_p / 100, 2),
        "cost_if_started_now_gbp": round(p.cost_now_p / 100, 2),
        "saving_gbp": round(p.saving_p / 100, 2),
        "explanation": p.explanation,
    }


@mcp.tool()
async def commit_plan(plan_id: str, replace: bool = False) -> dict:
    """Schedule an agreed plan on the appliance's smart plug (dry-run in this version).

    replace: if the appliance already has a run that hasn't finished, swap it for this plan.
    Without it, commit_plan refuses rather than scheduling the appliance twice.
    """
    s = _s()
    p = s.plans.get(plan_id)
    if p is None:
        return {"ok": False, "error": "Unknown or already-committed plan id."}
    # A plan agreed to late would switch on for a window that is already partly over, so an
    # energy load could miss its kWh by the deadline. Starting within the current half-hour is
    # fine (plan_load can choose it); anything earlier means the plan is out of date.
    first = min(sl.start for sl in p.slots)
    now = s.clock()
    if first < half_hour_start(now):
        s.plans.pop(plan_id)
        return {"ok": False, "error": (
            f"This plan started at {s.local(first)}, which has already passed, so it wasn't "
            "scheduled. Run plan_load again for an up-to-date plan."
        )}
    plug = s.cfg["appliances"][p.load].get("plug", p.load)
    # Re-planning ("actually, before 9am") and committing again would otherwise leave both
    # runs on the plug: the dishwasher runs twice, the EV gets its kWh twice.
    existing = [i for i in s.actuator.scheduled()
                if i["plug"] == plug and datetime.fromisoformat(i["off_at"]) > now]
    if existing and not replace:
        when = ", ".join(f"{s.local(datetime.fromisoformat(i['on_at']))}–"
                         f"{s.local(datetime.fromisoformat(i['off_at']))}" for i in existing)
        return {"ok": False, "error": (
            f"{p.load} is already scheduled ({when}), so this plan wasn't added on top. "
            "Ask whether this plan should replace it; if so, call commit_plan again with "
            "replace=true."
        )}
    replaced = s.actuator.cancel(plug, ending_after=now) if existing else 0
    s.plans.pop(plan_id)
    s.actuator.schedule([Switch(plug, a, b) for a, b in p.runs])
    return {"ok": True, "dry_run": True, "replaced": replaced, "scheduled": [
        {"plug": plug, "on": s.local(a), "off": s.local(b)} for a, b in p.runs]}


@mcp.tool()
async def get_schedule() -> dict:
    """Everything currently scheduled."""
    s = _s()
    return {"dry_run": True, "items": [
        {"plug": i["plug"], "on": s.local(datetime.fromisoformat(i["on_at"])),
         "off": s.local(datetime.fromisoformat(i["off_at"]))} for i in s.actuator.scheduled()]}


@mcp.tool()
async def cancel(appliance: str) -> dict:
    """Cancel an appliance's runs that haven't finished yet. Finished runs stay on record."""
    s = _s()
    spec = s.cfg["appliances"].get(appliance)
    if spec is None:
        known = ", ".join(sorted(s.cfg["appliances"]))
        return {"ok": False, "error": f"Unknown appliance {appliance!r}. Known: {known}."}
    plug = spec.get("plug", appliance)
    now = s.clock()
    upcoming = [i for i in s.actuator.scheduled()
                if i["plug"] == plug and datetime.fromisoformat(i["off_at"]) > now]
    if not upcoming:
        return {"ok": True, "cancelled": 0, "runs": [],
                "note": f"{appliance} had nothing upcoming to cancel."}
    # Only unfinished runs: past ones are the record the savings report is built from.
    n = s.actuator.cancel(plug, ending_after=now)
    return {"ok": True, "cancelled": n, "runs": [
        {"on": s.local(datetime.fromisoformat(i["on_at"])),
         "off": s.local(datetime.fromisoformat(i["off_at"]))} for i in upcoming]}


def main() -> None:
    global _state
    ap = argparse.ArgumentParser(description="Home energy agent (MCP)")
    ap.add_argument("config")
    ap.add_argument("--sample", action="store_true", help="use the bundled sample day")
    args = ap.parse_args()
    cfg = yaml.safe_load(Path(args.config).read_text())
    _state = State(cfg, args.sample, DryRunActuator(Path("schedule.json")))
    mcp.run()


if __name__ == "__main__":
    main()
