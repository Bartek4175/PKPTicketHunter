import asyncio
from datetime import datetime, time, timedelta
from pathlib import Path

import pytest

from pkp_ticket_hunter.availability import ConnectionStatus
from pkp_ticket_hunter.config import Settings
from pkp_ticket_hunter.hunter import Hunter, available_keys_after_check
from pkp_ticket_hunter.koleo.client import KoleoError
from pkp_ticket_hunter.koleo.models import Connection, Seat, SeatMap, SeatState, Station, TrainLeg
from pkp_ticket_hunter.storage import SeatHistoryRepository, WatchRepository
from pkp_ticket_hunter.watches import POLAND_TZ, Watch

ALLOWED_CHAT = 1
KRAKOW = Station(id=80416, name="Kraków Główny", slug="krakow-glowny")
POZNAN = Station(id=30601, name="Poznań Główny", slug="poznan-glowny")
WARSZAWA = Station(id=33605, name="Warszawa Centralna", slug="warszawa-centralna")
DEPARTURE = (datetime.now(POLAND_TZ) + timedelta(days=3)).replace(hour=12, minute=0, second=0, microsecond=0)


def make_connection(connection_id: int = 1, train_nr: int = 3810) -> Connection:
    arrival = DEPARTURE + timedelta(hours=5)
    leg = TrainLeg(train_nr=train_nr, full_name=str(train_nr), brand_id=28, departure=DEPARTURE, arrival=arrival)
    return Connection(
        id=connection_id,
        departure=DEPARTURE,
        arrival=arrival,
        travel_minutes=300,
        changes=0,
        purchasable=True,
        legs=(leg,),
    )


def seat_map(free: bool) -> SeatMap:
    return SeatMap(seats=(Seat("8", "45", SeatState.FREE if free else SeatState.RESERVED),))


class FakeKoleo:
    """Stands in for KoleoClient: one connection per route, seat state controlled by the test."""

    def __init__(self) -> None:
        self.seats_free = True
        self.failing_routes: dict[str, Exception] = {}

    async def search_connections(self, origin_slug, destination_slug, departure_after, direct_only=False):
        if error := self.failing_routes.get(origin_slug):
            raise error
        return [make_connection()]

    async def get_seat_map(self, connection_id, train_nr, place_type_id):
        return seat_map(self.seats_free)


class Notifications:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []
        self.fail_next = False

    async def __call__(self, chat_id: int, text: str) -> None:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("Telegram is down")
        self.sent.append((chat_id, text))


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Retry immediately so each check_due_watches() call in a test is a real check.
    monkeypatch.setattr("pkp_ticket_hunter.hunter.RETRY_AFTER_ERROR", timedelta(0))
    settings = Settings(
        telegram_token="test",
        allowed_chat_ids=frozenset({ALLOWED_CHAT}),
        koleo_email="test@example.com",
        koleo_password="test",
        data_dir=tmp_path,
        check_interval_seconds=0,
        hot_check_interval_seconds=0,
        log_level="INFO",
    )
    watches = WatchRepository(tmp_path / "test.sqlite3")
    seat_history = SeatHistoryRepository(tmp_path / "test.sqlite3")
    koleo, notifications = FakeKoleo(), Notifications()
    hunter = Hunter(koleo, watches, seat_history, notifications, settings)  # type: ignore[arg-type]
    yield hunter, koleo, watches, notifications
    watches.close()
    seat_history.close()


def add_watch(watches: WatchRepository, origin: Station = KRAKOW, chat_id: int = ALLOWED_CHAT) -> Watch:
    return watches.add(
        Watch(
            chat_id=chat_id,
            origin=origin,
            destination=POZNAN,
            travel_date=DEPARTURE.date(),
            departure_from=time(10),
            departure_to=time(22),
        )
    )


def test_notifies_once_when_seats_appear(setup):
    hunter, koleo, watches, notifications = setup
    add_watch(watches)

    koleo.seats_free = False
    asyncio.run(hunter.check_due_watches())
    assert notifications.sent == []

    koleo.seats_free = True
    asyncio.run(hunter.check_due_watches())
    asyncio.run(hunter.check_due_watches())
    assert len(notifications.sent) == 1
    assert "Zwolniły się miejsca" in notifications.sent[0][1]


def test_failed_notification_is_retried_on_next_check(setup):
    hunter, _koleo, watches, notifications = setup
    add_watch(watches)

    notifications.fail_next = True
    asyncio.run(hunter.check_due_watches())
    assert notifications.sent == []

    asyncio.run(hunter.check_due_watches())
    assert len(notifications.sent) == 1


def test_one_broken_watch_does_not_starve_the_others(setup):
    hunter, koleo, watches, notifications = setup
    add_watch(watches, origin=KRAKOW)
    add_watch(watches, origin=WARSZAWA)
    koleo.failing_routes["krakow-glowny"] = ValueError("unexpected bug")

    asyncio.run(hunter.check_due_watches())
    assert len(notifications.sent) == 1  # the Warszawa watch still got checked


def test_chats_removed_from_the_allow_list_get_no_service(setup):
    hunter, _koleo, watches, notifications = setup
    add_watch(watches, chat_id=999)

    asyncio.run(hunter.check_due_watches())
    assert notifications.sent == []


def test_koleo_error_on_search_is_tolerated(setup):
    hunter, koleo, watches, notifications = setup
    add_watch(watches)
    koleo.failing_routes["krakow-glowny"] = KoleoError("HTTP 503")

    asyncio.run(hunter.check_due_watches())
    assert notifications.sent == []


def test_failed_connection_check_keeps_previous_answer():
    connection = make_connection()
    failed = [ConnectionStatus(connection, offers=None, check_failed=True)]
    assert available_keys_after_check(failed, {connection.key}) == {connection.key}
    assert available_keys_after_check(failed, set()) == set()

    sold_out = [ConnectionStatus(connection, offers=None)]
    assert available_keys_after_check(sold_out, {connection.key}) == set()
