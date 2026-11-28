"""Seat history: notice when seats free up or get taken, so release patterns can be learned over time."""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from pkp_ticket_hunter.koleo.models import SeatMap, SeatState


class SeatEventKind(StrEnum):
    RETURNED = "returned"  # reserved -> free: somebody returned a ticket
    UNBLOCKED = "unblocked"  # blocked -> free: the carrier released a held pool
    ZONE_OPENED = "zone_opened"  # a special seat (e.g. for families) became an ordinary one
    CARRIAGE_ADDED = "carriage_added"  # a free seat that did not exist before
    TAKEN = "taken"  # free -> gone

    @property
    def is_release(self) -> bool:
        return self is not SeatEventKind.TAKEN

    @property
    def label(self) -> str:
        return _EVENT_LABELS[self]


_EVENT_LABELS = {
    SeatEventKind.RETURNED: "zwroty biletów",
    SeatEventKind.UNBLOCKED: "odblokowane pule",
    SeatEventKind.ZONE_OPENED: "otwarte miejsca specjalne",
    SeatEventKind.CARRIAGE_ADDED: "dostawione wagony",
    SeatEventKind.TAKEN: "zajęte",
}

# Snapshot of one train in one class: seat key -> (state, special zone or "").
SeatSnapshot = dict[str, tuple[str, str]]


@dataclass(frozen=True)
class SeatEvent:
    kind: SeatEventKind
    train_nr: int
    departure: datetime
    seat_key: str
    observed_at: datetime

    @property
    def hours_before_departure(self) -> float:
        return (self.departure - self.observed_at).total_seconds() / 3600


def take_snapshot(seat_map: SeatMap) -> SeatSnapshot:
    return {
        seat.key: (seat.state.value, seat.special_zone.value if seat.special_zone else "") for seat in seat_map.seats
    }


def _release_kind(previous: tuple[str, str]) -> SeatEventKind:
    previous_state, previous_zone = previous
    if previous_state == SeatState.BLOCKED:
        return SeatEventKind.UNBLOCKED
    if previous_state == SeatState.RESERVED:
        return SeatEventKind.RETURNED
    return SeatEventKind.ZONE_OPENED if previous_zone else SeatEventKind.RETURNED


def detect_events(
    previous: SeatSnapshot, current: SeatMap, train_nr: int, departure: datetime, observed_at: datetime
) -> list[SeatEvent]:
    """Compare a fresh seat map with the previous snapshot of the same train, class and route."""
    if not previous:
        return []  # first look at this train: nothing to compare with

    def is_open(entry: tuple[str, str]) -> bool:
        return entry[0] == SeatState.FREE and not entry[1]

    events = []
    for seat in current.seats:
        before = previous.get(seat.key)
        kind: SeatEventKind | None = None
        if before is None:
            kind = SeatEventKind.CARRIAGE_ADDED if seat.is_open_to_everyone else None
        elif seat.is_open_to_everyone and not is_open(before):
            kind = _release_kind(before)
        elif not seat.is_open_to_everyone and is_open(before):
            kind = SeatEventKind.TAKEN
        if kind:
            events.append(SeatEvent(kind, train_nr, departure, seat.key, observed_at))
    return events


# ---------------------------------------------------------------------- statistics

# (upper bound in hours before departure, label); checked in order.
HOURS_BEFORE_DEPARTURE_BUCKETS: tuple[tuple[float, str], ...] = (
    (3, "< 3 h"),
    (12, "3-12 h"),
    (23.5, "12-24 h"),
    (24.5, "ok. 24 h"),
    (47.5, "24-48 h"),
    (48.5, "ok. 48 h"),
    (72, "48-72 h"),
    (float("inf"), "> 72 h"),
)


def bucket_label(hours_before_departure: float) -> str:
    return next(label for upper, label in HOURS_BEFORE_DEPARTURE_BUCKETS if hours_before_departure < upper)


@dataclass(frozen=True)
class ReleaseStatistics:
    release_count: int
    train_count: int
    releases_by_kind: Counter[SeatEventKind]
    releases_by_bucket: Counter[str]
    median_minutes_free: float | None  # how long a released seat stayed free before someone took it


def summarize(events: Iterable[SeatEvent]) -> ReleaseStatistics:
    """Events must be ordered by observation time."""
    releases_by_kind: Counter[SeatEventKind] = Counter()
    releases_by_bucket: Counter[str] = Counter()
    released_at: dict[tuple[int, datetime, str], datetime] = {}
    minutes_free: list[float] = []
    trains: set[tuple[int, datetime]] = set()

    for event in events:
        seat_id = (event.train_nr, event.departure, event.seat_key)
        trains.add((event.train_nr, event.departure))
        if event.kind.is_release:
            releases_by_kind[event.kind] += 1
            releases_by_bucket[bucket_label(event.hours_before_departure)] += 1
            released_at[seat_id] = event.observed_at
        elif seat_id in released_at:
            minutes_free.append((event.observed_at - released_at.pop(seat_id)).total_seconds() / 60)

    return ReleaseStatistics(
        release_count=sum(releases_by_kind.values()),
        train_count=len(trains),
        releases_by_kind=releases_by_kind,
        releases_by_bucket=releases_by_bucket,
        median_minutes_free=statistics.median(minutes_free) if minutes_free else None,
    )


def snapshot_key(connection_key: str, train_nr: int, place_type_id: int) -> str:
    """Seat states depend on the travelled segment, so a snapshot is tied to the connection, not just the train."""
    return f"{connection_key}|{train_nr}|{place_type_id}"
