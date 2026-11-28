"""Typed views of the Koleo API responses that the hunter actually uses."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import IntEnum, StrEnum
from typing import Any


class SeatState(StrEnum):
    FREE = "FREE"
    RESERVED = "RESERVED"
    BLOCKED = "BLOCKED"


class SeatPlacement(IntEnum):
    WINDOW = 1
    AISLE = 2
    MIDDLE = 7

    @property
    def label(self) -> str:
        return {SeatPlacement.WINDOW: "okno", SeatPlacement.AISLE: "korytarz", SeatPlacement.MIDDLE: "środek"}[self]

    @classmethod
    def from_api(cls, placement_id: int | None) -> SeatPlacement | None:
        try:
            return cls(placement_id) if placement_id is not None else None
        except ValueError:  # placement types we do not know yet are simply not shown
            return None


@dataclass(frozen=True)
class Station:
    id: int
    name: str
    slug: str
    popularity: int = 0

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> Station:
        return cls(
            id=payload["id"],
            name=payload["name"],
            slug=payload["name_slug"],
            popularity=payload.get("hits") or 0,
        )


@dataclass(frozen=True)
class TrainLeg:
    train_nr: int
    full_name: str
    brand_id: int
    departure: datetime
    arrival: datetime

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> TrainLeg:
        return cls(
            train_nr=payload["train_nr"],
            full_name=(payload.get("train_full_name") or str(payload["train_nr"])).strip(),
            brand_id=payload["brand_id"],
            departure=datetime.fromisoformat(payload["departure"]),
            arrival=datetime.fromisoformat(payload["arrival"]),
        )


@dataclass(frozen=True)
class Connection:
    id: int
    departure: datetime
    arrival: datetime
    travel_minutes: int
    changes: int
    purchasable: bool
    legs: tuple[TrainLeg, ...]

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> Connection:
        return cls(
            id=payload["id"],
            departure=datetime.fromisoformat(payload["departure"]),
            arrival=datetime.fromisoformat(payload["arrival"]),
            travel_minutes=payload["travel_time"],
            changes=payload["changes"],
            purchasable=payload.get("purchasable", True),
            legs=tuple(TrainLeg.from_api(train) for train in payload["trains"]),
        )

    @property
    def key(self) -> str:
        """Identifier that stays stable between searches (Koleo connection ids may change)."""
        train_numbers = "+".join(str(leg.train_nr) for leg in self.legs)
        return f"{self.departure.isoformat()}|{train_numbers}"

    @property
    def train_numbers(self) -> tuple[int, ...]:
        return tuple(leg.train_nr for leg in self.legs)


@dataclass(frozen=True)
class SeatPosition:
    """Where a seat is drawn on Koleo's carriage plan (top view, arbitrary units)."""

    x: int
    y: int
    # Vertical distance between two seats on the same bench in this carriage; a bigger gap is an aisle.
    bench_pitch: int


@dataclass(frozen=True)
class CarriageLayout:
    carriage_type_id: int
    positions: dict[str, SeatPosition]

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> CarriageLayout:
        # Some catalogue entries lack coordinates; those seats simply stay without a position.
        coordinates = {
            str(seat["nr"]): (seat["x"], seat["y"])
            for seat in payload.get("seats", [])
            if seat.get("x") is not None and seat.get("y") is not None
        }
        bench_pitch = _smallest_vertical_gap(list(coordinates.values()))
        return cls(
            carriage_type_id=payload["id"],
            positions={nr: SeatPosition(x, y, bench_pitch) for nr, (x, y) in coordinates.items()},
        )


# Seats whose x differs by at most this much are drawn in the same column.
SAME_LINE_TOLERANCE = 10


def _smallest_vertical_gap(coordinates: list[tuple[int, int]]) -> int:
    gaps = [
        abs(y1 - y2)
        for index, (x1, y1) in enumerate(coordinates)
        for x2, y2 in coordinates[index + 1 :]
        if abs(x1 - x2) <= SAME_LINE_TOLERANCE and y1 != y2
    ]
    return min(gaps, default=0)


@dataclass(frozen=True)
class Seat:
    carriage_nr: str
    seat_nr: str
    state: SeatState
    special_compartment_type_id: int | None
    placement: SeatPlacement | None = None
    position: SeatPosition | None = None  # None when the carriage plan is unknown

    @property
    def group_key(self) -> tuple[str, str]:
        """Seats sharing all digits but the last sit in the same compartment or row on PKP Intercity."""
        return self.carriage_nr, self.seat_nr[:-1]

    @property
    def label(self) -> str:
        """'73 (środek)' - the seat number with its placement when Koleo reports one."""
        return f"{self.seat_nr} ({self.placement.label})" if self.placement else self.seat_nr


@dataclass(frozen=True)
class SeatMap:
    seats: tuple[Seat, ...]
    # Special compartment type ids that ordinary passengers may book (e.g. the quiet zone).
    bookable_special_type_ids: frozenset[int]

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> SeatMap:
        bookable_special_ids = frozenset(
            special_type["id"]
            for special_type in payload.get("special_compartment_types", [])
            if special_type.get("icon") == "quiet"
        )
        seats = tuple(
            Seat(
                carriage_nr=str(seat["carriage_nr"]),
                seat_nr=str(seat["seat_nr"]),
                state=SeatState(seat["state"]),
                special_compartment_type_id=seat.get("special_compartment_type_id") or None,
                placement=SeatPlacement.from_api(seat.get("placement_id")),
            )
            for seat in payload.get("seats", [])
        )
        return cls(seats=seats, bookable_special_type_ids=bookable_special_ids)

    def with_layouts(self, layouts_by_carriage: dict[str, CarriageLayout]) -> SeatMap:
        """Attach plan positions to the seats of carriages whose layout is known."""

        def locate(seat: Seat) -> Seat:
            layout = layouts_by_carriage.get(seat.carriage_nr)
            position = layout.positions.get(seat.seat_nr) if layout else None
            return replace(seat, position=position) if position else seat

        return replace(self, seats=tuple(locate(seat) for seat in self.seats))

    def free_seats(self, include_special: bool = False) -> list[Seat]:
        return [
            seat
            for seat in self.seats
            if seat.state is SeatState.FREE
            and (
                include_special
                or seat.special_compartment_type_id is None
                or seat.special_compartment_type_id in self.bookable_special_type_ids
            )
        ]
