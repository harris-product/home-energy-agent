"""Half-hourly prices from Octopus Energy's public API (no key needed).

Agile prices for the next day are usually published around 4pm UK time.
"""

from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

API = "https://api.octopus.energy/v1"
SLOT = timedelta(minutes=30)


@dataclass(frozen=True)
class Slot:
    start: datetime  # UTC
    pence_per_kwh: float  # inc VAT

    @property
    def end(self) -> datetime:
        return self.start + SLOT


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "home-energy-agent/0.1"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def discover_agile_product() -> str:
    """Find the current import Agile product code (they're versioned, e.g. AGILE-24-10-01)."""
    data = _get(f"{API}/products/?brand=OCTOPUS_ENERGY&is_variable=true&page_size=200")
    codes = [p["code"] for p in data["results"]
             if p["code"].startswith("AGILE-") and p.get("direction", "IMPORT") == "IMPORT"
             and "OUTGOING" not in p["code"] and "FLEX" not in p["code"]]
    if not codes:
        raise LookupError("No Agile import product found in the Octopus catalogue")
    return sorted(codes)[-1]


def parse_rates(payload: dict) -> list[Slot]:
    slots = []
    for r in payload["results"]:
        if r.get("payment_method") not in (None, "DIRECT_DEBIT"):
            continue
        start = datetime.fromisoformat(r["valid_from"].replace("Z", "+00:00"))
        slots.append(Slot(start.astimezone(timezone.utc), float(r["value_inc_vat"])))
    return sorted(slots, key=lambda s: s.start)


def fetch_agile(region: str, product: str = "auto", hours: int = 36,
                now: datetime | None = None) -> list[Slot]:
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if product == "auto":
        product = discover_agile_product()
    tariff = f"E-1R-{product}-{region.upper()}"
    frm = now.replace(minute=0 if now.minute < 30 else 30, second=0, microsecond=0)
    to = frm + timedelta(hours=hours)
    url = (f"{API}/products/{product}/electricity-tariffs/{tariff}/standard-unit-rates/"
           f"?period_from={frm:%Y-%m-%dT%H:%MZ}&period_to={to:%Y-%m-%dT%H:%MZ}&page_size=1500")
    return parse_rates(_get(url))
