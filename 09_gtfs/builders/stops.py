"""stops.txt builder — rail stations + bus stops.

station_group.csv (03_unique_id/data/) 를 읽어 GTFS parent_station 개념 적용:
  - 멀티-member 그룹 → SG_xxx 가상 노드 (location_type=1, parent_station="")
  - 개별 rail stop → location_type=0, parent_station=SG_xxx (또는 자기 uid 단독)
  - Bus stop → location_type=0, parent_station="" (변경 없음)
"""
import csv
from collections import defaultdict
from pathlib import Path

import pandas as pd


def build(
    stop_korail: pd.DataFrame,
    stop_metro: pd.DataFrame,
    bus_stop: pd.DataFrame,
    station_group_csv: Path,
    out: Path,
) -> None:
    # ── station_group 로드 ────────────────────────────────────────────────
    # group_uid → list of station_uid  (multi-member만 의미 있음)
    group_of: dict[str, str] = {}        # station_uid → group_uid
    group_name: dict[str, str] = {}      # group_uid → 대표 역명
    group_members: dict[str, list[str]] = defaultdict(list)

    if station_group_csv.exists():
        with open(station_group_csv, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                group_members[r["group_uid"]].append(r["station_uid"])
                group_of[r["station_uid"]] = r["group_uid"]
                group_name[r["group_uid"]] = r["group_name"]

    # 단독 그룹(member 1개)은 parent_station 의미 없음 → 필터
    multi_groups = {gid for gid, members in group_members.items() if len(members) > 1}

    rows: list[dict] = []
    emitted_groups: set[str] = set()

    def _rail_row(uid: str, name: str, lat: float, lon: float) -> dict:
        gid = group_of.get(uid, "")
        if gid and gid in multi_groups:
            parent = gid
            loc_type = 0    # 개별 플랫폼/역사 노드
        else:
            parent = ""
            loc_type = 1    # 단독 역 (GTFS 기존 방식 유지)
        return {
            "stop_id":        uid,
            "stop_name":      name,
            "stop_lat":       lat,
            "stop_lon":       lon,
            "location_type":  loc_type,
            "parent_station": parent,
        }

    def _maybe_emit_group(uid: str, lat: float, lon: float) -> None:
        """필요 시 parent 그룹 노드(location_type=1) 먼저 삽입."""
        gid = group_of.get(uid, "")
        if not gid or gid not in multi_groups or gid in emitted_groups:
            return
        emitted_groups.add(gid)
        rows.append({
            "stop_id":        gid,
            "stop_name":      group_name.get(gid, ""),
            "stop_lat":       lat,     # 첫 번째 멤버 좌표로 대략 위치
            "stop_lon":       lon,
            "location_type":  1,       # GTFS station (parent)
            "parent_station": "",
        })

    # ── Korail ───────────────────────────────────────────────────────────
    for _, r in stop_korail.iterrows():
        lat = r.get("osm_lat") or r.get("lat")
        lon = r.get("osm_lon") or r.get("lon")
        if pd.isna(lat) or pd.isna(lon):
            continue
        lat, lon = round(float(lat), 7), round(float(lon), 7)
        uid = r["station_uid"]
        _maybe_emit_group(uid, lat, lon)
        rows.append(_rail_row(uid, r["역명"], lat, lon))

    # ── Metro ────────────────────────────────────────────────────────────
    for _, r in stop_metro.iterrows():
        lat = r.get("osm_lat") or r.get("lat")
        lon = r.get("osm_lon") or r.get("lon")
        if pd.isna(lat) or pd.isna(lon):
            continue
        lat, lon = round(float(lat), 7), round(float(lon), 7)
        uid = r["station_uid"]
        _maybe_emit_group(uid, lat, lon)
        rows.append(_rail_row(uid, r["역명"], lat, lon))

    # ── Bus stops ────────────────────────────────────────────────────────
    for _, r in bus_stop.iterrows():
        if pd.isna(r["lat"]) or pd.isna(r["lon"]):
            continue
        rows.append({
            "stop_id":        r["stop_uid"],
            "stop_name":      r["stop_name"],
            "stop_lat":       round(float(r["lat"]), 7),
            "stop_lon":       round(float(r["lon"]), 7),
            "location_type":  0,
            "parent_station": "",
        })

    df = pd.DataFrame(rows).drop_duplicates(subset=["stop_id"])
    df.to_csv(out / "stops.txt", index=False)

    n_groups  = sum(df["location_type"] == 1)
    n_rail    = sum((df["location_type"] == 0) & df["stop_id"].str.startswith("ST_"))
    n_bus     = sum(df["stop_id"].str.startswith("BS_"))
    print(f"  stops.txt: {len(df)} stops "
          f"({len(emitted_groups)} station groups, {n_groups} parent nodes, "
          f"{n_rail} rail stops, {n_bus} bus stops)")
