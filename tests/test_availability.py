from pkp_ticket_hunter.availability import describe_seats, pick_seats
from pkp_ticket_hunter.koleo.models import Seat, SeatMap, SeatState
from pkp_ticket_hunter.watches import SeatingPreference


def seat(carriage: str, number: str, state: SeatState = SeatState.FREE, special: int | None = None) -> Seat:
    return Seat(carriage_nr=carriage, seat_nr=number, state=state, special_compartment_type_id=special)


def test_any_preference_takes_scattered_seats():
    free = [seat("8", "45"), seat("9", "12")]
    assert pick_seats(free, 2, SeatingPreference.ANY) == (seat("8", "45"), seat("9", "12"))


def test_not_enough_seats_returns_none():
    assert pick_seats([seat("8", "45")], 2, SeatingPreference.ANY) is None


def test_together_requires_same_compartment():
    free = [seat("8", "45"), seat("8", "51"), seat("9", "12")]
    assert pick_seats(free, 2, SeatingPreference.TOGETHER) is None

    free.append(seat("8", "46"))
    assert pick_seats(free, 2, SeatingPreference.TOGETHER) == (seat("8", "45"), seat("8", "46"))


def test_same_carriage_allows_different_compartments():
    free = [seat("8", "45"), seat("8", "51"), seat("9", "12")]
    assert pick_seats(free, 2, SeatingPreference.SAME_CARRIAGE) == (seat("8", "45"), seat("8", "51"))


def test_seat_map_skips_taken_and_special_seats_but_keeps_quiet_zone():
    seat_map = SeatMap.from_api(
        {
            "special_compartment_types": [{"id": 3, "icon": "quiet"}, {"id": 7, "icon": "wheelchair"}],
            "seats": [
                {"carriage_nr": "8", "seat_nr": "11", "state": "FREE", "special_compartment_type_id": 0},
                {"carriage_nr": "8", "seat_nr": "12", "state": "RESERVED", "special_compartment_type_id": 0},
                {"carriage_nr": "8", "seat_nr": "13", "state": "BLOCKED", "special_compartment_type_id": 0},
                {"carriage_nr": "8", "seat_nr": "14", "state": "FREE", "special_compartment_type_id": 3},
                {"carriage_nr": "8", "seat_nr": "15", "state": "FREE", "special_compartment_type_id": 7},
            ],
        }
    )
    assert [s.seat_nr for s in seat_map.free_seats()] == ["11", "14"]
    assert [s.seat_nr for s in seat_map.free_seats(include_special=True)] == ["11", "14", "15"]


def test_describe_seats_shows_placement():
    seat_map = SeatMap.from_api(
        {
            "seats": [
                {"carriage_nr": "15", "seat_nr": "77", "state": "FREE", "placement_id": 7},
                {"carriage_nr": "15", "seat_nr": "73", "state": "FREE", "placement_id": 1},
                {"carriage_nr": "15", "seat_nr": "75", "state": "FREE", "placement_id": 99},
            ]
        }
    )
    assert describe_seats(seat_map.free_seats()) == "wagon 15: 73 (okno), 75, 77 (środek)"


def test_describe_seats_groups_by_carriage():
    assert describe_seats([seat("9", "12"), seat("8", "46"), seat("8", "45")]) == "wagon 8: 45, 46; wagon 9: 12"
