# PKP Ticket Hunter 🚆

Bot na Telegramie, który pilnuje wyprzedanych pociągów PKP Intercity i daje znać,
gdy zwolni się miejsce.

Miejsca w "wyprzedanych" pociągach regularnie wracają do sprzedaży:

- ktoś zwraca bilet,
- przewoźnik dostawia wagony,
- ok. **48 h i 24 h przed odjazdem** zwalniane są pule trzymane np. dla posłów
  i senatorów lub miejsca w przedziałach specjalnych,
- w ostatnich godzinach przed odjazdem przybywa zwrotów.

Zamiast odświeżać Koleo co kwadrans, ustawiasz obserwację i czekasz na powiadomienie.

## Co potrafi

- **Kreator na przyciskach**: trasa, dzień, przedział godzin odjazdu (np. niedziela 10-22),
  maksymalny czas przejazdu, przesiadki, klasa.
- **Kilka osób**: obok siebie, w jednym przedziale / boksie, w jednym wagonie albo osobno.
  "Obok siebie" liczone jest z prawdziwego planu wagonu z Koleo: sąsiednie miejsca na tej samej
  kanapie, ewentualnie naprzeciwko siebie. Nigdy po dwóch stronach przejścia.
- **Konkretne pociągi albo wszystkie pasujące**: po filtrach bot pokazuje listę
  połączeń do zaznaczenia.
- Sprawdza **rzeczywistą mapę miejsc** (wolne / zajęte / zablokowane), a nie tylko rozkład.
  Pomija miejsca specjalne (np. dla osób na wózku), dopóki przewoźnik nie zwolni ich do ogólnej puli.
- **Miejsca specjalne, jeśli masz do nich prawo**: z dzieckiem do 6 lat, dla osoby z niepełnosprawnością,
  na wózku, dla opiekuna, z rowerem. Zaznaczasz w kreatorze i bot liczy je razem ze zwykłymi.
- W powiadomieniu podaje wagon i miejsca z położeniem (okno / korytarz / środek) oraz link prosto
  do wyboru biletu na to połączenie w Koleo.
- **Historia zwolnień**: każda zmiana na mapie miejsc (zwrot, odblokowana pula, otwarta strefa specjalna,
  dostawiony wagon, zajęcie) trafia do bazy. `/statystyki` pokazuje, ile godzin przed odjazdem
  zwykle zwalniają się miejsca i jak szybko znikają.
- Powiadamia **tylko o zmianie**: gdy połączenie przechodzi z "brak miejsc" na "są miejsca".
- **Częstsze sprawdzanie w gorących okresach** (48 h, 24 h i ostatnie 3 h przed odjazdem).
- Obserwacje wygasają same po minięciu okna odjazdów.
- Działa na PC (Windows/Linux/macOS) albo na VPS (Docker lub systemd).

## Jak to działa

Dane pochodzą z API serwisu [Koleo](https://koleo.pl), tego samego, którego używa ich strona.
Ceny i rozkład są dostępne bez logowania, ale **stan miejsc wymaga zalogowania**,
dlatego potrzebne jest darmowe konto Koleo. Bot niczego nie kupuje ani nie rezerwuje,
tylko czyta mapę miejsc. Kupujesz sam, klikając link w powiadomieniu.

Rezerwację miejsc sprawdzamy dla pociągów PKP Intercity (EIP, EIC, IC, TLK).
Pociągi regionalne nie mają obowiązkowej rezerwacji, więc odcinki nimi zawsze
traktujemy jako dostępne.

> ⚠️ **Przeczytaj, zanim uruchomisz.**
> [Regulamin serwisu Koleo](https://koleo.pl/terms-of-use) (pkt 1.6) zabrania zautomatyzowanego
> dostępu do serwisu, w tym używania botów i skryptów. Za naruszenie regulaminu Koleo może
> rozwiązać umowę ze skutkiem natychmiastowym (pkt 7.3), czyli zablokować konto. Regulamin
> dopuszcza też tylko jedno konto na osobę (pkt 3.7). Używasz tego projektu na własne ryzyko.
>
> API Koleo jest nieoficjalne i może się zmienić bez ostrzeżenia. Projekt nie jest powiązany
> z Koleo ani PKP Intercity. Domyślnie bot sprawdza miejsca co 3 minuty i robi przerwy między
> zapytaniami. Nie zmniejszaj tych wartości.

## Szybki start

### 1. Bot na Telegramie

1. Napisz do [@BotFather](https://t.me/BotFather), wpisz `/newbot` i skopiuj token.
2. Swoje chat ID sprawdzisz u [@userinfobot](https://t.me/userinfobot). Możesz też
   napisać do swojego bota, a on odpowie z twoim ID.

### 2. Konfiguracja

```bash
cp .env.example .env
```

Uzupełnij `.env`:

| Zmienna | Opis |
|---|---|
| `TELEGRAM_TOKEN` | token od BotFathera |
| `TELEGRAM_CHAT_ID` | twoje chat ID; kilka osób oddziel przecinkami |
| `KOLEO_EMAIL`, `KOLEO_PASSWORD` | dane konta Koleo |
| `CHECK_INTERVAL_SECONDS` | co ile sekund sprawdzać (domyślnie 180, min. 60) |
| `HOT_CHECK_INTERVAL_SECONDS` | jak często w gorących okresach (domyślnie 60, min. 30) |
| `DATA_DIR` | katalog na bazę, cache i token Koleo (domyślnie `data/`) |
| `LOG_LEVEL` | `DEBUG`, `INFO` (domyślnie), `WARNING` albo `ERROR` |

Bot odpowiada tylko na czaty z `TELEGRAM_CHAT_ID`, więc nikt obcy nie użyje go
na twoim koncie Koleo.

### 3a. Uruchomienie na PC

Wymagany Python 3.11+.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python -m pkp_ticket_hunter
```

Bot działa, dopóki działa komputer i otwarte jest okno terminala.

### 3b. VPS z Dockerem (zalecane)

```bash
git clone https://github.com/Bartek4175/PKPTicketHunter.git
cd PKPTicketHunter
cp .env.example .env && nano .env
docker compose up -d --build
docker compose logs -f
```

Dane (baza, historia, token) trzymane są w wolumenie Dockera `hunter-data`, więc przetrwają
aktualizację obrazu:

```bash
git pull && docker compose up -d --build
```

### 3c. VPS bez Dockera (systemd)

```bash
sudo useradd --system --create-home hunter
sudo git clone https://github.com/Bartek4175/PKPTicketHunter.git /opt/PKPTicketHunter
cd /opt/PKPTicketHunter
sudo python3 -m venv .venv && sudo .venv/bin/pip install -r requirements.txt
sudo cp .env.example .env && sudo nano .env
sudo chown -R hunter /opt/PKPTicketHunter
sudo cp deploy/pkp-ticket-hunter.service /etc/systemd/system/
sudo systemctl enable --now pkp-ticket-hunter
journalctl -u pkp-ticket-hunter -f
```

## Komendy bota

| Komenda | Działanie |
|---|---|
| `/nowy` | kreator nowej obserwacji |
| `/lista` | twoje obserwacje z przyciskami "Sprawdź teraz" i "Usuń" |
| `/statystyki` | kiedy zwalniają się miejsca (z zebranej historii) |
| `/anuluj` (`/cancel`) | przerwanie kreatora |
| `/pomoc` (`/start`, `/help`) | pomoc |

Nazwy stacji można wpisywać bez polskich znaków i skrótami, np. `krak gl` znajdzie Kraków Główny.

## Struktura projektu

```
pkp_ticket_hunter/
  __main__.py      uruchomienie (python -m pkp_ticket_hunter)
  config.py        ustawienia z .env
  bot.py           interfejs Telegram: kreator i komendy
  hunter.py        pętla w tle: sprawdzanie obserwacji i powiadomienia
  availability.py  dobór miejsc dla grupy (razem / jeden wagon / osobno)
  watches.py       model obserwacji i filtry połączeń
  storage.py       SQLite: obserwacje, ostatni znany stan i historia miejsc
  stations.py      wyszukiwarka stacji odporna na brak polskich znaków
  parsing.py       parsowanie dat i godzin wpisanych przez użytkownika
  formatting.py    treść wiadomości
  history.py       historia zmian na mapach miejsc i statystyki zwolnień
  koleo/           klient API Koleo, modele i mapowanie przewoźników
tests/             testy jednostkowe (pytest)
```

## Rozwój

```bash
pip install -e ".[dev]"
pytest
ruff check . && ruff format --check .
```

Zgłoszenia i pull requesty mile widziane. Szczególnie przydadzą się informacje,
jak zmieniają się odpowiedzi API Koleo.

## Licencja

[MIT](LICENSE)
