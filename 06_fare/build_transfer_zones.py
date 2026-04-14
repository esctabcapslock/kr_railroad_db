"""
환승 구역 생성 스크립트
- fare_zone.csv          환승 구역 정의 (정책 상수)
- fare_zone_member.csv   구역별 역 목록 (역 데이터에서 파생)

구역 간 환승 허용/불가 규칙은 fare_rule.csv (build_fare_tables.py) 에서 관리.

입력:
  03_unique_id/data/stop_metro_unique.csv
  03_unique_id/data/stop_korail_unique.csv
  06_fare/ref/station_city_override.csv  (선택: 천안/아산 역 행정구역 수동 매핑)
"""

import csv
import os

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
REF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ref")

# =============================================================================
# 환승 구역 정의 (정책 상수)
# =============================================================================
TRANSFER_ZONES: list[dict] = [
    {
        "transfer_zone_uid": "TZ_수도권",
        "transfer_zone_name": "수도권 통합환승할인",
        "region": "수도권",
        "max_transfers": 4,           # 5회 탑승 = 4회 환승
        "transfer_window_minutes_day": 30,
        "transfer_window_minutes_night": 60,  # 21시 이후 막차시간대
        "distance_method": "shortest_path",
        "base_fare_rule": "max_used",
        "distance_rule": "cumulative",
        "조조할인_eligible": True,
    },
    {
        "transfer_zone_uid": "TZ_천안",
        "transfer_zone_name": "천안 환승할인",
        "region": "충청",
        "max_transfers": 1,
        "transfer_window_minutes_day": 30,
        "transfer_window_minutes_night": 60,
        "distance_method": "none",
        "base_fare_rule": "max_used",
        "distance_rule": "none",
        "조조할인_eligible": False,
    },
    {
        "transfer_zone_uid": "TZ_아산",
        "transfer_zone_name": "아산 환승할인",
        "region": "충청",
        "max_transfers": 1,
        "transfer_window_minutes_day": 30,
        "transfer_window_minutes_night": 60,
        "distance_method": "none",
        "base_fare_rule": "max_used",
        "distance_rule": "none",
        "조조할인_eligible": False,
    },
    {
        "transfer_zone_uid": "TZ_부산권",
        "transfer_zone_name": "동남권 광역환승할인 (부산)",
        "region": "부산",
        "max_transfers": 2,
        "transfer_window_minutes_day": 30,
        "transfer_window_minutes_night": 60,
        "distance_method": "segment_actual",
        "base_fare_rule": "max_used",
        "distance_rule": "per_mode",
        "조조할인_eligible": True,
    },
    {
        "transfer_zone_uid": "TZ_대구권",
        "transfer_zone_name": "대구권 광역환승할인",
        "region": "대구",
        "max_transfers": 2,
        "transfer_window_minutes_day": 30,
        "transfer_window_minutes_night": 60,
        "distance_method": "none",
        "base_fare_rule": "max_used",
        "distance_rule": "none",
        "조조할인_eligible": True,
    },
    {
        "transfer_zone_uid": "TZ_대전권",
        "transfer_zone_name": "대전권 환승할인",
        "region": "대전",
        "max_transfers": 2,
        "transfer_window_minutes_day": 30,
        "transfer_window_minutes_night": 60,
        "distance_method": "none",
        "base_fare_rule": "max_used",
        "distance_rule": "none",
        "조조할인_eligible": True,
    },
    {
        "transfer_zone_uid": "TZ_광주권",
        "transfer_zone_name": "광주권 환승할인",
        "region": "광주",
        "max_transfers": 2,
        "transfer_window_minutes_day": 30,
        "transfer_window_minutes_night": 60,
        "distance_method": "none",
        "base_fare_rule": "max_used",
        "distance_rule": "none",
        "조조할인_eligible": True,
    },
    {
        "transfer_zone_uid": "TZ_창원김해",
        "transfer_zone_name": "창원-김해 광역환승할인",
        "region": "경남",
        "max_transfers": 1,
        "transfer_window_minutes_day": 30,
        "transfer_window_minutes_night": 60,
        "distance_method": "none",
        "base_fare_rule": "max_used",
        "distance_rule": "none",
        "조조할인_eligible": False,
    },
]

# =============================================================================
# 구역 간 환승 허용 규칙 (fare_transfer_chain_rule.csv)
# =============================================================================
# =============================================================================
# 지역(지역 컬럼) → transfer_zone_uid 기본 매핑
# =============================================================================
REGION_TO_ZONE: dict[str, str] = {
    "수도권": "TZ_수도권",
    "부산":   "TZ_부산권",
    "대구":   "TZ_대구권",
    "대전":   "TZ_대전권",
    "광주":   "TZ_광주권",
}

# 노선명 기반 구역 오버라이드 (지역 컬럼보다 우선)
LINE_NAME_ZONE_OVERRIDE: dict[str, str] = {
    "동해선": "TZ_부산권",
    "대경선": "TZ_대구권",
}

# 수도권 외 구간이지만 수도권 구역에 속하는 역 (천안/아산 제외)
# 천안/아산 역은 station_city_override.csv 로 재정의
KORAIL_LINE_OUTER_STATIONS: dict[str, str] = {
    # 1호선 신창 방면 (이 역들은 수도권 구역이지만 수도권_외 요금 구간)
    # zone은 TZ_수도권 유지, fare_zone_segment만 수도권_외
}


def load_station_city_override() -> dict[str, str]:
    """ref/station_city_override.csv 로드 (station_uid → transfer_zone_uid)"""
    path = os.path.join(REF, "station_city_override.csv")
    if not os.path.exists(path):
        print("  [info] station_city_override.csv 없음 → 건너뜀")
        return {}
    df = pd.read_csv(path)
    return dict(zip(df["station_uid"], df["transfer_zone_uid"]))


def build_zone_station_rows(metro_df: pd.DataFrame,
                             korail_df: pd.DataFrame,
                             city_override: dict[str, str]) -> list[dict]:
    rows = []
    seen = set()

    def add(uid, station_name, line_name, zone_uid, note=""):
        if uid in seen:
            return
        seen.add(uid)
        # city_override 우선 적용
        actual_zone = city_override.get(uid, zone_uid)
        rows.append({
            "station_uid": uid,
            "station_name": station_name,
            "transfer_zone_uid": actual_zone,
            "zone_entry_allowed": True,
            "notes": note,
        })

    # metro
    for _, row in metro_df.iterrows():
        line_name = row["노선명"]
        zone = LINE_NAME_ZONE_OVERRIDE.get(
            line_name,
            REGION_TO_ZONE.get(str(row["지역"]), "")
        )
        if not zone:
            continue
        add(row["station_uid"], row["역명"], line_name, zone)

    # korail
    for _, row in korail_df.iterrows():
        # korail에는 지역 컬럼이 없으므로 노선명 기반
        line_name = row["노선명"]
        # 노선명으로 구역 추정
        zone = LINE_NAME_ZONE_OVERRIDE.get(line_name, "")
        if not zone:
            # 서비스_종류 확인
            svc = str(row.get("서비스_종류", ""))
            if "여객" in svc or svc == "":
                zone = ""  # 여객역은 환승할인 구역 미지정
        if not zone:
            continue
        add(row["station_uid"], row["역명"], line_name, zone)

    return rows


def write_zones():
    _write_csv("fare_zone.csv", TRANSFER_ZONES,
               ["transfer_zone_uid", "transfer_zone_name", "region",
                "max_transfers", "transfer_window_minutes_day",
                "transfer_window_minutes_night",
                "distance_method", "base_fare_rule", "distance_rule",
                "조조할인_eligible"])


def write_zone_members(rows: list[dict]):
    _write_csv("fare_zone_member.csv", rows,
               ["station_uid", "station_name", "transfer_zone_uid",
                "zone_entry_allowed", "notes"])


def _write_csv(filename: str, rows: list[dict], fieldnames: list[str]):
    path = os.path.join(OUT, filename)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for row in rows:
            w.writerow({k: row.get(k, "") for k in fieldnames})
    print(f"  wrote {len(rows):4d} rows → {filename}")


def main():
    print("=== build_transfer_zones ===")
    metro = pd.read_csv(os.path.join(ROOT, "03_unique_id/data/stop_metro_unique.csv"))
    korail = pd.read_csv(os.path.join(ROOT, "03_unique_id/data/stop_korail_unique.csv"))

    city_override = load_station_city_override()
    if city_override:
        print(f"  city_override: {len(city_override)} entries")

    write_zones()

    zone_member_rows = build_zone_station_rows(metro, korail, city_override)
    write_zone_members(zone_member_rows)
    print("done.")


if __name__ == "__main__":
    main()
