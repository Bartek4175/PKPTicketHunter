"""Background loop: periodically checks every watch and notifies when seats appear."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from pkp_ticket_hunter import formatting
from pkp_ticket_hunter.availability import SeatOffer, pick_seats
from pkp_ticket_hunter.config import Settings
from pkp_ticket_hunter.koleo.brands import place_type_ids, requires_reservation
from pkp_ticket_hunter.koleo.client import KoleoClient, KoleoError
from pkp_ticket_hunter.koleo.models import Connection, TrainLeg
from pkp_ticket_hunter.storage import WatchRepository
from pkp_ticket_hunter.watches import POLAND_TZ, Watch

logger = logging.getLogger(__name__)

TICK_SECONDS = 15
MAX_SEARCH_PAGES = 6
RETRY_AFTER_ERROR = timedelta(minutes=5)
# Moments before departure when PKP Intercity tends to release held seats
# (seats reserved for MPs, special compartments) or when cancellations pile up.
HOT_WINDOWS_BEFORE_DEPARTURE: tuple[tuple[timedelta, timedelta], ...] = (
    (timedelta(hours=48, minutes=10), timedelta(hours=47, minutes=30)),
    (timedelta(hours=24, minutes=10), timedelta(hours=23, minutes=30)),
    (timedelta(hours=3), timedelta(0)),
)

Notifier = Callable[[int, str], Awaitable[None]]


@dataclass(frozen=True)
class ConnectionStatus:
    connection: Connection
    offers: tuple[SeatOffer, ...] | None  # None = not enough seats on at least one leg

    @property
    def is_available(self) -> bool:
        return self.offers is not None


def is_hot_period(departures: list[datetime], now: datetime) -> bool:
    return any(
        departure - starts_before <= now <= departure - ends_before
        for departure in departures
        for starts_before, ends_before in HOT_WINDOWS_BEFORE_DEPARTURE
    )


class Hunter:
    def __init__(self, koleo: KoleoClient, repository: WatchRepository, notify: Notifier, settings: Settings) -> None:
        self._koleo = koleo
        self._repository = repository
        self._notify = notify
        self._normal_interval = timedelta(seconds=settings.check_interval_seconds)
        self._hot_interval = timedelta(seconds=settings.hot_check_interval_seconds)
        self._next_check_at: dict[int, datetime] = {}

    async def run_forever(self) -> None:
        logger.info("Hunter started")
        while True:
            try:
                await self._tick()
            except Exception:  # keep the loop alive no matter what
                logger.exception("Unexpected error in hunter loop")
            await asyncio.sleep(TICK_SECONDS)

    def schedule_now(self, watch_id: int) -> None:
        self._next_check_at[watch_id] = datetime.now(POLAND_TZ)

    # ------------------------------------------------------------------ checking

    async def find_connections(self, watch: Watch) -> list[Connection]:
        """All connections inside the watch's departure window that pass its filters."""
        now = datetime.now(POLAND_TZ)
        search_from = max(watch.window_start, now)
        direct_only = watch.max_changes == 0
        found: dict[str, Connection] = {}

        for _ in range(MAX_SEARCH_PAGES):
            page = await self._koleo.search_connections(
                watch.origin.slug, watch.destination.slug, search_from, direct_only
            )
            later = [connection for connection in page if connection.departure >= search_from]
            if not later:
                break
            for connection in later:
                found.setdefault(connection.key, connection)
            last_departure = max(connection.departure for connection in later)
            if last_departure >= watch.window_end:
                break
            search_from = last_departure + timedelta(minutes=1)

        return sorted(
            (connection for connection in found.values() if watch.matches(connection)),
            key=lambda connection: connection.departure,
        )

    async def check_watch(self, watch: Watch) -> list[ConnectionStatus]:
        statuses = []
        for connection in await self.find_connections(watch):
            statuses.append(ConnectionStatus(connection, await self._check_connection(watch, connection)))
        return statuses

    async def _check_connection(self, watch: Watch, connection: Connection) -> tuple[SeatOffer, ...] | None:
        offers = []
        for leg in connection.legs:
            offer = await self._check_leg(watch, connection, leg)
            if offer is None:
                return None
            offers.append(offer)
        return tuple(offers)

    async def _check_leg(self, watch: Watch, connection: Connection, leg: TrainLeg) -> SeatOffer | None:
        if not requires_reservation(leg.brand_id):
            return SeatOffer(train_nr=leg.train_nr, travel_class=None, free_seat_count=0, suggested_seats=())
        for travel_class, place_type_id in place_type_ids(leg.brand_id, watch.travel_class):
            seat_map = await self._koleo.get_seat_map(connection.id, leg.train_nr, place_type_id)
            free_seats = seat_map.free_seats()
            chosen = pick_seats(free_seats, watch.passengers, watch.seating)
            if chosen:
                return SeatOffer(
                    train_nr=leg.train_nr,
                    travel_class=travel_class,
                    free_seat_count=len(free_seats),
                    suggested_seats=chosen,
                )
        return None

    # ------------------------------------------------------------------ loop internals

    async def _tick(self) -> None:
        now = datetime.now(POLAND_TZ)
        for watch in self._repository.list_all():
            assert watch.id is not None
            if watch.is_expired(now):
                self._repository.delete(watch.id)
                self._next_check_at.pop(watch.id, None)
                await self._notify(watch.chat_id, formatting.watch_expired(watch))
                continue
            if now >= self._next_check_at.get(watch.id, now):
                await self._check_and_notify(watch, now)

    async def _check_and_notify(self, watch: Watch, now: datetime) -> None:
        assert watch.id is not None
        try:
            statuses = await self.check_watch(watch)
        except KoleoError as error:
            logger.warning("Watch %s check failed: %s", watch.id, error)
            self._next_check_at[watch.id] = now + RETRY_AFTER_ERROR
            return

        previously_available = self._repository.get_available_keys(watch.id)
        available = [status for status in statuses if status.is_available]
        newly_available = [status for status in available if status.connection.key not in previously_available]
        self._repository.set_available_keys(watch.id, {status.connection.key for status in available})

        if newly_available:
            logger.info("Watch %s: %d connection(s) became available", watch.id, len(newly_available))
            await self._notify(watch.chat_id, formatting.seats_found(watch, newly_available))

        departures = [status.connection.departure for status in statuses]
        interval = self._hot_interval if is_hot_period(departures, now) else self._normal_interval
        self._next_check_at[watch.id] = now + interval
