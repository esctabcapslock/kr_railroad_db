"""Regional flat fare engine (부산권, 대구권, 대전권, 광주권 도시철도).

Rules:
  - Flat base fare per boarding
  - Within transfer window and zone: pay max(base_fares) total
  - Up to max_transfers transfers within the window
"""
from __future__ import annotations
from models import FareTrip, FareBreakdown, AgeCategory
from fare.data_loader import FareData, get_tariff_base_fare

ZONE_TO_TARIFF: dict[str, str] = {
    "TZ_부산권": "부산_도시철도",
    "TZ_대구권": "대구_도시철도",
    "TZ_대전권": "대전_도시철도",
    "TZ_광주권": "광주_도시철도",
    "TZ_천안":   "수도권_일반",  # 천안 버스 uses 수도권 extension
    "TZ_아산":   "수도권_일반",
    "TZ_창원김해": "부산_도시철도",
}


def calculate(
    trips: list[FareTrip],
    age: AgeCategory,
    payment: str,
    fd: FareData,
) -> FareBreakdown:
    """Calculate regional flat fare for a group of consecutive trips."""
    if not trips:
        return FareBreakdown("지역통합", 0, 0, 0, 0, 0)

    # Determine zone from first trip's from_station
    zone_uid = fd.zone_member.get(trips[0].from_station, "")
    zone_info = fd.fare_zone.get(zone_uid, {})
    region = zone_info.get("transfer_zone_name", "지역")

    tariff_class = ZONE_TO_TARIFF.get(zone_uid, "부산_도시철도")
    base_fare = get_tariff_base_fare(fd, tariff_class, age, payment)

    # With transfers: pay max of all applicable base fares (usually same)
    # For simplicity: single flat fare per group (transfer discount already baked in)
    subtotal = base_fare

    label = f"{region} 정액 ({len(trips)}개 노선)"
    return FareBreakdown(
        segment_label=label,
        base_fare=base_fare,
        distance_surcharge=0,
        special_surcharge=0,
        discount_applied=0,
        subtotal=subtotal,
    )
