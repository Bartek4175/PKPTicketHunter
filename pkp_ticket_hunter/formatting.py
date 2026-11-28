"""User facing Telegram messages (Polish, HTML parse mode)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from html import escape

from pkp_ticket_hunter.availability import ConnectionStatus, SeatOffer, describe_seats
from pkp_ticket_hunter.history import HOURS_BEFORE_DEPARTURE_BUCKETS, ReleaseStatistics
from pkp_ticket_hunter.koleo.brands import brand_label
from pkp_ticket_hunter.koleo.models import Connection, TrainLeg
from pkp_ticket_hunter.watches import SeatingPreference, Watch

WEEKDAYS = ("pn", "wt", "śr", "czw", "pt", "sob", "nd")
SEATING_LABELS = {
    SeatingPreference.TOGETHER: "obok siebie",
    SeatingPreference.SAME_COMPARTMENT: "w jednym przedziale / boksie",
    SeatingPreference.SAME_CARRIAGE: "w jednym wagonie",
    SeatingPreference.ANY: "mogą być osobno",
}


def format_date(value: date) -> str:
    return f"{WEEKDAYS[value.weekday()]} {value:%d.%m}"


def format_duration(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    return f"{hours}h {rest:02d}m" if hours else f"{rest}m"


def polish_plural(count: int, one: str, few: str, many: str) -> str:
    """Polish noun form for a count: 1 przesiadka, 2 przesiadki, 5 przesiadek, 22 przesiadki."""
    if count == 1:
        return one
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return few
    return many


def format_changes(changes: int) -> str:
    if changes == 0:
        return "bezpośredni"
    return f"{changes} {polish_plural(changes, 'przesiadka', 'przesiadki', 'przesiadek')}"


def leg_name(leg: TrainLeg) -> str:
    label = brand_label(leg.brand_id)
    return escape(f"{label} {leg.full_name}" if label else leg.full_name)


def koleo_purchase_url(connection: Connection) -> str:
    """Koleo's ticket options page for exactly this connection - the first step of buying."""
    return f"https://koleo.pl/traveloptions/{connection.id}"


def koleo_search_url(watch: Watch, departure: datetime) -> str:
    return (
        f"https://koleo.pl/rozklad-pkp/{watch.origin.slug}/{watch.destination.slug}/{departure:%d-%m-%Y_%H:%M}/all/all"
    )


def purchase_links(watch: Watch, connection: Connection) -> str:
    return (
        f'   👉 <a href="{koleo_purchase_url(connection)}">Kup w Koleo</a>'
        f' · <a href="{koleo_search_url(watch, connection.departure)}">rozkład</a>'
    )


def describe_watch(watch: Watch) -> str:
    lines = [
        f"<b>{escape(watch.origin.name)} → {escape(watch.destination.name)}</b>",
        f"📅 {format_date(watch.travel_date)}, odjazd {watch.departure_from:%H:%M}-{watch.departure_to:%H:%M}",
    ]
    filters = []
    if watch.max_travel_minutes:
        filters.append(f"max {format_duration(watch.max_travel_minutes)} jazdy")
    if watch.max_changes is not None:
        filters.append("tylko bezpośrednie" if watch.max_changes == 0 else f"max {format_changes(watch.max_changes)}")
    filters.append(f"klasa {watch.travel_class}" if watch.travel_class else "dowolna klasa")
    lines.append("⚙️ " + ", ".join(filters))
    people = f"👥 {watch.passengers} os."
    if watch.passengers > 1:
        people += f", {SEATING_LABELS[watch.seating]}"
    lines.append(people)
    if watch.special_zones:
        lines.append("🎟 także miejsca: " + ", ".join(sorted(zone.label for zone in watch.special_zones)))
    if watch.train_numbers:
        trains = ", ".join("+".join(map(str, numbers)) for numbers in watch.train_numbers)
        lines.append(f"🚆 tylko pociągi: {trains}")
    return "\n".join(lines)


def connection_line(connection: Connection) -> str:
    trains = " + ".join(leg_name(leg) for leg in connection.legs)
    return (
        f"<b>{connection.departure:%H:%M} → {connection.arrival:%H:%M}</b> "
        f"({format_duration(connection.travel_minutes)}, {format_changes(connection.changes)})\n   {trains}"
    )


def offer_line(offer: SeatOffer) -> str:
    if not offer.needs_reservation:
        return f"   • {offer.train_nr}: bez rezerwacji miejsc"
    free = offer.free_seat_count
    return (
        f"   • {offer.train_nr} kl. {offer.travel_class}: {free} {polish_plural(free, 'wolne', 'wolne', 'wolnych')}, "
        f"np. {describe_seats(offer.suggested_seats)}"
    )


def seats_found(watch: Watch, statuses: Sequence[ConnectionStatus]) -> str:
    parts = [f"🎉 <b>Zwolniły się miejsca!</b> (obserwacja #{watch.id})", describe_watch(watch), ""]
    for status in statuses:
        parts.append(connection_line(status.connection))
        parts.extend(offer_line(offer) for offer in status.offers or ())
        parts.append(purchase_links(watch, status.connection) + "\n")
    parts.append("Kupuj szybko - ktoś inny też może polować 😉")
    return "\n".join(parts)


def status_report(watch: Watch, statuses: Sequence[ConnectionStatus]) -> str:
    parts = [f"<b>Obserwacja #{watch.id}</b>", describe_watch(watch), ""]
    if not statuses:
        parts.append("Brak połączeń pasujących do filtrów.")
    if any(status.check_failed for status in statuses):
        parts.append("⚠️ = nie udało się sprawdzić w Koleo, spróbuję ponownie.\n")
    for status in statuses:
        icon = "⚠️" if status.check_failed else "✅" if status.is_available else "❌"
        parts.append(f"{icon} {connection_line(status.connection)}")
        parts.extend(offer_line(offer) for offer in status.offers or ())
        if status.is_available:
            parts.append(purchase_links(watch, status.connection))
    return "\n".join(parts)


def watch_expired(watch: Watch) -> str:
    return f"⌛ Obserwacja #{watch.id} wygasła (okno odjazdów minęło) i została usunięta.\n\n{describe_watch(watch)}"


def release_statistics(stats: ReleaseStatistics) -> str:
    if not stats.release_count:
        return "📊 Brak danych o zwolnieniach.\nHistoria zbiera się sama podczas obserwacji - zajrzyj tu za kilka dni."
    lines = [
        "📊 <b>Kiedy zwalniają się miejsca</b>",
        f"{stats.release_count} zwolnień w {stats.train_count} kursach pociągów\n",
        "<b>Przed odjazdem:</b>",
    ]
    peak = max(stats.releases_by_bucket.values())
    for _, label in HOURS_BEFORE_DEPARTURE_BUCKETS:
        count = stats.releases_by_bucket.get(label, 0)
        if count:
            bar = "▇" * max(1, round(count / peak * 12))
            lines.append(f"<code>{label:>9}</code> {bar} {count}")
    lines.append("\n<b>Skąd:</b>")
    lines.extend(f"• {kind.label}: {count}" for kind, count in stats.releases_by_kind.most_common())
    if stats.median_minutes_free is not None:
        lines.append(f"\n⏱ Zwolnione miejsce znika zwykle po <b>{stats.median_minutes_free:.0f} min</b>.")
    return "\n".join(lines)
