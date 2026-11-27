"""Parsing of free text typed by the user in the Telegram wizard."""

from __future__ import annotations

import re
from datetime import date, time

_TIME_WINDOW_PATTERN = re.compile(r"^(\d{1,2})(?:[:.](\d{2}))?\s*-\s*(\d{1,2})(?:[:.](\d{2}))?$")
_DATE_PATTERN = re.compile(r"^(\d{1,2})[./-](\d{1,2})(?:[./-](\d{2,4}))?$")
_ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _to_time(hours: str, minutes: str | None) -> time:
    hour, minute = int(hours), int(minutes or 0)
    if hour == 24 and minute == 0:
        return time(23, 59)
    return time(hour, minute)  # raises ValueError when out of range


def parse_time_window(text: str) -> tuple[time, time]:
    """'10-22', '10:30 - 22', '20-2' (crosses midnight) -> (start, end)."""
    match = _TIME_WINDOW_PATTERN.match(text.strip())
    if not match:
        raise ValueError(f"Nieprawidłowy zakres godzin: {text!r}")
    start = _to_time(match.group(1), match.group(2))
    end = _to_time(match.group(3), match.group(4))
    if start == end:
        raise ValueError("Początek i koniec zakresu są takie same")
    return start, end


def parse_travel_date(text: str, today: date) -> date:
    """'29.11', '29.11.2026', '2026-11-29'. A day/month already past this year means next year."""
    cleaned = text.strip()
    if _ISO_DATE_PATTERN.match(cleaned):
        parsed = date.fromisoformat(cleaned)
    else:
        match = _DATE_PATTERN.match(cleaned)
        if not match:
            raise ValueError(f"Nieprawidłowa data: {text!r}")
        day, month, year = int(match.group(1)), int(match.group(2)), match.group(3)
        if year:
            parsed = date(int(year) + (2000 if len(year) == 2 else 0), month, day)
        else:
            parsed = date(today.year, month, day)
            if parsed < today:
                parsed = date(today.year + 1, month, day)
    if parsed < today:
        raise ValueError("Ta data już minęła")
    return parsed


def parse_hours(text: str) -> int:
    """Max travel time typed as hours: '5', '5.5', '5,5', '5:30' -> minutes."""
    cleaned = text.strip().lower().removesuffix("h").strip()
    if ":" in cleaned:
        hours, minutes = cleaned.split(":", 1)
        total = int(hours) * 60 + int(minutes)
    else:
        total = round(float(cleaned.replace(",", ".")) * 60)
    if total <= 0:
        raise ValueError("Czas przejazdu musi być dodatni")
    return total
