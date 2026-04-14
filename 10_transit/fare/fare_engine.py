"""
Main fare calculation engine for Korean public transit.

Dispatches to the appropriate sub-engine based on fare_system:
  - 수도권통합  → engines/metropolitan.py
  - 지역통합    → engines/regional.py
  - 고속열차    → engines/korail_od.py  (KTX/ITX-새마을/무궁화)
  - 일반열차    → engines/korail_od.py
  - 버스        → engines/bus_km.py

Special rules (applied after base engine):
  - 신분당선 zone surcharge
  - GTX-A zone surcharge
  - 조조할인 (early-bird discount on base fare)
"""
from __future__ import annotations
import re
from datetime import datetime, timedelta

from models import (
    FareTrip, FareResult, FareBreakdown, AgeCategory, DiscountModifier
)
from fare.data_loader import FareData
from fare.engines import metropolitan, korail_od, regional, bus_km
from fare.rules import shinbundang, gtx_a, early_bird

# 수도권통합에 속하는 버스 지역
_METRO_BUS_REGIONS = {"서울", "경기", "인천"}
# 수도권통합에서 제외하는 버스 타입 (시외/고속은 독립 요금)
_NON_METRO_BUS_TYPES = {"시외", "고속", "시외일반", "시외우등", "고속일반", "고속우등"}
_SVC_REGION_RE = re.compile(r"^(.+?)\s*\[(.+?)\]")

# Transfer window seconds (수도권통합)
TRANSFER_WINDOW_DAY   = 30 * 60   # 30 minutes
TRANSFER_WINDOW_NIGHT = 60 * 60   # 60 minutes (after 21:00)

METROPOLITAN_SYSTEMS = {"수도권통합"}
REGIONAL_SYSTEMS     = {"지역통합"}
KORAIL_SYSTEMS       = {"고속열차", "일반열차"}
BUS_SYSTEMS          = {"버스", "시외버스", "고속버스"}


def _fare_system(line_uid: str, fd: FareData) -> str:
    fl = fd.fare_line.get(line_uid, {})
    return str(fl.get("fare_system", "버스")).strip()


def _transfer_window(dep_time: datetime) -> int:
    if dep_time.hour >= 21:
        return TRANSFER_WINDOW_NIGHT
    return TRANSFER_WINDOW_DAY


def _tag_trips(trips: list[FareTrip], fd: FareData) -> None:
    """Attach fare system tags to each trip."""
    for t in trips:
        fl = fd.fare_line.get(t.line_uid, {})
        fs = str(fl.get("fare_system", "")).strip()
        if not fs:
            # bus trip: infer fare system from service_type region
            svc = str(t.service_type or "").strip()
            m = _SVC_REGION_RE.match(svc)
            rtype  = m.group(1).strip() if m else svc
            region = m.group(2).strip() if m else ""
            if region in _METRO_BUS_REGIONS and rtype not in _NON_METRO_BUS_TYPES:
                fs = "수도권통합"
            else:
                fs = "버스"
        t.tags.add(fs)
        # Tag special lines
        if "신분당선" in str(fl.get("line_name", "")):
            t.tags.add("신분당선")
        if "GTX-A" in str(fl.get("line_name", "")) or "gtx_a" in t.line_uid.lower():
            t.tags.add("GTX-A")


def _group_metro_trips(
    trips: list[FareTrip],
) -> list[list[FareTrip]]:
    """
    Group consecutive 수도권통합 trips within transfer window.
    Non-수도권 trips break the group.
    Returns list of groups (each group is a list of trips).
    """
    groups: list[list[FareTrip]] = []
    current_group: list[FareTrip] = []
    current_system: str = ""
    window_expires: datetime | None = None

    for trip in trips:
        fs = next(iter(t for t in trip.tags if t in
                       METROPOLITAN_SYSTEMS | REGIONAL_SYSTEMS |
                       KORAIL_SYSTEMS | BUS_SYSTEMS), "버스")

        if fs in METROPOLITAN_SYSTEMS:
            within_window = (window_expires is None or
                             trip.departure_time <= window_expires)
            if current_system == "수도권통합" and within_window:
                current_group.append(trip)
                # 환승 유효시간: 하차 시각 기준 (arrival_time). 없으면 탑승 시각으로 대체
                ref_time = trip.arrival_time or trip.departure_time
                w = _transfer_window(ref_time)
                window_expires = ref_time + timedelta(seconds=w)
            else:
                if current_group:
                    groups.append(current_group)
                current_group = [trip]
                current_system = "수도권통합"
                ref_time = trip.arrival_time or trip.departure_time
                w = _transfer_window(ref_time)
                window_expires = ref_time + timedelta(seconds=w)
        else:
            if current_group:
                groups.append(current_group)
            groups.append([trip])
            current_group = []
            current_system = fs
            window_expires = None

    if current_group:
        groups.append(current_group)

    return groups


def calculate_fare(
    trips: list[FareTrip],
    age: AgeCategory = "adult",
    discounts: set[DiscountModifier] | None = None,
    payment: str = "card",
    fd: FareData | None = None,
    fare_dir=None,
) -> FareResult:
    """
    Calculate total fare for a journey (list of transit legs).

    Parameters
    ----------
    trips      : ordered list of FareTrip for each transit leg
    age        : passenger age category
    discounts  : optional set of discount modifiers
    payment    : 'card' (default) or 'cash'
    fd         : pre-loaded FareData (loaded once for performance)
    fare_dir   : Path to 06_fare/out/ (used if fd is None)
    """
    if discounts is None:
        discounts = set()

    if fd is None:
        if fare_dir is None:
            raise ValueError("Either fd or fare_dir must be provided")
        from fare.data_loader import load as load_fd
        fd = load_fd(fare_dir)

    # Tag each trip with its fare system
    _tag_trips(trips, fd)

    # Filter to transit trips only (exclude transfer legs; bus trips have empty line_uid)
    transit_trips = [t for t in trips if t.line_uid or t.service_type]

    if not transit_trips:
        return FareResult(0, payment, age, [], [])

    # Group metropolitan trips by transfer window
    groups = _group_metro_trips(transit_trips)

    breakdowns: list[FareBreakdown] = []
    warnings: list[str] = []
    total = 0
    already_paid = 0  # for 수도권통합 incremental payment

    for group in groups:
        if not group:
            continue

        first_trip = group[0]
        fs = next(iter(t for t in first_trip.tags if t in
                       METROPOLITAN_SYSTEMS | REGIONAL_SYSTEMS |
                       KORAIL_SYSTEMS | BUS_SYSTEMS), "버스")

        if fs in METROPOLITAN_SYSTEMS:
            bd = metropolitan.calculate(group, age, payment, fd, already_paid)
            # Apply 조조할인
            if "조조할인" in discounts or _should_try_early_bird(group, fd):
                orig = bd.base_fare
                disc = early_bird.apply_discount(orig, first_trip, age, fd)
                if disc < orig:
                    savings = orig - disc
                    bd = FareBreakdown(
                        bd.segment_label + " [조조할인]",
                        disc,
                        bd.distance_surcharge,
                        bd.special_surcharge,
                        bd.discount_applied + savings,
                        disc + bd.distance_surcharge + bd.special_surcharge,
                    )
            # Apply 신분당선 surcharge
            for t in group:
                if "신분당선" in t.tags:
                    sc = shinbundang.calculate_surcharge(t, age, fd)
                    if sc > 0:
                        total += sc
                        breakdowns.append(FareBreakdown("신분당선 추가요금", sc, 0, sc, 0, sc))
            # Apply GTX-A surcharge
            for t in group:
                if "GTX-A" in t.tags:
                    sc = gtx_a.calculate_surcharge(t, age, fd)
                    if sc > 0:
                        total += sc
                        breakdowns.append(FareBreakdown("GTX-A 추가요금", sc, 0, sc, 0, sc))
            already_paid += bd.subtotal
            breakdowns.append(bd)
            total += bd.subtotal

        elif fs in REGIONAL_SYSTEMS:
            bd = regional.calculate(group, age, payment, fd)
            breakdowns.append(bd)
            total += bd.subtotal
            already_paid = 0

        elif fs in KORAIL_SYSTEMS:
            for t in group:
                bd = korail_od.calculate(t, age, payment, fd)
                breakdowns.append(bd)
                total += bd.subtotal
                if bd.segment_label.startswith("Warning"):
                    warnings.append(bd.segment_label)
            already_paid = 0

        else:  # bus / unknown
            for t in group:
                bd = bus_km.calculate(t, age, payment, fd)
                breakdowns.append(bd)
                total += bd.subtotal
            already_paid = 0

    return FareResult(
        total_fare=total,
        payment_method=payment,
        age=age,
        breakdowns=breakdowns,
        warnings=warnings,
    )


def _should_try_early_bird(group: list[FareTrip], fd: FareData) -> bool:
    """Check if any trip in group is eligible for 조조할인."""
    return any(early_bird.is_eligible(t, fd) for t in group)
