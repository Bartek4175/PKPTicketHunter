"""Carrier brands known to Koleo and the place types used for seat reservations."""

from __future__ import annotations

# brand_id -> short label shown to the user
BRAND_LABELS: dict[int, str] = {
    1: "TLK",
    2: "EIC",
    28: "IC",
    29: "EIP",
    43: "ŁS",
    45: "KD",
    47: "LEO",
    52: "LEO",
}

# brand_id -> {travel class: place type id}. Only trains with compulsory reservations are listed;
# a leg on any other brand (regional trains) never runs out of seats and is treated as available.
RESERVATION_PLACE_TYPES: dict[int, dict[int, int]] = {
    1: {1: 4, 2: 5},  # PKP Intercity TLK
    2: {1: 4, 2: 5},  # PKP Intercity EIC
    28: {1: 4, 2: 5},  # PKP Intercity IC
    29: {1: 4, 2: 5},  # PKP Intercity EIP (Pendolino)
}


def brand_label(brand_id: int) -> str:
    return BRAND_LABELS.get(brand_id, "")


def requires_reservation(brand_id: int) -> bool:
    return brand_id in RESERVATION_PLACE_TYPES


def reservation_place_types(brand_id: int, travel_class: int | None) -> list[tuple[int, int]]:
    """Return (travel class, place type id) pairs to check for a brand; `None` means any class."""
    place_types = RESERVATION_PLACE_TYPES.get(brand_id, {})
    # Prefer 2nd class first: cheaper and more seats.
    classes = [travel_class] if travel_class else sorted(place_types, reverse=True)
    return [(cls, place_types[cls]) for cls in classes if cls in place_types]
