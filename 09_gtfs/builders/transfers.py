"""transfers.txt builder.

Generates:
1. Same-station transfers (type=2, 120 s min) between rail stops that share
   the same station_group_uid — determined by OSM stop_area_group (primary)
   or 400m distance fallback (secondary). Loaded from station_group.csv.
2. Walking transfers using K-D Tree between bus↔rail and bus↔bus.
3. Block transfers from block_transfer.csv (type=4 = in-seat).
"""
import csv
import math
from collections import defaultdict
from pathlib import Path

import pandas as pd
import numpy as np
from scipy.spatial import cKDTree

DAY_TYPE_MAP = {"DAY": "DAY", "SAT": "SAT", "END": "HOL"}
DEFAULT_MIN_TRANSFER = 120   # seconds
DISTANCE_THRESHOLD_M = 400   # fallback radius (400m 이내면 환승 가능)


def _make_trip_id(source: str, code: str, day: str) -> str:
    return f"{source}__{code}__{day}"


def _dist_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    return math.sqrt(((lat1 - lat2) * 111000) ** 2 + ((lon1 - lon2) * 89000) ** 2)


def build(
    stop_korail: pd.DataFrame,
    stop_metro: pd.DataFrame,
    station_mapping: pd.DataFrame,
    block_transfer: pd.DataFrame,
    station_group_csv: Path,
    out: Path,
    bus_stop: pd.DataFrame | None = None,
) -> None:
    rows: list[dict] = []
    seen: set[tuple] = set()

    def _add(from_id: str, to_id: str, ttype: int, min_sec: int,
             from_trip: str = "", to_trip: str = "", distance_m: float = 0.0) -> None:
        key = (from_id, to_id, ttype)
        if key in seen:
            return
        seen.add(key)
        rows.append({
            "from_stop_id":      from_id,
            "to_stop_id":        to_id,
            "transfer_type":     ttype,
            "min_transfer_time": min_sec,
            "from_trip_id":      from_trip,
            "to_trip_id":        to_trip,
            "distance_m":        round(distance_m),
        })

    # ── 1a. station_group.csv 기반 환승 (OSM primary) ─────────────────────
    group_members: dict[str, list[str]] = defaultdict(list)
    if station_group_csv.exists():
        with open(station_group_csv, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                group_members[r["group_uid"]].append(r["station_uid"])

    assigned: set[str] = set()
    for g_uid, members in group_members.items():
        if len(members) < 2:
            continue
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                _add(a, b, 2, DEFAULT_MIN_TRANSFER)
                _add(b, a, 2, DEFAULT_MIN_TRANSFER)
        assigned.update(members)

    osm_transfer_count = len(rows)
    print(f"    station_group transfers (OSM): {osm_transfer_count // 2} pairs")

    # ── 1b. 모든 정류장 통합 및 거리 기반 도보 환승 (K-D Tree 도입) ─────────────────
    dfs_to_concat = [
        stop_korail[["station_uid", "osm_lat", "osm_lon"]].rename(
            columns={"osm_lat": "lat", "osm_lon": "lon", "station_uid": "stop_id"}),
        stop_metro[["station_uid", "osm_lat", "osm_lon"]].rename(
            columns={"osm_lat": "lat", "osm_lon": "lon", "station_uid": "stop_id"}),
    ]

    # 무시되던 버스 정류장 데이터 추가 (안전한 추출 방식)
    if bus_stop is not None and not bus_stop.empty:
        b_df = bus_stop.copy()
        
        # 가능한 컬럼명 후보군을 모두 lat/lon으로 통일
        rename_map = {}
        if "stop_lat" in b_df.columns: rename_map["stop_lat"] = "lat"
        if "stop_lon" in b_df.columns: rename_map["stop_lon"] = "lon"
        if "osm_lat" in b_df.columns: rename_map["osm_lat"] = "lat"
        if "osm_lon" in b_df.columns: rename_map["osm_lon"] = "lon"
        
        b_df = b_df.rename(columns=rename_map)

        # 필수 컬럼이 모두 존재하는지 확인
        required_cols = ["stop_id", "lat", "lon"]
        missing_cols = [col for col in required_cols if col not in b_df.columns]
        
        if missing_cols:
            print(f"⚠️ [경고] bus_stop 데이터에 필수 컬럼이 없어 도보 환승에서 제외됩니다.")
            print(f"   - 부족한 컬럼: {missing_cols}")
            print(f"   - 현재 컬럼명: {b_df.columns.tolist()}")
        else:
            dfs_to_concat.append(b_df[["stop_id", "lat", "lon"]])

    all_stops = pd.concat(dfs_to_concat, ignore_index=True).dropna(subset=["lat", "lon"])
    
    all_stops["lat_f"] = all_stops["lat"].astype(float)
    all_stops["lon_f"] = all_stops["lon"].astype(float)

    print(f"    Total stops for walk calculation: {len(all_stops):,}")

    # 좌표 추출
    coords = all_stops[['lat_f', 'lon_f']].values
    stop_ids = all_stops['stop_id'].values

    # K-D Tree 구축 (단순 m 단위 근사치: 위도 1도 ≈ 111km, 경도 1도 ≈ 89km)
    scaled_coords = coords * np.array([111000, 89000])
    tree = cKDTree(scaled_coords)

    # 설정된 거리(400m) 이내의 모든 정류장 쌍 찾기
    pairs = tree.query_pairs(r=DISTANCE_THRESHOLD_M)

    dist_pairs = 0
    for i, j in pairs:
        id1, id2 = stop_ids[i], stop_ids[j]

        # 둘 다 이미 같은 역(station_group)으로 묶인 철도 노드면 중복이므로 스킵
        if id1 in assigned and id2 in assigned:
            continue

        dist = _dist_m(coords[i][0], coords[i][1], coords[j][0], coords[j][1])
        if dist <= DISTANCE_THRESHOLD_M:
            # 1.2m/s (약 4.3km/h) 도보 속도로 환승 시간 계산
            walk_time = max(DEFAULT_MIN_TRANSFER, int(dist / 1.2))
            _add(id1, id2, 2, walk_time, distance_m=dist)
            _add(id2, id1, 2, walk_time, distance_m=dist)
            dist_pairs += 1

    print(f"    Walking transfers (KD-Tree): {dist_pairs} pairs generated")

    # ── 2. Block transfers (type=4: in-seat) ─────────────────────────────
    bt_count = 0
    if not block_transfer.empty:
        for _, bt in block_transfer.iterrows():
            src     = str(bt["source_file"])
            day_raw = str(bt["주중주말"])
            day     = DAY_TYPE_MAP.get(day_raw, day_raw)
            arr_jct = str(bt.get("junction_arrive_uid", ""))
            dep_jct = str(bt.get("junction_depart_uid", ""))
            arr_tid = _make_trip_id(src, str(bt["arriving_trip"]), day)
            dep_tid = _make_trip_id(src, str(bt["departing_trip"]), day)

            stop_id = arr_jct if arr_jct else dep_jct
            rows.append({
                "from_stop_id":      stop_id,
                "to_stop_id":        dep_jct if dep_jct else stop_id,
                "transfer_type":     4,
                "min_transfer_time": int(bt.get("gap_seconds", 0)),
                "from_trip_id":      arr_tid,
                "to_trip_id":        dep_tid,
                "distance_m":        0,
            })
            bt_count += 1

    df = pd.DataFrame(rows)
    df.to_csv(out / "transfers.txt", index=False)
    print(f"  transfers.txt: {len(df):,} rows ({bt_count} block transfers)")