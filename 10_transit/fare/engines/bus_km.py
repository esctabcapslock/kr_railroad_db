"""Bus km-rate fare engine.

For intercity/express buses: base_fare + rate_per_km × distance.
For local buses: flat fare looked up from fare_tariff.csv by (region, route_type).
"""
from __future__ import annotations
import re
from models import FareTrip, FareBreakdown, AgeCategory
from fare.data_loader import FareData

# Maps (region, route_type) → tariff_class in fare_tariff.csv
_TARIFF_MAP: dict[tuple[str, str], str] = {
    # 서울
    ("서울", "간선"):    "서울버스_간선",
    ("서울", "지선"):    "서울버스_간선",
    ("서울", "순환"):    "서울버스_간선",
    ("서울", "일반"):    "서울버스_간선",
    ("서울", "광역"):    "서울버스_광역",
    ("서울", "공항"):    "서울버스_광역",
    ("서울", "심야"):    "서울버스_심야",
    ("서울", "마을"):    "서울버스_마을",
    ("서울", "한강"):    "서울버스_광역",   # 한강버스 (별도운임 별도 처리)
    # 경기
    ("경기", "일반"):    "경기버스_일반",
    ("경기", "좌석"):    "경기버스_좌석",
    ("경기", "직행좌석"): "경기버스_직행좌석",
    ("경기", "광역급행"): "경기버스_광역급행",  # M버스
    ("경기", "광역"):    "경기버스_광역급행",  # 기타 광역
    ("경기", "경기순환"): "경기버스_경기순환",
    ("경기", "마을"):    "서울버스_마을",
    ("경기", "간선"):    "경기버스_일반",
    # 인천
    ("인천", "간선"):    "인천버스_간선",
    ("인천", "지선"):    "인천버스_간선",
    ("인천", "일반"):    "인천버스_간선",
    ("인천", "좌석"):    "경기버스_좌석",
    ("인천", "직행좌석"): "경기버스_직행좌석",
    ("인천", "마을"):    "서울버스_마을",
}

# Intercity/express bus → km_rate uid
_SVC_TO_RATE_UID: dict[str, str] = {
    "직행좌석": "TR_직행좌석_일반",
    "직행우등": "TR_직행좌석_우등",
    "고속일반": "IB_고속_일반",
    "고속우등": "IB_고속_우등",
    "시외일반": "IB_직행_일반_고속도로",
    "시외우등": "IB_직행_우등_고속도로",
}

_DESC_RE = re.compile(r"^(.+?)\s*\[(.+?)\]")

AGE_PAYMENT_KEY = {
    "adult":   {"card": "card",    "cash": "cash",    "조조": "조조_card"},
    "teen":    {"card": "card",    "cash": "cash",    "조조": "조조_card"},
    "child":   {"card": "card",    "cash": "cash",    "조조": "조조_card"},
    "elderly": {"card": "card",    "cash": "cash",    "조조": "card"},
}


def _lookup_flat(tariff_class: str, age: AgeCategory, payment: str, fd: FareData) -> int | None:
    rows = fd.fare_tariff.get(tariff_class, [])
    for r in rows:
        if r.get("tariff_type") == "base" and r.get("passenger_type") == age and r.get("payment_method") == payment:
            try:
                return int(r["base_fare"])
            except (ValueError, TypeError):
                pass
    # fallback: adult card
    for r in rows:
        if r.get("tariff_type") == "base" and r.get("passenger_type") == "adult" and r.get("payment_method") == "card":
            try:
                return int(r["base_fare"])
            except (ValueError, TypeError):
                pass
    return None


def calculate(
    trip: FareTrip,
    age: AgeCategory,
    payment: str,
    fd: FareData,
) -> FareBreakdown:
    """Calculate bus fare for a single trip."""
    svc_raw = str(trip.service_type or "").strip()

    # --- Parse "광역 [서울]" → (rtype, region) ---
    m = _DESC_RE.match(svc_raw)
    rtype  = m.group(1).strip() if m else svc_raw
    region = m.group(2).strip() if m else ""
    # 경기 마을버스: '마을_고양' 등 → tariff/색상 조회 시 '마을'로 정규화
    rtype = rtype.split("_")[0] if "_" in rtype else rtype

    # --- Try km-rate first (시외/고속버스) ---
    fl = fd.fare_line.get(trip.line_uid or "", {})
    rate_uid = str(fl.get("km_rate_uid", "") or "").strip()
    if not rate_uid:
        rate_uid = _SVC_TO_RATE_UID.get(rtype, "")

    if rate_uid:
        kr = fd.km_rate.get(rate_uid, {})
        if kr:
            try:
                base_d = float(kr.get("base_distance_km", 0) or 0)
                base_f = float(kr.get("base_fare_adult", 0) or 0)
                rate   = float(kr.get("rate_per_km_adult", 0) or 0)
            except (ValueError, TypeError):
                base_d, base_f, rate = 0, 0, 0
            d = max(trip.distance_km, base_d)
            adult_fare = int(base_f + max(0, d - base_d) * rate)
            ratio = {"adult": 1.0, "teen": 0.5, "child": 0.5, "elderly": 1.0}.get(age, 1.0)
            final_fare = int(adult_fare * ratio)
            return FareBreakdown(
                segment_label=f"버스 {rtype} ({trip.distance_km:.1f}km)",
                base_fare=final_fare, distance_surcharge=0, special_surcharge=0,
                discount_applied=adult_fare - final_fare, subtotal=final_fare,
            )

    # --- Flat fare lookup (local bus) ---
    tariff_class = _TARIFF_MAP.get((region, rtype), "")

    # Fallback: region-based default when exact rtype not in map
    if not tariff_class:
        if region == "서울":
            tariff_class = "서울버스_간선"
        elif region == "경기":
            tariff_class = "경기버스_일반"
        elif region == "인천":
            tariff_class = "인천버스_간선"
        else:
            tariff_class = "서울버스_간선"  # 지방 중소도시 기본값

    base_fare = _lookup_flat(tariff_class, age, payment, fd) or 1500
    label = f"{region}{rtype}버스" if region else f"{rtype}버스"
    return FareBreakdown(
        segment_label=label,
        base_fare=base_fare, distance_surcharge=0, special_surcharge=0,
        discount_applied=0, subtotal=base_fare,
    )
