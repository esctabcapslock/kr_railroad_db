#!/usr/bin/env python3
"""
extract_station_groups.py — Build station_group.csv from OSM stop_area_group relations.

Output: 03_unique_id/data/station_group.csv
  group_uid   : SG_{8-hex}  (hash of canonical group name + member set)
  group_name  : 대표 역명 (e.g. "서울역")
  station_uid : 해당 물리 역에 속하는 station_uid
  source      : 'osm' | 'distance'  (어떤 방법으로 그룹 확정됐는지)

Logic:
  1. OSM stop_area_group → stop_area → node_id  체인으로 station_uid 매핑 (primary)
  2. station_uid 중 group 미배정분을 400m 거리로 추가 그룹 생성 (fallback)
  3. group_uid가 없는 station_uid는 자기 자신이 single-member 그룹

Usage:
  uv run python3 03_unique_id/extract_station_groups.py
"""
from __future__ import annotations
import csv
import hashlib
import math
from collections import defaultdict
from pathlib import Path

try:
    import osmium
except ImportError:
    raise SystemExit("pyosmium 필요: uv add osmium")

ROOT      = Path(__file__).parent.parent
PBF_PATH  = ROOT / "01_get_pbf" / "data" / "kr_rail_filtered.osm.pbf"
OUT_PATH  = Path(__file__).parent / "data" / "station_group.csv"

KORAIL_CSV = Path(__file__).parent / "data" / "stop_korail_unique.csv"
METRO_CSV  = Path(__file__).parent / "data" / "stop_metro_unique.csv"

DISTANCE_THRESHOLD_M = 400   # fallback 그룹화 반경


# ─────────────────────────────────────────────────────────────────────────────
# OSM 파싱
# ─────────────────────────────────────────────────────────────────────────────

class _OSMHandler(osmium.SimpleHandler):
    def __init__(self) -> None:
        super().__init__()
        # stop_area_group relation_id → {'name', 'area_ids': [rel_id]}
        self.groups: dict[int, dict] = {}
        # stop_area relation_id → {'name', 'node_ids': [node_id]}
        self.areas: dict[int, dict] = {}

    def relation(self, r: osmium.osm.Relation) -> None:
        t = r.tags
        pt = t.get("public_transport", "")
        if pt == "stop_area_group":
            self.groups[r.id] = {
                "name":     t.get("name", ""),
                "name_ko":  t.get("name:ko", ""),
                "area_ids": [m.ref for m in r.members if m.type == "r"],
            }
        elif pt == "stop_area":
            self.areas[r.id] = {
                "name":     t.get("name", ""),
                "node_ids": [m.ref for m in r.members if m.type == "n"],
            }


def _load_osm(pbf: Path) -> tuple[dict, dict]:
    h = _OSMHandler()
    h.apply_file(str(pbf), locations=False)
    return h.groups, h.areas


# ─────────────────────────────────────────────────────────────────────────────
# 우리 station_uid 로드
# ─────────────────────────────────────────────────────────────────────────────

def _parse_osm_id(raw_str: str) -> int | None:
    """'5772099311.0' 또는 '8829280690' 모두 올바르게 int로 변환."""
    s = raw_str.strip()
    if not s or s == "nan":
        return None
    if "." in s:
        s = s.split(".")[0]   # float 표기 제거 ('5772099311.0' → '5772099311')
    try:
        return int(s)
    except ValueError:
        return None


def _load_stations() -> dict[int, dict]:
    """osm_node_id (int) → {station_uid, 역명, lat, lon, source_file}"""
    result: dict[int, dict] = {}
    for fpath, src in [(KORAIL_CSV, "korail"), (METRO_CSV, "metro")]:
        with open(fpath, encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                nid = _parse_osm_id(str(row["osm_id"]))
                if nid is None:
                    continue
                try:
                    lat = float(row["osm_lat"])
                    lon = float(row["osm_lon"])
                except (ValueError, KeyError):
                    lat = lon = 0.0
                uid = row["station_uid"]
                result[nid] = {
                    "station_uid": uid,
                    "역명":       row["역명"],
                    "lat":        lat,
                    "lon":        lon,
                    "source_file": src,
                }
    return result


def _load_all_uids() -> list[dict]:
    """모든 station_uid 목록 (lat/lon 포함)"""
    rows = []
    for fpath, src in [(KORAIL_CSV, "korail"), (METRO_CSV, "metro")]:
        with open(fpath, encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                try:
                    lat = float(row["osm_lat"])
                    lon = float(row["osm_lon"])
                except (ValueError, KeyError):
                    continue
                rows.append({
                    "station_uid": row["station_uid"],
                    "역명":        row["역명"],
                    "lat":         lat,
                    "lon":         lon,
                    "source_file": src,
                })
    return rows


# ─────────────────────────────────────────────────────────────────────────────
# 거리 계산
# ─────────────────────────────────────────────────────────────────────────────

def _dist_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    dlat = (lat1 - lat2) * 111000
    dlon = (lon1 - lon2) * 89000
    return math.sqrt(dlat * dlat + dlon * dlon)


# ─────────────────────────────────────────────────────────────────────────────
# group_uid 생성
# ─────────────────────────────────────────────────────────────────────────────

def _make_group_uid(seed: str) -> str:
    return "SG_" + hashlib.sha256(seed.encode()).hexdigest()[:8]


# ─────────────────────────────────────────────────────────────────────────────
# 메인 로직
# ─────────────────────────────────────────────────────────────────────────────

def build() -> None:
    print("▶ OSM PBF 파싱 중...")
    osm_groups, osm_areas = _load_osm(PBF_PATH)
    print(f"  stop_area_group: {len(osm_groups)}개, stop_area: {len(osm_areas)}개")

    print("▶ station_uid 로드 중...")
    node_to_uid = _load_stations()
    all_uids    = _load_all_uids()
    print(f"  osm_id 매칭 가능 station_uid: {len(node_to_uid)}개 (총 {len(all_uids)}개)")

    # ── 1. OSM stop_area_group → station_uid 매핑 ─────────────────────────
    # group_uid → set of station_uids
    osm_group_members: dict[str, set[str]] = {}
    osm_group_names:   dict[str, str]      = {}

    for gid, g in osm_groups.items():
        g_name = g["name_ko"] or g["name"]
        g_uid  = _make_group_uid(f"osm_{gid}")
        members: set[str] = set()
        for aid in g["area_ids"]:
            area = osm_areas.get(aid, {})
            for nid in area.get("node_ids", []):
                info = node_to_uid.get(nid)
                if info:
                    members.add(info["station_uid"])
        if members:
            osm_group_members[g_uid] = members
            osm_group_names[g_uid]   = g_name

    assigned: set[str] = {uid for mset in osm_group_members.values() for uid in mset}
    print(f"  OSM group 배정 station_uid: {len(assigned)}개 ({len(osm_group_members)}개 그룹)")

    # ── 2. 미배정 station_uid 거리 기반 fallback ─────────────────────────
    unassigned = [u for u in all_uids if u["station_uid"] not in assigned]
    dist_group_members: dict[str, set[str]] = {}
    dist_group_names:   dict[str, str]      = {}
    dist_assigned: set[str] = set()

    # 간단한 greedy 클러스터링 (정렬 후 순서대로 가장 가까운 그룹에 배정)
    # 이미 배정된 그룹의 centroid를 기준으로 비교
    groups_by_centroid: list[dict] = []  # {uid, name, lats, lons, members}

    for u in unassigned:
        if u["station_uid"] in dist_assigned:
            continue
        lat0, lon0 = u["lat"], u["lon"]
        if lat0 == 0.0 and lon0 == 0.0:
            continue
        best_g = None
        best_d = DISTANCE_THRESHOLD_M
        for g in groups_by_centroid:
            c_lat = sum(g["lats"]) / len(g["lats"])
            c_lon = sum(g["lons"]) / len(g["lons"])
            d = _dist_m(lat0, lon0, c_lat, c_lon)
            if d < best_d:
                best_d = d
                best_g = g
        if best_g:
            best_g["members"].add(u["station_uid"])
            best_g["lats"].append(lat0)
            best_g["lons"].append(lon0)
            dist_assigned.add(u["station_uid"])
        else:
            # 새 단독 그룹 — 다른 미배정 항목과 가까운지도 검사
            close_peers = [
                v for v in unassigned
                if v["station_uid"] != u["station_uid"]
                and v["station_uid"] not in dist_assigned
                and v["lat"] != 0.0
                and _dist_m(lat0, lon0, v["lat"], v["lon"]) <= DISTANCE_THRESHOLD_M
            ]
            g_uid = _make_group_uid(f"dist_{u['station_uid']}")
            members = {u["station_uid"]} | {v["station_uid"] for v in close_peers}
            lats = [u["lat"]] + [v["lat"] for v in close_peers]
            lons = [u["lon"]] + [v["lon"] for v in close_peers]
            groups_by_centroid.append({"uid": g_uid, "name": u["역명"],
                                       "members": members, "lats": lats, "lons": lons})
            dist_assigned.update(members)
            if len(members) > 1:
                dist_group_members[g_uid] = members
                dist_group_names[g_uid]   = u["역명"]

    # ── 3. 출력 ────────────────────────────────────────────────────────────
    out_rows: list[dict] = []

    for g_uid, members in osm_group_members.items():
        g_name = osm_group_names[g_uid]
        for s_uid in sorted(members):
            out_rows.append({
                "group_uid":   g_uid,
                "group_name":  g_name,
                "station_uid": s_uid,
                "source":      "osm",
            })

    for g_uid, members in dist_group_members.items():
        g_name = dist_group_names[g_uid]
        for s_uid in sorted(members):
            out_rows.append({
                "group_uid":   g_uid,
                "group_name":  g_name,
                "station_uid": s_uid,
                "source":      "distance",
            })

    # 정렬: group_uid → station_uid
    out_rows.sort(key=lambda r: (r["group_uid"], r["station_uid"]))

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT_PATH, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["group_uid", "group_name", "station_uid", "source"])
        w.writeheader()
        w.writerows(out_rows)

    multi = sum(1 for v in osm_group_members.values() if len(v) > 1) + \
            sum(1 for v in dist_group_members.values() if len(v) > 1)
    print(f"✅ {OUT_PATH}")
    print(f"   총 {len(out_rows)}행 (multi-member 그룹: {multi}개)")


if __name__ == "__main__":
    build()
