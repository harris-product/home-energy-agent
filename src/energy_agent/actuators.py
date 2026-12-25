"""Turning plans into action.

The MVP ships a dry-run actuator: it records what would be switched and
when, so you can trust the plans before anything physical happens. Real
smart-plug backends (Shelly, Tapo) implement the same interface.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class Switch:
    plug: str
    on_at: datetime
    off_at: datetime

    def to_dict(self) -> dict:
        return {"plug": self.plug, "on_at": self.on_at.isoformat(),
                "off_at": self.off_at.isoformat()}


class Actuator(Protocol):
    def schedule(self, switches: list[Switch]) -> None: ...
    def scheduled(self) -> list[dict]: ...
    def cancel(self, plug: str, ending_after: datetime | None = None) -> int: ...


class DryRunActuator:
    """Writes the schedule to a JSON file instead of switching anything."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._items: list[dict] = self._load()

    def _load(self) -> list[dict]:
        if self.path and self.path.exists():
            return json.loads(self.path.read_text())
        return []

    def _save(self) -> None:
        if self.path:
            self.path.write_text(json.dumps(self._items, indent=2))

    def schedule(self, switches: list[Switch]) -> None:
        self._items.extend(s.to_dict() for s in switches)
        self._items.sort(key=lambda x: x["on_at"])
        self._save()

    def scheduled(self) -> list[dict]:
        return list(self._items)

    def cancel(self, plug: str, ending_after: datetime | None = None) -> int:
        """Remove a plug's switches. With ending_after, only those still unfinished then,
        so past runs stay on record."""
        def doomed(i: dict) -> bool:
            if i["plug"] != plug:
                return False
            return ending_after is None or datetime.fromisoformat(i["off_at"]) > ending_after

        before = len(self._items)
        self._items = [i for i in self._items if not doomed(i)]
        self._save()
        return before - len(self._items)
