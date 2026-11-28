from datetime import datetime, timedelta

from pkp_ticket_hunter.formatting import release_statistics
from pkp_ticket_hunter.history import (
    SeatEvent,
    SeatEventKind,
    bucket_label,
    detect_events,
    summarize,
    take_snapshot,
)
from pkp_ticket_hunter.koleo.models import Seat, SeatMap, SeatState, SpecialZone
from pkp_ticket_hunter.storage import SeatHistoryRepository
from pkp_ticket_hunter.watches import POLAND_TZ

DEPARTURE = datetime(2026, 11, 29, 11, 5, tzinfo=POLAND_TZ)
NOW = DEPARTURE - timedelta(hours=24)


def seat_map(*seats: tuple[str, SeatState, SpecialZone | None]) -> SeatMap:
    return SeatMap(seats=tuple(Seat("13", nr, state, special_zone=zone) for nr, state, zone in seats))


def kinds(events: list[SeatEvent]) -> dict[str, SeatEventKind]:
    return {event.seat_key: event.kind for event in events}


def test_first_observation_produces_no_events():
    current = seat_map(("21", SeatState.FREE, None))
    assert detect_events({}, current, 37104, DEPARTURE, NOW) == []


def test_detects_every_kind_of_change():
    before = seat_map(
        ("11", SeatState.RESERVED, None),
        ("12", SeatState.BLOCKED, None),
        ("22", SeatState.FREE, SpecialZone.CHILD),
        ("23", SeatState.FREE, None),
        ("24", SeatState.RESERVED, None),
    )
    after = seat_map(
        ("11", SeatState.FREE, None),  # ticket returned
        ("12", SeatState.FREE, None),  # pool released
        ("22", SeatState.FREE, None),  # family zone opened to everyone
        ("23", SeatState.RESERVED, None),  # bought
        ("24", SeatState.RESERVED, None),  # unchanged
        ("31", SeatState.FREE, None),  # new carriage
    )
    events = detect_events(take_snapshot(before), after, 37104, DEPARTURE, NOW)
    assert kinds(events) == {
        "13/11": SeatEventKind.RETURNED,
        "13/12": SeatEventKind.UNBLOCKED,
        "13/22": SeatEventKind.ZONE_OPENED,
        "13/23": SeatEventKind.TAKEN,
        "13/31": SeatEventKind.CARRIAGE_ADDED,
    }


def test_buckets_highlight_the_48h_and_24h_marks():
    assert bucket_label(48.1) == "ok. 48 h"
    assert bucket_label(24.0) == "ok. 24 h"
    assert bucket_label(1.0) == "< 3 h"
    assert bucket_label(100) == "> 72 h"


def test_summary_counts_releases_and_time_until_taken():
    events = [
        SeatEvent(SeatEventKind.UNBLOCKED, 3810, DEPARTURE, "13/12", NOW),
        SeatEvent(SeatEventKind.RETURNED, 3810, DEPARTURE, "13/11", NOW),
        SeatEvent(SeatEventKind.TAKEN, 3810, DEPARTURE, "13/12", NOW + timedelta(minutes=6)),
        SeatEvent(SeatEventKind.TAKEN, 3810, DEPARTURE, "13/11", NOW + timedelta(minutes=10)),
        SeatEvent(SeatEventKind.TAKEN, 3810, DEPARTURE, "13/99", NOW + timedelta(minutes=1)),  # never released
    ]
    stats = summarize(events)
    assert stats.release_count == 2
    assert stats.train_count == 1
    assert stats.releases_by_bucket == {"ok. 24 h": 2}
    assert stats.median_minutes_free == 8
    assert "8 min" in release_statistics(stats)


def test_empty_statistics_message():
    assert "Brak danych" in release_statistics(summarize([]))


def test_repository_round_trip(tmp_path):
    repository = SeatHistoryRepository(tmp_path / "history.sqlite3")
    snapshot = take_snapshot(seat_map(("21", SeatState.FREE, SpecialZone.CHILD)))
    event = SeatEvent(SeatEventKind.RETURNED, 3810, DEPARTURE, "13/21", NOW)

    repository.save_observation("key", DEPARTURE, snapshot, [event])
    assert repository.get_snapshot("key") == snapshot
    assert repository.list_events() == [event]

    repository.delete_snapshots_departed_before(DEPARTURE + timedelta(minutes=1))
    assert repository.get_snapshot("key") == {}
    repository.close()


def test_same_seat_change_seen_through_two_connections_is_recorded_once(tmp_path):
    repository = SeatHistoryRepository(tmp_path / "history.sqlite3")
    event = SeatEvent(SeatEventKind.TAKEN, 3504, DEPARTURE, "6/105", NOW)
    repository.save_observation("connection-a", DEPARTURE, {}, [event])
    repository.save_observation("connection-b", DEPARTURE, {}, [event])
    later = SeatEvent(SeatEventKind.TAKEN, 3504, DEPARTURE, "6/105", NOW + timedelta(hours=1))
    repository.save_observation("connection-a", DEPARTURE, {}, [later])
    assert repository.list_events() == [event, later]
    repository.close()
