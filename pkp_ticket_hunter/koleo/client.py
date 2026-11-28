"""Minimal async client for the (unofficial) Koleo web API.

Endpoints were derived from the Koleo web app and the open source koleo-cli project.
They are not a public contract and may change without notice.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from pkp_ticket_hunter import __version__
from pkp_ticket_hunter.koleo.models import CarriageLayout, Connection, SeatMap, Station

logger = logging.getLogger(__name__)

API_BASE_URL = "https://api.koleo.pl/v2/main"
# Public OAuth client id of the Koleo web app.
WEB_CLIENT_ID = "83a8978d16b584621b9f9b2f7662a441f51ac39133d4441f34f08d0c79ad5042"
REFERENCE_DATA_MAX_AGE_SECONDS = 7 * 24 * 3600
COMPOSITION_CACHE_MAX_AGE_SECONDS = 6 * 3600
# Pause between consecutive API calls so we never hammer Koleo.
REQUEST_SPACING_SECONDS = 0.4


class KoleoError(RuntimeError):
    """Any failure while talking to Koleo."""


class KoleoAuthError(KoleoError):
    """Login failed (wrong credentials, account blocked, captcha...)."""


class KoleoClient:
    def __init__(self, email: str, password: str, data_dir: Path) -> None:
        self._email = email
        self._password = password
        self._token_path = data_dir / "koleo_token.json"
        self._stations_path = data_dir / "stations.json"
        self._carriage_types_path = data_dir / "carriage_types.json"
        self._carriage_layouts: dict[int, CarriageLayout] | None = None
        # (connection id, train nr, place type) -> (fetched at, {carriage nr: carriage type id})
        self._composition_cache: dict[tuple[int, int, int], tuple[float, dict[str, int]]] = {}
        self._http = httpx.AsyncClient(
            base_url=API_BASE_URL,
            timeout=httpx.Timeout(20.0),
            headers={
                "x-koleo-version": "2",
                "x-koleo-client": "Nuxt-1",
                "User-Agent": f"PKPTicketHunter/{__version__} (+https://github.com/Bartek4175/PKPTicketHunter)",
            },
        )
        self._request_lock = asyncio.Lock()
        self._last_request_at = 0.0
        self._access_token: str | None = None
        self._access_token_expires_at = 0.0

    async def close(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ public API

    async def get_stations(self) -> list[Station]:
        payload = await self._get_cached_json(self._stations_path, "/stations")
        return [
            Station.from_api(item)
            for item in payload
            if item.get("transport_mode", "rail") == "rail" and not item.get("is_group")
        ]

    async def search_connections(
        self, origin_slug: str, destination_slug: str, departure_after: datetime, direct_only: bool = False
    ) -> list[Connection]:
        """Return connections departing at or after `departure_after` (Koleo returns roughly a day ahead)."""
        params = {
            "query[date]": departure_after.strftime("%d-%m-%Y %H:%M:%S"),
            "query[start_station]": origin_slug,
            "query[end_station]": destination_slug,
            "query[only_purchasable]": "false",
            "query[only_direct]": str(direct_only).lower(),
        }
        payload = await self._request("GET", "/connections", params=params)
        return [Connection.from_api(item) for item in payload.get("connections", [])]

    async def get_seat_map(self, connection_id: int, train_nr: int, place_type_id: int) -> SeatMap:
        """Seat states of one train in one class, with plan positions where the carriage layout is known."""
        payload = await self._request(
            "GET",
            f"/seats_availability/{connection_id}/{train_nr}/{place_type_id}",
            authenticated=True,
        )
        seat_map = SeatMap.from_api(payload)
        try:
            layouts = await self._get_layouts_by_carriage(connection_id, train_nr, place_type_id)
        except KoleoError as error:
            # Positions only refine the "side by side" check, so a missing plan is not fatal.
            logger.debug("No carriage plan for train %s: %s", train_nr, error)
            return seat_map
        return seat_map.with_layouts(layouts)

    async def verify_login(self) -> None:
        """Log in eagerly so that wrong credentials are reported at startup."""
        await self._get_access_token()

    # ------------------------------------------------------------------ internals

    async def _get_layouts_by_carriage(
        self, connection_id: int, train_nr: int, place_type_id: int
    ) -> dict[str, CarriageLayout]:
        """carriage number -> layout. The train composition is fetched once per connection and class."""
        cache_key = (connection_id, train_nr, place_type_id)
        now = time.monotonic()
        cached = self._composition_cache.get(cache_key)
        if cached is None or now - cached[0] > COMPOSITION_CACHE_MAX_AGE_SECONDS:
            self._composition_cache = {
                key: entry
                for key, entry in self._composition_cache.items()
                if now - entry[0] <= COMPOSITION_CACHE_MAX_AGE_SECONDS
            }
            payload = await self._request(
                "GET", f"/train_composition/{connection_id}/{train_nr}/{place_type_id}", authenticated=True
            )
            type_by_carriage = {
                str(carriage["number"]): carriage["carriage_type_id"]
                for carriage in payload.get("carriages", [])
                if carriage.get("number")
            }
            cached = (now, type_by_carriage)
            self._composition_cache[cache_key] = cached

        if self._carriage_layouts is None:
            payload = await self._get_cached_json(self._carriage_types_path, "/carriage_types")
            self._carriage_layouts = {item["id"]: CarriageLayout.from_api(item) for item in payload}

        return {
            carriage_nr: self._carriage_layouts[type_id]
            for carriage_nr, type_id in cached[1].items()
            if type_id in self._carriage_layouts
        }

    async def _get_cached_json(self, path: Path, endpoint: str) -> Any:
        """Rarely changing reference data (stations, carriage plans) is cached on disk for a week."""
        if path.exists() and time.time() - path.stat().st_mtime < REFERENCE_DATA_MAX_AGE_SECONDS:
            return json.loads(path.read_text(encoding="utf-8"))
        payload = await self._request("GET", endpoint)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return payload

    async def _get_access_token(self, force_login: bool = False) -> str:
        if not force_login and self._access_token and time.time() < self._access_token_expires_at:
            return self._access_token
        if not force_login and self._load_cached_token():
            return self._access_token  # type: ignore[return-value]

        logger.info("Logging in to Koleo as %s", self._email)
        response = await self._http.post(
            "/oauth/token",
            json={
                "username": self._email,
                "password": self._password,
                "grant_type": "password",
                "client_id": WEB_CLIENT_ID,
            },
        )
        if response.status_code != 200:
            raise KoleoAuthError(f"Koleo login failed (HTTP {response.status_code}): {response.text[:200]}")
        token = response.json()
        # Refresh one hour before the real expiry (tokens live ~14 days).
        expires_at = token.get("created_at", time.time()) + token.get("expires_in", 3600) - 3600
        self._access_token = token["access_token"]
        self._access_token_expires_at = expires_at
        self._token_path.write_text(
            json.dumps({"access_token": self._access_token, "expires_at": expires_at}), encoding="utf-8"
        )
        return self._access_token

    def _load_cached_token(self) -> bool:
        if not self._token_path.exists():
            return False
        try:
            cached = json.loads(self._token_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        if cached.get("expires_at", 0) <= time.time():
            return False
        self._access_token = cached["access_token"]
        self._access_token_expires_at = cached["expires_at"]
        return True

    async def _request(self, method: str, path: str, *, authenticated: bool = False, **kwargs: Any) -> Any:
        for attempt in (1, 2):
            headers = {}
            if authenticated:
                token = await self._get_access_token(force_login=attempt == 2)
                headers["Authorization"] = f"Bearer {token}"
            response = await self._send(method, path, headers=headers, **kwargs)
            if response.status_code == 401 and authenticated and attempt == 1:
                logger.info("Koleo token rejected, logging in again")
                continue
            if response.status_code >= 400:
                raise KoleoError(f"{method} {path} failed with HTTP {response.status_code}: {response.text[:200]}")
            return response.json()
        raise KoleoError(f"{method} {path} kept failing authentication")

    async def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        async with self._request_lock:
            wait_seconds = self._last_request_at + REQUEST_SPACING_SECONDS - time.monotonic()
            if wait_seconds > 0:
                await asyncio.sleep(wait_seconds)
            try:
                return await self._http.request(method, path, **kwargs)
            except httpx.HTTPError as error:
                raise KoleoError(f"{method} {path} network error: {error}") from error
            finally:
                self._last_request_at = time.monotonic()
