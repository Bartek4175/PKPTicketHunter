"""Decide whether a train has enough free seats for a group, honouring the seating preference."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable
from dataclasses import dataclass

from pkp_ticket_hunter.koleo.models import Seat
from pkp_ticket_hunter.watches import SeatingPreference


@dataclass(frozen=True)
class SeatOffer:
    """Seats on one train leg that satisfy the watch."""

    train_nr: int
    travel_class: int | None  # None for legs without compulsory reservation
    free_seat_count: int
    suggested_seats: tuple[Seat, ...]

    @property
    def needs_reservation(self) -> bool:
        return self.travel_class is not None


def _seat_sort_key(seat: Seat) -> tuple[int, str, int, str]:
    carriage = int(seat.carriage_nr) if seat.carriage_nr.isdigit() else 0
    number = int(seat.seat_nr) if seat.seat_nr.isdigit() else 0
    return carriage, seat.carriage_nr, number, seat.seat_nr


def _seats_from_largest_group(
    seats: Iterable[Seat], passengers: int, group_key: Callable[[Seat], Hashable]
) -> tuple[Seat, ...] | None:
    groups: dict[Hashable, list[Seat]] = defaultdict(list)
    for seat in sorted(seats, key=_seat_sort_key):
        groups[group_key(seat)].append(seat)
    # Take seats from the group with the most free places - the roomiest compartment or carriage.
    best = max(groups.values(), key=len, default=[])
    return tuple(best[:passengers]) if len(best) >= passengers else None


def pick_seats(free_seats: list[Seat], passengers: int, preference: SeatingPreference) -> tuple[Seat, ...] | None:
    """Return seats for the whole group, or None when the preference cannot be met."""
    if len(free_seats) < passengers:
        return None
    if preference is SeatingPreference.TOGETHER:
        return _seats_from_largest_group(free_seats, passengers, lambda seat: seat.group_key)
    if preference is SeatingPreference.SAME_CARRIAGE:
        return _seats_from_largest_group(free_seats, passengers, lambda seat: seat.carriage_nr)
    return tuple(sorted(free_seats, key=_seat_sort_key)[:passengers])


def describe_seats(seats: Iterable[Seat]) -> str:
    """'wagon 8: 45 (okno), 46 (korytarz); wagon 9: 12'"""
    by_carriage: dict[str, list[str]] = defaultdict(list)
    for seat in sorted(seats, key=_seat_sort_key):
        by_carriage[seat.carriage_nr].append(seat.label)
    return "; ".join(f"wagon {carriage}: {', '.join(numbers)}" for carriage, numbers in by_carriage.items())
