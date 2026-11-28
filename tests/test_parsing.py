from datetime import date, time

import pytest

from pkp_ticket_hunter.parsing import parse_hours, parse_time_window, parse_travel_date

TODAY = date(2026, 11, 27)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("10-22", (time(10), time(22))),
        ("9:30 - 14", (time(9, 30), time(14))),
        ("16.15-24", (time(16, 15), time(23, 59))),
        ("20-2", (time(20), time(2))),
    ],
)
def test_parse_time_window(text, expected):
    assert parse_time_window(text) == expected


@pytest.mark.parametrize("text", ["", "abc", "25-26", "10-10", "10"])
def test_parse_time_window_rejects_garbage(text):
    with pytest.raises(ValueError):
        parse_time_window(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("29.11", date(2026, 11, 29)),
        ("29.11.2026", date(2026, 11, 29)),
        ("2026-11-29", date(2026, 11, 29)),
        ("3/1", date(2027, 1, 3)),  # already past this year -> next year
        ("27.11", TODAY),
    ],
)
def test_parse_travel_date(text, expected):
    assert parse_travel_date(text, TODAY) == expected


def test_parse_travel_date_rejects_past_explicit_year():
    with pytest.raises(ValueError):
        parse_travel_date("1.1.2026", TODAY)


@pytest.mark.parametrize(("text", "minutes"), [("5", 300), ("5.5", 330), ("5,5h", 330), ("5:15", 315)])
def test_parse_hours(text, minutes):
    assert parse_hours(text) == minutes


@pytest.mark.parametrize("text", ["30.02", "31.04.2027", "2027-13-01"])
def test_parse_travel_date_rejects_impossible_days_in_polish(text):
    with pytest.raises(ValueError, match="nie istnieje"):
        parse_travel_date(text, TODAY)


@pytest.mark.parametrize("text", ["inf", "nan", "-5", "0", "99", "abc", "5:75x"])
def test_parse_hours_rejects_garbage(text):
    with pytest.raises(ValueError):
        parse_hours(text)


def test_error_messages_never_echo_user_input():
    with pytest.raises(ValueError) as error:
        parse_time_window("<b>evil</b>")
    assert "evil" not in str(error.value)
