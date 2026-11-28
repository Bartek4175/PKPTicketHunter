"""A watch describes which trains the user wants and how many seats they need."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from typing import Any
from zoneinfo import ZoneInfo

from pkp_ticket_hunter.koleo.models import Connection, SpecialZone, Station

POLAND_TZ = ZoneInfo("Europe/Warsaw")


class SeatingPreference(StrEnum):
    TOGETHER = "together"  # neighbouring seats: side by side, or facing each other
    SAME_COMPARTMENT = "same_compartment"  # same compartment, or the same seat bay in an open carriage
    SAME_CARRIAGE = "same_carriage"
    ANY = "any"  # seats may be scattered around the train


@dataclass(frozen=True)
class Watch:
    chat_id: int
    origin: Station
    destination: Station
    travel_date: date
    departure_from: time
    departure_to: time
    passengers: int = 1
    seating: SeatingPreference = SeatingPreference.ANY
    travel_class: int | None = 2  # None = any class
    max_travel_minutes: int | None = None
    max_changes: int | None = None
    # Special seats the passengers are entitled to (e.g. travelling with a small child).
    special_zones: frozenset[SpecialZone] = frozenset()
    # Empty = every connection matching the filters above.
    train_numbers: tuple[tuple[int, ...], ...] = field(default_factory=tuple)
    id: int | None = None

    @property
    def window_start(self) -> datetime:
        return datetime.combine(self.travel_date, self.departure_from, tzinfo=POLAND_TZ)

    @property
    def window_end(self) -> datetime:
        end = datetime.combine(self.travel_date, self.departure_to, tzinfo=POLAND_TZ)
        # "20:00-02:00" means the window crosses midnight.
        return end + timedelta(days=1) if self.departure_to <= self.departure_from else end

    def is_expired(self, now: datetime) -> bool:
        return now >= self.window_end

    def matches(self, connection: Connection) -> bool:
        if not self.window_start <= connection.departure <= self.window_end:
            return False
        if self.max_travel_minutes is not None and connection.travel_minutes > self.max_travel_minutes:
            return False
        if self.max_changes is not None and connection.changes > self.max_changes:
            return False
        return not self.train_numbers or connection.train_numbers in self.train_numbers

    def with_id(self, watch_id: int) -> Watch:
        return replace(self, id=watch_id)

    # ------------------------------------------------------------------ serialization

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("id")
        data["travel_date"] = self.travel_date.isoformat()
        data["departure_from"] = self.departure_from.strftime("%H:%M")
        data["departure_to"] = self.departure_to.strftime("%H:%M")
        data["seating"] = self.seating.value
        data["special_zones"] = sorted(zone.value for zone in self.special_zones)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any], watch_id: int | None = None) -> Watch:
        return cls(
            id=watch_id,
            chat_id=data["chat_id"],
            origin=Station(**data["origin"]),
            destination=Station(**data["destination"]),
            travel_date=date.fromisoformat(data["travel_date"]),
            departure_from=time.fromisoformat(data["departure_from"]),
            departure_to=time.fromisoformat(data["departure_to"]),
            passengers=data["passengers"],
            seating=SeatingPreference(data["seating"]),
            travel_class=data["travel_class"],
            max_travel_minutes=data["max_travel_minutes"],
            max_changes=data["max_changes"],
            special_zones=frozenset(SpecialZone(zone) for zone in data.get("special_zones", [])),
            train_numbers=tuple(tuple(numbers) for numbers in data.get("train_numbers", [])),
        )
