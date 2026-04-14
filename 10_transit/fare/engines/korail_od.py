"""Korail OD-based fare engine for KTX, ITX-새마을, 무궁화, ITX-청춘."""
from __future__ import annotations
from models import FareTrip, FareBreakdown, AgeCategory
from fare.data_loader import FareData

# Map service_type keywords → fare table service_group
SERVICE_GROUP_MAP = {
    "ktx":       "KTX",
    "srt":       "KTX",           # SRT uses KTX fares
    "itx-새마을": "ITX-새마을",
    "itx마음":    "ITX-새마을",
    "새마을":     "ITX-새마을",
    "무궁화":     "무궁화",
    "누리로":     "무궁화",
    "itx-청춘":  "ITX-청춘",
    "itx청춘":   "ITX-청춘",
}

# Age discount ratios (fraction of base adult fare)
AGE_DISCOUNT: dict[str, float] = {
    "adult":   1.0,
    "teen":    0.5,    # 50% of adult
    "child":   0.5,    # 50% of adult
    "elderly": 0.7,    # 30% discount = 70% of adult
}


def _service_group(service_type: str) -> str:
    st = str(service_type).lower().replace(" ", "").replace("-", "")
    for key, grp in SERVICE_GROUP_MAP.items():
        if key.replace("-", "") in st:
            return grp
    return "무궁화"  # default


def _grade_from_service(service_type: str) -> str:
    st = str(service_type).lower()
    if "특실" in st:
        return "특실"
    if "우등" in st:
        return "우등실"
    return "일반실"


def calculate(
    trip: FareTrip,
    age: AgeCategory,
    payment: str,
    fd: FareData,
) -> FareBreakdown:
    """Calculate Korail OD-based fare for a single intercity rail trip."""
    svc = trip.service_type or ""
    sg    = _service_group(svc)
    grade = _grade_from_service(svc)

    # Try exact OD then reverse
    frm = trip.from_station
    to  = trip.to_station
    key_fwd = (sg, frm, to, grade)
    key_rev = (sg, to, frm, grade)
    key_fwd_std = (sg, frm, to, "일반실")
    key_rev_std = (sg, to, frm, "일반실")

    adult_fare: int | None = (
        fd.od_korail.get(key_fwd) or
        fd.od_korail_rev.get(key_rev) or
        fd.od_korail.get(key_fwd_std) or
        fd.od_korail_rev.get(key_rev_std)
    )

    warnings: list[str] = []
    if adult_fare is None:
        # Fallback: km-rate estimate
        fl = fd.fare_line.get(trip.line_uid, {})
        rate_uid = fl.get("km_rate_uid", "").strip()
        if rate_uid and rate_uid in fd.km_rate:
            kr = fd.km_rate[rate_uid]
            try:
                base_d = float(kr.get("base_distance_km", 0) or 0)
                base_f = float(kr.get("base_fare_adult", 0) or 0)
                rate   = float(kr.get("rate_per_km_adult", 0) or 0)
                d = max(trip.distance_km, base_d)
                adult_fare = int(base_f + (d - base_d) * rate)
            except (ValueError, TypeError):
                adult_fare = 0
        else:
            adult_fare = 0
        warnings.append(f"OD pair ({frm}→{to}) not in table; estimated {adult_fare}원")

    ratio = AGE_DISCOUNT.get(age, 1.0)
    final_fare = int(adult_fare * ratio)

    label = f"{sg} {grade} ({frm}→{to})"
    return FareBreakdown(
        segment_label=label,
        base_fare=final_fare,
        distance_surcharge=0,
        special_surcharge=0,
        discount_applied=adult_fare - final_fare,
        subtotal=final_fare,
    )
