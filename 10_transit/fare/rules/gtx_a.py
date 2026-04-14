"""GTX-A zone surcharge rule.

Surcharge amounts (adult, card) based on zone traversal:
  동탄~수서:   1,650원
  수서~서울:   1,000원
  서울~대곡:   1,000원
  (full line:  2,650원 max)

Age:
  Adult:  full
  Teen:   50%
  Child:  50%
  Elderly: full (GTX-A has no elderly exemption unlike general metro)
"""
from __future__ import annotations
from models import FareTrip, AgeCategory
from fare.data_loader import FareData

# Zone boundaries by approximate position on line
# 동탄(0) - 구성(1) - 수원(2) - 구로디지털단지역/성균관대(3) - 수서(4)
# - 삼성(5) - 서울(6) - 연신내(7) - 대곡(8)
ZONE_STATIONS_GTX: list[str] = [
    "동탄", "구성", "수원", "성균관대", "수서",
    "삼성(SRT)", "서울", "연신내", "대곡",
]

SURCHARGE_ADULT: dict[tuple[int, int], int] = {
    (0, 4): 1650,    # 동탄~수서
    (4, 6): 1000,    # 수서~서울
    (6, 8): 1000,    # 서울~대곡
    (0, 6): 2650,    # 동탄~서울
    (0, 8): 2650,    # 동탄~대곡 (full line)
    (4, 8): 1650,    # 수서~대곡
}

AGE_RATIO: dict[str, float] = {
    "adult":   1.0,
    "teen":    0.5,
    "child":   0.5,
    "elderly": 1.0,
}


def _pos(name: str) -> int | None:
    n = name.strip()
    try:
        return ZONE_STATIONS_GTX.index(n)
    except ValueError:
        return None


def calculate_surcharge(
    trip: FareTrip,
    age: AgeCategory,
    fd: FareData,
) -> int:
    """Return GTX-A surcharge for this trip (0 if not applicable)."""
    if "GTX-A" not in trip.tags and "gtx_a" not in str(trip.line_uid).lower():
        return 0

    pos_from = _pos(trip.from_station)
    pos_to   = _pos(trip.to_station)

    if pos_from is None or pos_to is None:
        adult_surcharge = 2650  # conservative: full line
    else:
        lo, hi = min(pos_from, pos_to), max(pos_from, pos_to)
        adult_surcharge = 0
        # Find tightest matching zone
        for (z_lo, z_hi), amt in sorted(SURCHARGE_ADULT.items(),
                                         key=lambda x: x[1] - (x[0][1] - x[0][0])):
            if z_lo <= lo and hi <= z_hi:
                adult_surcharge = amt
                break
        if adult_surcharge == 0 and lo < hi:
            # Sum up traversed zones
            if lo < 4 and hi >= 4:
                adult_surcharge += 1650
            if lo < 6 and hi >= 6:
                adult_surcharge += 1000
            if lo < 8 and hi >= 8:
                adult_surcharge += 1000

    ratio = AGE_RATIO.get(age, 1.0)
    return int(adult_surcharge * ratio)
