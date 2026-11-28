"""Telegram interface: a button driven wizard for creating watches plus a few management commands."""

from __future__ import annotations

import asyncio
import logging
import warnings
from datetime import date, datetime, timedelta
from enum import IntEnum, auto
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)
from telegram.warnings import PTBUserWarning

from pkp_ticket_hunter import formatting
from pkp_ticket_hunter.config import Settings
from pkp_ticket_hunter.history import summarize
from pkp_ticket_hunter.hunter import Hunter
from pkp_ticket_hunter.koleo.client import KoleoClient, KoleoError
from pkp_ticket_hunter.koleo.models import Connection, SpecialZone, Station
from pkp_ticket_hunter.parsing import parse_hours, parse_time_window, parse_travel_date
from pkp_ticket_hunter.stations import StationIndex
from pkp_ticket_hunter.storage import SeatHistoryRepository, WatchRepository
from pkp_ticket_hunter.watches import POLAND_TZ, SeatingPreference, Watch

logger = logging.getLogger(__name__)

# Callback queries inside a per-chat conversation are intended; silence PTB's generic hint about it.
warnings.filterwarnings("ignore", category=PTBUserWarning, message=".*per_message.*")

TELEGRAM_MESSAGE_LIMIT = 4000
MAX_TRAIN_BUTTONS = 24
DATE_BUTTON_DAYS = 8

TIME_WINDOW_PRESETS = (
    ("Cały dzień", "00:00-23:59"),
    ("Rano 5-12", "05:00-12:00"),
    ("Popołudnie 12-18", "12:00-18:00"),
    ("Wieczór 16-24", "16:00-23:59"),
    ("10-22", "10:00-22:00"),
)
DURATION_PRESETS = (("Bez limitu", 0), ("do 5h", 300), ("do 6h", 360), ("do 7h", 420))
CHANGES_PRESETS = (("Tylko bezpośrednie", "0"), ("Max 1 przesiadka", "1"), ("Dowolnie", "any"))
CLASS_PRESETS = (("Klasa 2", "2"), ("Klasa 1", "1"), ("Dowolna", "any"))
SEATING_PRESETS = (
    ("Obok siebie", SeatingPreference.TOGETHER),
    ("W jednym przedziale / boksie", SeatingPreference.SAME_COMPARTMENT),
    ("W jednym wagonie", SeatingPreference.SAME_CARRIAGE),
    ("Mogą być osobno", SeatingPreference.ANY),
)
SPECIAL_ZONE_PRESETS = (
    ("👶 Z dzieckiem do 6 lat / w ciąży", SpecialZone.CHILD),
    ("♿ Osoba z niepełnosprawnością (nie na wózku)", SpecialZone.REDUCED_MOBILITY),
    ("🦽 Osoba na wózku", SpecialZone.WHEELCHAIR),
    ("🤝 Opiekun osoby na wózku", SpecialZone.WHEELCHAIR_GUARDIAN),
    ("🚲 Z rowerem (potrzebny bilet na rower)", SpecialZone.BIKE),
)

HELP_TEXT = (
    "🚆 <b>PKP Ticket Hunter</b>\n"
    "Pilnuję wybranych pociągów i piszę, gdy zwolni się miejsce "
    "(zwroty, dostawione wagony, pule zwalniane 48h/24h przed odjazdem).\n\n"
    "/nowy - nowa obserwacja (kreator)\n"
    "/lista - twoje obserwacje\n"
    "/statystyki - kiedy zwalniają się miejsca (z historii obserwacji)\n"
    "/anuluj - przerwij kreator"
)


class Step(IntEnum):
    ORIGIN = auto()
    DESTINATION = auto()
    TRAVEL_DATE = auto()
    TIME_WINDOW = auto()
    MAX_DURATION = auto()
    MAX_CHANGES = auto()
    PASSENGERS = auto()
    SEATING = auto()
    SPECIAL_ZONES = auto()
    TRAVEL_CLASS = auto()
    TRAINS = auto()


# ---------------------------------------------------------------------- helpers


def _keyboard(rows: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton(label, callback_data=data) for label, data in row] for row in rows]
    )


def _chunked(items: list[tuple[str, str]], size: int) -> list[list[tuple[str, str]]]:
    return [items[index : index + size] for index in range(0, len(items), size)]


def _hunter(context: ContextTypes.DEFAULT_TYPE) -> Hunter:
    return context.bot_data["hunter"]


def _repository(context: ContextTypes.DEFAULT_TYPE) -> WatchRepository:
    return context.bot_data["repository"]


def _draft(context: ContextTypes.DEFAULT_TYPE) -> dict[str, Any]:
    return context.user_data.setdefault("draft", {})


def _split_message(text: str) -> list[str]:
    chunks, current = [], ""
    for line in text.split("\n"):
        if len(current) + len(line) + 1 > TELEGRAM_MESSAGE_LIMIT:
            chunks.append(current)
            current = ""
        current += line + "\n"
    return [*chunks, current] if current.strip() else chunks


async def _send(update: Update, text: str, keyboard: InlineKeyboardMarkup | None = None) -> None:
    await update.effective_chat.send_message(
        text, parse_mode=ParseMode.HTML, reply_markup=keyboard, disable_web_page_preview=True
    )


async def _answer_choice(update: Update, label: str) -> str | None:
    """Acknowledge a button press: freeze the question with the chosen answer. Returns callback data."""
    query = update.callback_query
    if query is None:
        return None
    await query.answer()
    await query.edit_message_text(f"{query.message.text_html}\n➡️ <b>{label}</b>", parse_mode=ParseMode.HTML)
    return query.data


def _label_for(presets: tuple[tuple[str, Any], ...], value: Any) -> str:
    return next((label for label, preset_value in presets if str(preset_value) == str(value)), str(value))


# ---------------------------------------------------------------------- wizard steps


async def start_wizard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Step:
    context.user_data["draft"] = {}
    await _send(update, "🚉 <b>Skąd jedziesz?</b>\nWpisz nazwę stacji, np. <i>Kraków Główny</i> albo <i>krak gl</i>.")
    return Step.ORIGIN


async def _offer_stations(update: Update, context: ContextTypes.DEFAULT_TYPE, step: Step) -> Step:
    index: StationIndex = context.bot_data["station_index"]
    matches = index.search(update.message.text)
    if not matches:
        await _send(update, "Nie znalazłem takiej stacji 🤔 Spróbuj inaczej.")
        return step
    context.user_data["station_choices"] = matches
    rows = [[(station.name, f"station:{position}")] for position, station in enumerate(matches)]
    await _send(update, "Którą stację masz na myśli?", _keyboard(rows))
    return step


async def _picked_station(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Station:
    position = int(update.callback_query.data.split(":", 1)[1])
    station: Station = context.user_data["station_choices"][position]
    await _answer_choice(update, station.name)
    return station


async def origin_typed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Step:
    return await _offer_stations(update, context, Step.ORIGIN)


async def origin_picked(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Step:
    _draft(context)["origin"] = await _picked_station(update, context)
    await _send(update, "🏁 <b>Dokąd jedziesz?</b>")
    return Step.DESTINATION


async def destination_typed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Step:
    return await _offer_stations(update, context, Step.DESTINATION)


async def destination_picked(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Step:
    _draft(context)["destination"] = await _picked_station(update, context)
    today = datetime.now(POLAND_TZ).date()
    buttons = []
    for offset in range(DATE_BUTTON_DAYS):
        day = today + timedelta(days=offset)
        label = {0: "Dziś", 1: "Jutro"}.get(offset, formatting.format_date(day))
        buttons.append((label, f"date:{day.isoformat()}"))
    await _send(
        update,
        "📅 <b>Kiedy?</b>\nWybierz dzień albo wpisz datę, np. <i>29.11</i>.",
        _keyboard(_chunked(buttons, 4)),
    )
    return Step.TRAVEL_DATE


async def travel_date_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Step:
    if update.callback_query:
        travel_date = date.fromisoformat(update.callback_query.data.split(":", 1)[1])
        await _answer_choice(update, formatting.format_date(travel_date))
    else:
        try:
            travel_date = parse_travel_date(update.message.text, datetime.now(POLAND_TZ).date())
        except ValueError as error:
            await _send(update, f"⚠️ {error}. Wpisz np. <i>29.11</i>.")
            return Step.TRAVEL_DATE
    _draft(context)["travel_date"] = travel_date
    buttons = [(label, f"window:{value}") for label, value in TIME_WINDOW_PRESETS]
    await _send(
        update,
        "🕙 <b>W jakich godzinach odjazd?</b>\nWybierz albo wpisz zakres, np. <i>10-22</i> lub <i>9:30-14</i>.",
        _keyboard(_chunked(buttons, 2)),
    )
    return Step.TIME_WINDOW


async def time_window_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Step:
    raw_window = update.callback_query.data.split(":", 1)[1] if update.callback_query else update.message.text
    try:
        departure_from, departure_to = parse_time_window(raw_window)
    except ValueError as error:
        await _send(update, f"⚠️ {error}. Wpisz np. <i>10-22</i>.")
        return Step.TIME_WINDOW
    await _answer_choice(update, f"{departure_from:%H:%M}-{departure_to:%H:%M}")
    draft = _draft(context)
    draft["departure_from"], draft["departure_to"] = departure_from, departure_to
    buttons = [(label, f"duration:{minutes}") for label, minutes in DURATION_PRESETS]
    await _send(
        update,
        "⏱ <b>Maksymalny czas przejazdu?</b>\nWybierz albo wpisz liczbę godzin, np. <i>5.5</i>.",
        _keyboard([buttons]),
    )
    return Step.MAX_DURATION


async def max_duration_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Step:
    if update.callback_query:
        minutes = int(update.callback_query.data.split(":", 1)[1])
        await _answer_choice(update, _label_for(DURATION_PRESETS, minutes))
    else:
        try:
            minutes = parse_hours(update.message.text)
        except ValueError:
            await _send(update, "⚠️ Wpisz liczbę godzin, np. <i>5</i> albo <i>5:30</i>.")
            return Step.MAX_DURATION
    _draft(context)["max_travel_minutes"] = minutes or None
    buttons = [(label, f"changes:{value}") for label, value in CHANGES_PRESETS]
    await _send(update, "🔁 <b>Przesiadki?</b>", _keyboard([buttons[:2], buttons[2:]]))
    return Step.MAX_CHANGES


async def max_changes_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Step:
    raw_changes = update.callback_query.data.split(":", 1)[1]
    await _answer_choice(update, _label_for(CHANGES_PRESETS, raw_changes))
    _draft(context)["max_changes"] = None if raw_changes == "any" else int(raw_changes)
    buttons = [(str(count), f"passengers:{count}") for count in range(1, 7)]
    await _send(update, "👥 <b>Ile osób?</b>", _keyboard([buttons]))
    return Step.PASSENGERS


async def passengers_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Step:
    passengers = int(update.callback_query.data.split(":", 1)[1])
    await _answer_choice(update, str(passengers))
    _draft(context)["passengers"] = passengers
    if passengers == 1:
        _draft(context)["seating"] = SeatingPreference.ANY
        return await _ask_special_zones(update, context)
    buttons = [(label, f"seating:{value.value}") for label, value in SEATING_PRESETS]
    await _send(update, "💺 <b>Jak usiąść?</b>", _keyboard([[button] for button in buttons]))
    return Step.SEATING


async def seating_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Step:
    seating = SeatingPreference(update.callback_query.data.split(":", 1)[1])
    await _answer_choice(update, _label_for(SEATING_PRESETS, seating))
    _draft(context)["seating"] = seating
    return await _ask_special_zones(update, context)


def _special_zones_keyboard(selected: set[SpecialZone]) -> InlineKeyboardMarkup:
    rows = [
        [(f"✅ {label}" if zone in selected else label, f"zone:{zone.value}")] for label, zone in SPECIAL_ZONE_PRESETS
    ]
    rows.append([("➡️ Dalej" if selected else "➡️ Nie, tylko zwykłe miejsca", "zone:done")])
    return _keyboard(rows)


async def _ask_special_zones(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Step:
    _draft(context)["special_zones"] = set()
    await _send(
        update,
        "🎟 <b>Czy możecie siedzieć na miejscach specjalnych?</b>\n"
        "Zaznacz tylko te, do których masz prawo - konduktor może to sprawdzić.",
        _special_zones_keyboard(set()),
    )
    return Step.SPECIAL_ZONES


async def special_zone_toggled(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Step:
    query = update.callback_query
    await query.answer()
    selected: set[SpecialZone] = _draft(context)["special_zones"]
    selected.symmetric_difference_update({SpecialZone(query.data.split(":", 1)[1])})
    await query.edit_message_reply_markup(_special_zones_keyboard(selected))
    return Step.SPECIAL_ZONES


async def special_zones_confirmed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Step:
    selected: set[SpecialZone] = _draft(context)["special_zones"]
    await _answer_choice(update, ", ".join(zone.label for zone in selected) if selected else "tylko zwykłe miejsca")
    return await _ask_travel_class(update)


async def _ask_travel_class(update: Update) -> Step:
    buttons = [(label, f"class:{value}") for label, value in CLASS_PRESETS]
    await _send(update, "🎫 <b>Klasa?</b>", _keyboard([buttons]))
    return Step.TRAVEL_CLASS


def _draft_watch(update: Update, draft: dict[str, Any], train_numbers: list[tuple[int, ...]] | None = None) -> Watch:
    return Watch(
        chat_id=update.effective_chat.id,
        origin=draft["origin"],
        destination=draft["destination"],
        travel_date=draft["travel_date"],
        departure_from=draft["departure_from"],
        departure_to=draft["departure_to"],
        passengers=draft["passengers"],
        seating=draft["seating"],
        travel_class=draft["travel_class"],
        max_travel_minutes=draft["max_travel_minutes"],
        max_changes=draft["max_changes"],
        special_zones=frozenset(draft["special_zones"]),
        train_numbers=tuple(train_numbers or ()),
    )


async def travel_class_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Step | int:
    raw_class = update.callback_query.data.split(":", 1)[1]
    await _answer_choice(update, _label_for(CLASS_PRESETS, raw_class))
    draft = _draft(context)
    draft["travel_class"] = None if raw_class == "any" else int(raw_class)

    await _send(update, "🔎 Szukam pasujących pociągów...")
    try:
        connections = await _hunter(context).find_connections(_draft_watch(update, draft))
    except KoleoError as error:
        logger.warning("Connection search failed: %s", error)
        await _send(update, "⚠️ Koleo nie odpowiada. Spróbuj ponownie za chwilę (/nowy).")
        return ConversationHandler.END
    if not connections:
        await _send(update, "Brak połączeń dla tych filtrów 😕 Zacznij od nowa: /nowy")
        return ConversationHandler.END

    context.user_data["train_choices"] = connections[:MAX_TRAIN_BUTTONS]
    context.user_data["selected_trains"] = set()
    await _send(
        update,
        f"🚆 Znalazłem <b>{len(connections)}</b> pasujących połączeń.\n"
        "Zaznacz konkretne pociągi albo pilnuj wszystkich:",
        _train_keyboard(context),
    )
    return Step.TRAINS


def _train_button_label(connection: Connection, selected: bool) -> str:
    trains = "+".join(str(leg.train_nr) for leg in connection.legs)
    mark = "✅ " if selected else ""
    return (
        f"{mark}{connection.departure:%H:%M}→{connection.arrival:%H:%M} {trains} "
        f"({formatting.format_duration(connection.travel_minutes)})"
    )


def _train_keyboard(context: ContextTypes.DEFAULT_TYPE) -> InlineKeyboardMarkup:
    selected: set[int] = context.user_data["selected_trains"]
    rows = [
        [(_train_button_label(connection, position in selected), f"train:{position}")]
        for position, connection in enumerate(context.user_data["train_choices"])
    ]
    confirm_label = f"💾 Pilnuj zaznaczonych ({len(selected)})" if selected else "💾 Pilnuj wszystkich"
    rows.append([(confirm_label, "train:done")])
    return _keyboard(rows)


async def train_toggled(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Step:
    query = update.callback_query
    await query.answer()
    position = int(query.data.split(":", 1)[1])
    selected: set[int] = context.user_data["selected_trains"]
    selected.symmetric_difference_update({position})
    await query.edit_message_reply_markup(_train_keyboard(context))
    return Step.TRAINS


async def trains_confirmed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    choices: list[Connection] = context.user_data["train_choices"]
    selected = sorted(context.user_data["selected_trains"])
    train_numbers = [choices[position].train_numbers for position in selected]
    await _answer_choice(update, f"{len(selected)} pociągów" if selected else "wszystkie pasujące")

    repository = _repository(context)
    watch = repository.add(_draft_watch(update, _draft(context), train_numbers))
    context.user_data.clear()
    await _send(update, f"✅ Zapisano obserwację #{watch.id}. Sprawdzam aktualny stan miejsc...")
    await _send_status(update, context, watch, remember_state=True)
    await _send(update, "Dam znać, gdy coś się zwolni 🔔")
    return ConversationHandler.END


async def cancel_wizard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    await _send(update, "Anulowano.")
    return ConversationHandler.END


# ---------------------------------------------------------------------- management commands


async def show_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _send(update, HELP_TEXT)


async def list_watches(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    watches = _repository(context).list_for_chat(update.effective_chat.id)
    if not watches:
        await _send(update, "Nie masz żadnych obserwacji. Dodaj: /nowy")
        return
    for watch in watches:
        keyboard = _keyboard([[("🔍 Sprawdź teraz", f"check:{watch.id}"), ("🗑 Usuń", f"delete:{watch.id}")]])
        await _send(update, f"<b>#{watch.id}</b> {formatting.describe_watch(watch)}", keyboard)


async def show_statistics(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    history: SeatHistoryRepository = context.bot_data["history"]
    await _send(update, formatting.release_statistics(summarize(history.list_events())))


def _owned_watch(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Watch | None:
    watch_id = int(update.callback_query.data.split(":", 1)[1])
    watch = _repository(context).get(watch_id)
    return watch if watch and watch.chat_id == update.effective_chat.id else None


async def check_watch_now(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.callback_query.answer("Sprawdzam...")
    watch = _owned_watch(update, context)
    if watch is None:
        await _send(update, "Ta obserwacja już nie istnieje.")
        return
    await _send_status(update, context, watch, remember_state=False)


async def delete_watch(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    watch = _owned_watch(update, context)
    if watch is None:
        await query.edit_message_text("Ta obserwacja już nie istnieje.")
        return
    _repository(context).delete(watch.id)
    await query.edit_message_text(f"🗑 Usunięto obserwację #{watch.id}.")


async def _send_status(update: Update, context: ContextTypes.DEFAULT_TYPE, watch: Watch, remember_state: bool) -> None:
    try:
        statuses = await _hunter(context).check_watch(watch)
    except KoleoError as error:
        logger.warning("Status check for watch %s failed: %s", watch.id, error)
        await _send(update, "⚠️ Nie udało się sprawdzić miejsc w Koleo. Spróbuję ponownie w tle.")
        return
    if remember_state:
        # Seats free right now are reported in this message, so don't notify about them again.
        _repository(context).set_available_keys(
            watch.id, {status.connection.key for status in statuses if status.is_available}
        )
    for chunk in _split_message(formatting.status_report(watch, statuses)):
        await _send(update, chunk)


async def reject_stranger(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    logger.info("Rejected message from unauthorized chat %s", chat_id)
    await _send(update, f"⛔ Ten bot jest prywatny. Twoje chat ID: <code>{chat_id}</code>")


# ---------------------------------------------------------------------- application wiring


def build_application(settings: Settings) -> Application:
    koleo = KoleoClient(settings.koleo_email, settings.koleo_password, settings.data_dir)
    repository = WatchRepository(settings.database_path)
    history = SeatHistoryRepository(settings.database_path)

    async def on_startup(application: Application) -> None:
        await koleo.verify_login()
        stations = await koleo.get_stations()
        logger.info("Loaded %d stations", len(stations))

        async def notify(chat_id: int, text: str) -> None:
            for chunk in _split_message(text):
                await application.bot.send_message(
                    chat_id, chunk, parse_mode=ParseMode.HTML, disable_web_page_preview=True
                )

        hunter = Hunter(koleo, repository, history, notify, settings)
        application.bot_data.update(
            hunter=hunter,
            repository=repository,
            history=history,
            station_index=StationIndex(stations),
            hunter_task=asyncio.create_task(hunter.run_forever()),
        )

    async def on_shutdown(application: Application) -> None:
        hunter_task: asyncio.Task | None = application.bot_data.get("hunter_task")
        if hunter_task:
            hunter_task.cancel()
        await koleo.close()
        repository.close()
        history.close()

    application = (
        ApplicationBuilder().token(settings.telegram_token).post_init(on_startup).post_shutdown(on_shutdown).build()
    )
    _register_handlers(application, settings.allowed_chat_ids)
    return application


def _register_handlers(application: Application, allowed_chat_ids: frozenset[int]) -> None:
    allowed = filters.Chat(chat_id=allowed_chat_ids)
    typed_text = allowed & filters.TEXT & ~filters.COMMAND

    def on_button(callback, prefix: str) -> CallbackQueryHandler:
        return CallbackQueryHandler(callback, pattern=f"^{prefix}:")

    wizard = ConversationHandler(
        entry_points=[CommandHandler("nowy", start_wizard, filters=allowed)],
        states={
            Step.ORIGIN: [MessageHandler(typed_text, origin_typed), on_button(origin_picked, "station")],
            Step.DESTINATION: [
                MessageHandler(typed_text, destination_typed),
                on_button(destination_picked, "station"),
            ],
            Step.TRAVEL_DATE: [
                MessageHandler(typed_text, travel_date_chosen),
                on_button(travel_date_chosen, "date"),
            ],
            Step.TIME_WINDOW: [
                MessageHandler(typed_text, time_window_chosen),
                on_button(time_window_chosen, "window"),
            ],
            Step.MAX_DURATION: [
                MessageHandler(typed_text, max_duration_chosen),
                on_button(max_duration_chosen, "duration"),
            ],
            Step.MAX_CHANGES: [on_button(max_changes_chosen, "changes")],
            Step.PASSENGERS: [on_button(passengers_chosen, "passengers")],
            Step.SEATING: [on_button(seating_chosen, "seating")],
            Step.SPECIAL_ZONES: [
                CallbackQueryHandler(special_zones_confirmed, pattern="^zone:done$"),
                on_button(special_zone_toggled, "zone"),
            ],
            Step.TRAVEL_CLASS: [on_button(travel_class_chosen, "class")],
            Step.TRAINS: [
                CallbackQueryHandler(trains_confirmed, pattern="^train:done$"),
                on_button(train_toggled, "train"),
            ],
        },
        fallbacks=[CommandHandler(["anuluj", "cancel"], cancel_wizard), CommandHandler("nowy", start_wizard)],
        per_message=False,
    )

    application.add_handler(wizard)
    application.add_handler(CommandHandler(["start", "pomoc", "help"], show_help, filters=allowed))
    application.add_handler(CommandHandler("lista", list_watches, filters=allowed))
    application.add_handler(CommandHandler("statystyki", show_statistics, filters=allowed))
    application.add_handler(on_button(check_watch_now, "check"))
    application.add_handler(on_button(delete_watch, "delete"))
    application.add_handler(MessageHandler(~allowed, reject_stranger))
