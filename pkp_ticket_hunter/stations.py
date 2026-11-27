"""Fuzzy station lookup so the user can type "krakow gl" instead of an exact name."""

from __future__ import annotations

import unicodedata

from pkp_ticket_hunter.koleo.models import Station

# "ł" has no Unicode decomposition, so it must be mapped by hand.
_EXTRA_TRANSLITERATION = str.maketrans({"ł": "l", "Ł": "l"})


def normalize(text: str) -> str:
    """Lowercase, strip Polish diacritics and punctuation: 'Kraków Główny' -> 'krakow glowny'."""
    decomposed = unicodedata.normalize("NFKD", text.translate(_EXTRA_TRANSLITERATION))
    without_accents = "".join(char for char in decomposed if not unicodedata.combining(char))
    cleaned = "".join(char if char.isalnum() else " " for char in without_accents.lower())
    return " ".join(cleaned.split())


class StationIndex:
    def __init__(self, stations: list[Station]) -> None:
        self._entries = [(normalize(station.name), station) for station in stations]

    def search(self, query: str, limit: int = 5) -> list[Station]:
        query_words = normalize(query).split()
        if not query_words:
            return []

        scored: list[tuple[int, int, Station]] = []
        for normalized_name, station in self._entries:
            name_words = normalized_name.split()
            # Every query word must be a prefix of some word in the name ("krak gl" -> "krakow glowny").
            if not all(any(word.startswith(part) for word in name_words) for part in query_words):
                continue
            joined_query = " ".join(query_words)
            if normalized_name == joined_query:
                rank = 0
            elif normalized_name.startswith(joined_query):
                rank = 1
            else:
                rank = 2
            scored.append((rank, -station.popularity, station))

        scored.sort(key=lambda item: (item[0], item[1]))
        return [station for _, _, station in scored[:limit]]
