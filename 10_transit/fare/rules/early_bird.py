"""조조할인 (early-bird discount) rule.

Applies a 20% discount on the base fare for trips departing
between approximately 05:00 and 06:30 on applicable zones.

Source: fare_rule.csv rows with rule_type='time_discount'.
"""
from __future__ import annotations
from datetime import datetime
from models import FareTrip, AgeCategory
from fare.data_loader import FareData

# Fallback window if no rule found in fare_rule.csv
DEFAULT_START_SEC = 5 * 3600         # 05:00
DEFAULT_END_SEC   = 6 * 3600 + 30 * 60  # 06:30
DEFAULT_DISCOUNT_PCT = 20


def _dep_sec(dt: datetime) -> int:
    return dt.hour * 3600 + dt.minute * 60 + dt.second


def is_eligible(
    trip: FareTrip,
    fd: FareData,
) -> bool:
    """Return True if this trip qualifies for 조조할인."""
    dep_sec = _dep_sec(trip.departure_time)

    # Find matching rule in fare_rule.csv
    for rule in fd.fare_rules:
        if rule.get("rule_type", "").strip() != "time_discount":
            continue
        line_uid = rule.get("line_uid", "").strip()
        zone_uid = rule.get("zone_uid", "").strip()
        # Check line or zone matches
        line_match = not line_uid or line_uid == trip.line_uid
        zone_match = not zone_uid  # zone check would require zone_member lookup
        if not (line_match or zone_match):
            continue
        try:
            t_start = _parse_time_sec(rule.get("time_start", "05:00"))
            t_end   = _parse_time_sec(rule.get("time_end",   "06:30"))
        except ValueError:
            t_start, t_end = DEFAULT_START_SEC, DEFAULT_END_SEC
        if t_start <= dep_sec <= t_end:
            return True

    # Fallback: check if line_uid is in an eligible zone
    zone_uid = fd.zone_member.get(trip.from_station, "")
    zone = fd.fare_zone.get(zone_uid, {})
    eligible = str(zone.get("조조할인_eligible", "False")).strip().lower()
    if eligible in ("true", "1", "yes"):
        return DEFAULT_START_SEC <= dep_sec <= DEFAULT_END_SEC

    return False


def apply_discount(base_fare: int, trip: FareTrip, age: AgeCategory, fd: FareData) -> int:
    """Return the discounted base fare if eligible, else original."""
    if not is_eligible(trip, fd):
        return base_fare
    if age == "elderly":
        return base_fare  # elderly already free, no stackable discount

    # Find discount percentage
    pct = DEFAULT_DISCOUNT_PCT
    for rule in fd.fare_rules:
        if rule.get("rule_type", "").strip() != "time_discount":
            continue
        try:
            pct = float(rule.get("parameter_pct", DEFAULT_DISCOUNT_PCT) or DEFAULT_DISCOUNT_PCT)
            break
        except ValueError:
            pass

    discounted = int(base_fare * (1 - pct / 100))
    return discounted


def _parse_time_sec(s: str) -> int:
    parts = str(s).strip().split(":")
    h = int(parts[0])
    m = int(parts[1]) if len(parts) > 1 else 0
    return h * 3600 + m * 60
