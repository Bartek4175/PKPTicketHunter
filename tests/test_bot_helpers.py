import pytest

from pkp_ticket_hunter.bot import SEATING_PRESETS, split_message
from pkp_ticket_hunter.config import ConfigError, parse_chat_ids
from pkp_ticket_hunter.formatting import format_changes
from pkp_ticket_hunter.watches import SeatingPreference


def test_split_message_respects_the_limit_and_never_returns_empty_chunks():
    text = "\n".join(["a" * 30] * 10)
    chunks = split_message(text, chunk_size=100)
    assert all(0 < len(chunk) <= 100 for chunk in chunks)
    assert "\n".join(chunks).replace("\n", "") == text.replace("\n", "")


def test_split_message_hard_wraps_an_overlong_line():
    chunks = split_message("x" * 250, chunk_size=100)
    assert [len(chunk) for chunk in chunks] == [100, 100, 50]


def test_split_message_of_short_text_is_one_chunk():
    assert split_message("ok") == ["ok"]


@pytest.mark.parametrize(
    ("changes", "expected"),
    [(0, "bezpośredni"), (1, "1 przesiadka"), (2, "2 przesiadki"), (5, "5 przesiadek"), (12, "12 przesiadek")],
)
def test_changes_use_polish_plurals(changes, expected):
    assert format_changes(changes) == expected


def test_seating_buttons_cover_every_preference():
    assert {preference for _, preference in SEATING_PRESETS} == set(SeatingPreference)
    assert dict((preference, label) for label, preference in SEATING_PRESETS)[SeatingPreference.TOGETHER] == (
        "Obok siebie"
    )


def test_chat_ids_parsing():
    assert parse_chat_ids("1, 2,3") == frozenset({1, 2, 3})
    with pytest.raises(ConfigError):
        parse_chat_ids(",")
    with pytest.raises(ConfigError):
        parse_chat_ids("abc")
