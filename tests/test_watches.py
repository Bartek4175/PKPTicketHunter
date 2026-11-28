from dataclasses import replace
from datetime import date, datetime, time, timedelta

from pkp_ticket_hunter.hunter import is_hot_period
from pkp_ticket_hunter.koleo.models import Connection, Station, TrainLeg
from pkp_ticket_hunter.stations import StationIndex, normalize
from pkp_ticket_hunter.watches import POLAND_TZ, SeatingPreference, Watch

KRAKOW = Station(id=80416, name="Kraków Główny", slug="krakow-glowny", popularity=100)
POZNAN = Station(id=30601, name="Poznań Główny", slug="poznan-glowny", popularity=90)


def make_watch(**overrides) -> Watch:
    defaults = dict(
        chat_id=1,
        origin=KRAKOW,
        destination=POZNAN,
        travel_date=date(2026, 11, 29),
        departure_from=time(10),
        departure_to=time(22),
    )
    return Watch(**{**defaults, **overrides})


def make_connection(departure_hour: int, travel_minutes: int = 290, changes: int = 0, train_nr: int = 3810):
    departure = datetime(2026, 11, 29, departure_hour, 41, tzinfo=POLAND_TZ)
    arrival = departure + timedelta(minutes=travel_minutes)
    leg = TrainLeg(train_nr=train_nr, full_name=f"{train_nr} KOSSAK", brand_id=28, departure=departure, arrival=arrival)
    return Connection(
        id=1,
        departure=departure,
        arrival=arrival,
        travel_minutes=travel_minutes,
        changes=changes,
        purchasable=True,
        legs=(leg,),
    )


def test_watch_filters_by_window_duration_changes_and_trains():
    watch = make_watch(max_travel_minutes=300, max_changes=0)
    assert watch.matches(make_connection(10))
    assert not watch.matches(make_connection(9))
    assert not watch.matches(make_connection(22))
    assert not watch.matches(make_connection(12, travel_minutes=301))
    assert not watch.matches(make_connection(12, changes=1))

    only_3812 = make_watch(train_numbers=((3812,),))
    assert only_3812.matches(make_connection(12, train_nr=3812))
    assert not only_3812.matches(make_connection(12, train_nr=3810))


def test_window_crossing_midnight():
    watch = make_watch(departure_from=time(20), departure_to=time(2))
    assert watch.window_end == datetime(2026, 11, 30, 2, tzinfo=POLAND_TZ)


def test_watch_round_trips_through_dict():
    watch = make_watch(passengers=3, seating=SeatingPreference.TOGETHER, train_numbers=((3504, 42),))
    assert Watch.from_dict(watch.to_dict(), watch_id=7) == watch.with_id(7)


def test_hot_period_around_48h_and_24h_before_departure():
    departure = datetime(2026, 11, 29, 12, tzinfo=POLAND_TZ)
    assert is_hot_period([departure], departure - timedelta(hours=48))
    assert is_hot_period([departure], departure - timedelta(hours=24))
    assert is_hot_period([departure], departure - timedelta(hours=1))
    assert not is_hot_period([departure], departure - timedelta(hours=30))


def test_station_search_handles_missing_diacritics_and_prefixes():
    index = StationIndex([POZNAN, KRAKOW, Station(id=1, name="Kraków Płaszów", slug="krakow-plaszow")])
    assert normalize("Łódź Fabryczna") == "lodz fabryczna"
    assert index.search("krakow glowny")[0] == KRAKOW
    assert index.search("krak gl") == [KRAKOW]
    assert index.search("krak")[0] == KRAKOW  # more popular first
    assert index.search("xyz") == []


def test_watch_repository_round_trip_and_state_cascade(tmp_path):
    from pkp_ticket_hunter.storage import WatchRepository

    repository = WatchRepository(tmp_path / "watches.sqlite3")
    saved = repository.add(make_watch(passengers=2))
    assert repository.get(saved.id) == saved
    assert repository.list_for_chat(1) == [saved]
    assert repository.list_for_chat(2) == []

    repository.set_available_keys(saved.id, {"a", "b"})
    assert repository.get_available_keys(saved.id) == {"a", "b"}
    repository.delete(saved.id)
    assert repository.get(saved.id) is None
    assert repository.get_available_keys(saved.id) == set()
    repository.close()


def test_departure_after_midnight_matches_window_crossing_midnight():
    watch = make_watch(departure_from=time(22), departure_to=time(2))
    late = make_connection(23)
    after_midnight = replace(late, departure=datetime(2026, 11, 30, 0, 36, tzinfo=POLAND_TZ))
    assert watch.matches(late)
    assert watch.matches(after_midnight)
