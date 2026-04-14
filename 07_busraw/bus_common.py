"""
공통 유틸리티: UID 생성, 거리/시간 계산, 유형 추론, CSV 쓰기
"""

import csv
import hashlib
import math
import os


def make_stop_uid(stop_id_local: str) -> str:
    """BS_ + MD5(stop_id_local)[:10]  — 서울/경기 BIS ID 공유로 region 미포함"""
    h = hashlib.md5(str(stop_id_local).encode()).hexdigest()[:10]
    return f"BS_{h}"


def make_route_uid(region: str, route_id_local: str) -> str:
    """BR_ + MD5(region + route_id_local)[:10]"""
    h = hashlib.md5(f"{region}{route_id_local}".encode()).hexdigest()[:10]
    return f"BR_{h}"


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """두 좌표 간 직선거리 (m, WGS84)"""
    R = 6_371_000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def estimate_distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """직선거리 × 1.1 (도로 우회 계수)"""
    return haversine_m(lat1, lon1, lat2, lon2) * 1.1


def estimate_travel_time_sec(dist_m: float) -> int:
    """
    서울 버스 통계(통과시간누계/누계건수) 실측값 기반 경험식.
    짧은 구간일수록 정류장 오버헤드가 지배적이고, 긴 구간은 간선도로 고속 주행.

    실측 중앙값 (구간 중간점 → 통행시간):
      100m→46s, 300m→57s, 500m→96s, 700m→121s,
      1000m→139s, 1600m→155s, 2500m→158s, 4000m→203s

    speed_kmh = max(8, min(12 + 0.018×dist_m, 70))
    오차: ±15% (600-1200m 구간 최대), 초단거리·장거리 구간은 45s 하한 적용
    """
    if dist_m <= 0:
        return 0
    speed_kmh = max(8.0, min(12.0 + 0.018 * dist_m, 70.0))
    return max(45, int(dist_m / (speed_kmh / 3.6)))


def fmt_headway(value) -> str:
    """
    배차간격 값을 통일 형식 "분" 또는 "최소-최대"로 변환.
    - None/NaN/빈값/"-" → ""
    - "690분" → "690"
    - "15분~30" / "15~30" / "15분-30분" / "15-30" → "15-30"
    - 단일 숫자 → str(int)
    """
    import re as _re
    if value is None:
        return ""
    s = str(value).strip()
    if not s or s.lower() in ("nan", "none") or s == "-":
        return ""
    # "분" 제거 후 구분자 통일: ~ 또는 - 를 구분자로 사용
    # "15분~30" → "15~30", "15분-30분" → "15-30"
    s = _re.sub(r"분", "", s).strip()
    # 범위 형식 처리: "15~30" or "15-30"
    m = _re.match(r"^(\d+)\s*[~\-]\s*(\d+)$", s)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        if lo == 0 and hi == 0:
            return ""   # 시간표 방식 노선 — 배차간격 없음
        if lo == hi:
            return str(lo)
        return f"{lo}-{hi}"
    # 단일 숫자
    try:
        v = int(float(s))
        return "" if v == 0 else str(v)
    except ValueError:
        return s


def fmt_time(value) -> str:
    """
    시간 값(HH:MM) 정제. 빈값/"-"/"nan"/"00:00" → "".
    "00:00"은 경기도 등 일부 출처에서 데이터 없음 표시로 사용.
    """
    if value is None:
        return ""
    s = str(value).strip()
    if not s or s.lower() in ("nan", "none") or s in ("-", "--", "00:00"):
        return ""
    return s


def infer_route_type(region: str, route_no: str) -> tuple[str, bool]:
    """
    노선번호 패턴으로 유형 추론. (type_str, is_inferred=True)
    서울은 유형 컬럼이 있어 이 함수를 사용하지 않음.
    """
    s = str(route_no).strip()
    if region == "경기":
        up = s.upper()
        if up.startswith("M") or up.startswith("G"):
            return "광역", True
        try:
            if int(s) >= 1000:
                return "직행좌석", True
        except ValueError:
            pass
        return "일반", True
    elif region == "인천":
        try:
            n = int(s)
            if n >= 1000:
                return "광역", True
        except ValueError:
            pass
        return "일반", True
    return "일반", True


def write_csv(path: str, rows: list[dict], fieldnames: list[str]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for row in rows:
            w.writerow({k: row.get(k, "") for k in fieldnames})
    print(f"  wrote {len(rows):7,d} rows → {os.path.basename(path)}")
