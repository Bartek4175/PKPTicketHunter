"""Parsing of free text typed by the user in the Telegram wizard."""

from __future__ import annotations

import re
from datetime import date, time

_TIME_WINDOW_PATTERN = re.compile(r"^(\d{1,2})(?:[:.](\d{2}))?\s*-\s*(\d{1,2})(?:[:.](\d{2}))?$")
_DATE_PATTERN = re.compile(r"^(\d{1,2})[./-](\d{1,2})(?:[./-](\d{2,4}))?$")
_ISO_DATE_PATTERN = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_HOURS_PATTERN = re.compile(r"^(\d{1,2})(?:[.,](\d{1,2}))?$")
_HOURS_MINUTES_PATTERN = re.compile(r"^(\d{1,2}):(\d{2})$")
MAX_TRAVEL_HOURS = 48

# Messages are shown to the user as they are, so they are in Polish and never echo the input back.


def _to_time(hours: str, minutes: str | None) -> time:
    hour, minute = int(hours), int(minutes or 0)
    if hour == 24 and minute == 0:
        return time(23, 59)
    if hour > 23 or minute > 59:
        raise ValueError("Godzina musi być z zakresu 0-24")
    return time(hour, minute)


def parse_time_window(text: str) -> tuple[time, time]:
    """'10-22', '10:30 - 22', '20-2' (crosses midnight) -> (start, end)."""
    match = _TIME_WINDOW_PATTERN.match(text.strip())
    if not match:
        raise ValueError("Nieprawidłowy zakres godzin")
    start = _to_time(match.group(1), match.group(2))
    end = _to_time(match.group(3), match.group(4))
    if start == end:
        raise ValueError("Początek i koniec zakresu są takie same")
    return start, end


def parse_travel_date(text: str, today: date) -> date:
    """'29.11', '29.11.2026', '2026-11-29'. A day/month already past this year means next year."""
    cleaned = text.strip()
    if iso_match := _ISO_DATE_PATTERN.match(cleaned):
        year, month, day = (int(part) for part in iso_match.groups())
        parsed = _make_date(year, month, day)
    elif match := _DATE_PATTERN.match(cleaned):
        day, month, year_text = int(match.group(1)), int(match.group(2)), match.group(3)
        if year_text:
            parsed = _make_date(int(year_text) + (2000 if len(year_text) == 2 else 0), month, day)
        else:
            parsed = _make_date(today.year, month, day)
            if parsed < today:
                parsed = _make_date(today.year + 1, month, day)
    else:
        raise ValueError("Nieprawidłowa data")
    if parsed < today:
        raise ValueError("Ta data już minęła")
    return parsed


def _make_date(year: int, month: int, day: int) -> date:
    try:
        return date(year, month, day)
    except ValueError as error:  # e.g. 30.02
        raise ValueError("Taki dzień nie istnieje") from error


def parse_hours(text: str) -> int:
    """Max travel time typed as hours: '5', '5.5', '5,5', '5:30', '5h' -> minutes."""
    cleaned = text.strip().lower().removesuffix("h").strip()
    if match := _HOURS_MINUTES_PATTERN.match(cleaned):
        total = int(match.group(1)) * 60 + int(match.group(2))
    elif match := _HOURS_PATTERN.match(cleaned):
        total = round(float(f"{match.group(1)}.{match.group(2) or 0}") * 60)
    else:
        raise ValueError("Nieprawidłowy czas przejazdu")
    if not 0 < total <= MAX_TRAVEL_HOURS * 60:
        raise ValueError(f"Czas przejazdu musi być między 0 a {MAX_TRAVEL_HOURS} h")
    return total
