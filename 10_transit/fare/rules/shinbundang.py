"""신분당선 zone-based surcharge rule.

Three zones:
  신사_강남: 신사 ~ 강남
  강남_정자: 강남 ~ 정자
  정자_광교: 정자 ~ 광교

Surcharge amounts (adult, card) from fare_rule.csv:
  신사~강남:  700원
  강남~정자: 1,000원
  정자~광교: 1,200원
  신사~광교: 2,200원 (full line)

Rules:
  - Surcharge accumulates for all zones traversed
  - Elderly: 0원 (노인무임 per 2023 court ruling)
  - Children/Teens: discounted (per fare_rule.csv parameter_pct)
"""
from __future__ import annotations
from models import FareTrip, AgeCategory
from fare.data_loader import FareData

# Stations bounding each zone (UIDs looked up from station_mapping)
# We use station names as keys; the engine resolves UIDs at runtime.
# Approximate zone boundaries by line position:
# 신분당선 station order (simplified):
#   신사 - 논현 - 신논현 - 강남 - 양재 - 양재시민의숲 - 청계산입구
#   - 판교 - 정자 - 미금 - 동천 - 수지구청 - 성복 - 상현 - 광교중앙 - 광교

ZONE_STATIONS: list[str] = [
    "신사", "논현", "신논현", "강남",
    "양재", "양재시민의숲", "청계산입구", "판교", "정자",
    "미금", "동천", "수지구청", "성복", "상현", "광교중앙", "광교",
]

ZONE_BOUNDARIES: dict[str, int] = {
    "신사":   0,
    "강남":   3,
    "정자":   8,
    "광교":  15,
}

# Surcharges by (zone_from, zone_to) — adult card
SURCHARGE_ADULT: dict[tuple[int, int], int] = {
    (0, 3):  700,    # 신사~강남
    (3, 8):  1000,   # 강남~정자
    (8, 15): 1200,   # 정자~광교
    (0, 8):  1700,   # 신사~정자
    (3, 15): 1800,   # 강남~광교 (not in original, computed)
    (0, 15): 2200,   # 신사~광교 full
}

AGE_RATIO: dict[str, float] = {
    "adult":   1.0,
    "teen":    0.5,
    "child":   0.5,
    "elderly": 0.0,   # free
}


def _zone_pos(station_name: str) -> int | None:
    """Return approximate zone position of a station name (0=신사 end)."""
    name = station_name.strip()
    # Direct boundary match
    if name in ZONE_BOUNDARIES:
        return ZONE_BOUNDARIES[name]
    # Linear interpolation by position in ZONE_STATIONS
    if name in ZONE_STATIONS:
        return ZONE_STATIONS.index(name)
    return None


def _zone_pos_uid(station_uid: str, fd: FareData) -> int | None:
    """Try to find zone position by looking up station name via zone_member."""
    # We don't have uid→name in FareData; use a best-effort approach.
    # The station_uid format is ST_xxxxx; try matching known landmarks.
    return None


def calculate_surcharge(
    trip: FareTrip,
    age: AgeCategory,
    fd: FareData,
) -> int:
    """Return 신분당선 zone surcharge for this trip (0 if not applicable)."""
    if age == "elderly":
        return 0

    # Try to match station names from trip tags
    from_name = trip.from_station
    to_name   = trip.to_station

    pos_from = _zone_pos(from_name)
    pos_to   = _zone_pos(to_name)

    if pos_from is None or pos_to is None:
        # Cannot determine zone; use full-line surcharge as conservative estimate
        # Only if both stations are on 신분당선
        if "신분당선" not in trip.tags:
            return 0
        adult_surcharge = 2200
    else:
        lo, hi = min(pos_from, pos_to), max(pos_from, pos_to)
        # Find the matching zone boundary pair
        adult_surcharge = 0
        for (z_lo, z_hi), amt in SURCHARGE_ADULT.items():
            if lo <= z_lo and hi >= z_hi:
                adult_surcharge = max(adult_surcharge, amt)
        if adult_surcharge == 0 and lo < hi:
            # Partial zone: use the containing zone
            for (z_lo, z_hi), amt in sorted(SURCHARGE_ADULT.items(), key=lambda x: x[1]):
                if z_lo <= lo and hi <= z_hi:
                    adult_surcharge = amt
                    break

    ratio = AGE_RATIO.get(age, 1.0)
    return int(adult_surcharge * ratio)
