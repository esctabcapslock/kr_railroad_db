"""
04_platform_exit/make_platform.py

station_uid 별로 플랫폼과 출구를 생성합니다.

입력:
  - 03_unique_id/data/stop_korail_unique.csv
  - 03_unique_id/data/stop_metro_unique.csv
  - 04_platform_exit/data/platform_manual.csv  (수동 지정, 선택)
  - 04_platform_exit/data/exit_manual.csv      (수동 지정, 선택)
  - 01_get_pbf/data/kr_rail_filtered.osm.pbf   (OSM 원본)

출력:
  - 04_platform_exit/data/platform.csv
  - 04_platform_exit/data/exit.csv

플랫폼 ID: PF_<station_uid 8자리hex>_<번호>
출구 ID  : EX_<station_uid 8자리hex>_<번호>

방향 계산:
  route relation의 way들을 chain으로 연결 → shapely LineString 생성 →
  각 stop_position을 projection하여 경로상 거리를 구함 →
  거리 순 정렬로 stop 순서 확정 → 다음 stop의 station_uid 를 방향으로 기록.
  (OSM route member 순서에 의존하지 않아 순서 보장 문제 회피)
"""

# %%
import os
import re
from math import radians, cos, sin, asin, sqrt

import osmium as o
import pandas as pd
from shapely.geometry import LineString, Point
from tqdm import tqdm

# =============================================================================
# 경로 설정
# =============================================================================
BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)

KORAIL_CSV = os.path.join(ROOT, "03_unique_id", "data", "stop_korail_unique.csv")
METRO_CSV  = os.path.join(ROOT, "03_unique_id", "data", "stop_metro_unique.csv")
PBF_FILE   = os.path.join(ROOT, "01_get_pbf", "data", "kr_rail_filtered.osm.pbf")
MANUAL_PF  = os.path.join(BASE, "data", "platform_manual.csv")
MANUAL_EX  = os.path.join(BASE, "data", "exit_manual.csv")
OUT_PF     = os.path.join(BASE, "data", "platform.csv")
OUT_EX     = os.path.join(BASE, "data", "exit.csv")


# =============================================================================
# 헬퍼
# =============================================================================
def short_uid(station_uid: str) -> str:
    return station_uid.split("_")[-1][:8]

def make_platform_uid(station_uid: str, suffix) -> str:
    return f"PF_{short_uid(station_uid)}_{suffix}"

def make_exit_uid(station_uid: str, suffix) -> str:
    return f"EX_{short_uid(station_uid)}_{suffix}"

def is_valid_platform_no(ref: str) -> bool:
    """
    순수 숫자이고 1~99 범위인 경우만 유효한 승강장 번호로 인정.
    K248, P144-1, A02, U121 같은 역번호 형식은 False.
    """
    if not ref:
        return False
    return bool(re.fullmatch(r'\d{1,2}', ref)) and 1 <= int(ref) <= 99


# =============================================================================
# 1단계: 역 목록 로드
# =============================================================================
print("1단계: 역 목록 로드...")

dk = pd.read_csv(KORAIL_CSV)
dm = pd.read_csv(METRO_CSV)
dk["source"] = "korail"
dm["source"] = "metro"
dk = dk.rename(columns={"노선명": "line_name", "역명": "station_name"})
dm = dm.rename(columns={"노선명": "line_name", "역명": "station_name"})

cols = ["station_uid", "line_name", "station_name",
        "osm_id", "osm_type", "osm_lat", "osm_lon",
        "osm_match", "source"]
all_stops = pd.concat([dk[cols], dm[cols]], ignore_index=True)

def pick_representative(group):
    matched = group[group["osm_match"] == "matched"]
    return matched.iloc[[0]] if not matched.empty else group.iloc[[0]]

stations = (
    all_stops.groupby("station_uid", sort=False)
    .apply(pick_representative, include_groups=False)
    .reset_index(level=0)
    .reset_index(drop=True)
)
print(f"  총 고유 station_uid: {len(stations)}")

# 역사 node_id → station_uid 매핑 (stop_area 경유해서 stop_position 매핑에 사용)
station_node_to_uid: dict[int, str] = {}
for _, row in all_stops.iterrows():
    if pd.notna(row["osm_id"]):
        try:
            station_node_to_uid[int(row["osm_id"])] = row["station_uid"]
        except (ValueError, TypeError):
            pass


# =============================================================================
# 2단계: OSM PBF 스캔
# =============================================================================
print("2단계: OSM PBF 스캔...")

osm_stops      = {}   # node_id → {coords:(lon,lat), tags}
osm_entrances  = {}   # node_id → {coords, tags}
osm_platforms  = {}   # node_id → {coords, tags}
stop_areas     = {}   # rel_id  → {tags, node_ids, way_ids}
route_rels     = {}   # rel_id  → {tags, stop_members:[(nid,role)], way_ids:[]}
railway_ways   = {}   # way_id  → {node_ids:[], coords:[(lon,lat)]}


class RailScanner(o.SimpleHandler):
    def node(self, n):
        if not n.tags:
            return
        tags = {t.k: t.v for t in n.tags}
        pt = tags.get("public_transport")
        rw = tags.get("railway")
        if pt == "stop_position" or rw == "stop":
            osm_stops[n.id] = {"coords": (n.location.lon, n.location.lat), "tags": tags}
        if rw in {"subway_entrance", "train_station_entrance"}:
            osm_entrances[n.id] = {"coords": (n.location.lon, n.location.lat), "tags": tags}
        if pt == "platform" or rw == "platform":
            osm_platforms[n.id] = {"coords": (n.location.lon, n.location.lat), "tags": tags}

    def way(self, w):
        if not w.tags:
            return
        tags = {t.k: t.v for t in w.tags}
        if tags.get("railway") in {"rail", "subway", "light_rail", "monorail", "tram", "narrow_gauge"}:
            nids   = [nd.ref for nd in w.nodes]
            coords = [(nd.lon, nd.lat) for nd in w.nodes if nd.location.valid()]
            if len(coords) >= 2:
                railway_ways[w.id] = {"node_ids": nids, "coords": coords}

    def relation(self, r):
        if not r.tags:
            return
        tags = {t.k: t.v for t in r.tags}
        typ = tags.get("type")
        pt  = tags.get("public_transport")
        rt  = tags.get("route")

        if typ == "public_transport" and pt == "stop_area":
            if tags.get("bus") == "yes" and tags.get("subway") != "yes" and tags.get("train") != "yes":
                return
            stop_areas[r.id] = {
                "tags": tags,
                "node_ids": [m.ref for m in r.members if m.type == "n"],
                "way_ids":  [m.ref for m in r.members if m.type == "w"],
            }

        if typ == "route" and rt in {"subway", "light_rail", "train", "tram", "monorail", "ferry"}:
            stop_members = [
                (m.ref, m.role) for m in r.members
                if m.type == "n" and ("stop" in m.role or m.role == "")
            ]
            # role이 빈 경우는 stop_position이 아닐 수 있으므로 실제 stop만 사용
            stop_members = [(nid, role) for nid, role in stop_members if "stop" in role]
            way_ids = [m.ref for m in r.members if m.type == "w"]
            route_rels[r.id] = {
                "tags": tags,
                "stop_members": stop_members,
                "way_ids": way_ids,
            }


if os.path.exists(PBF_FILE):
    scanner = RailScanner()
    scanner.apply_file(PBF_FILE, locations=True)
    print(f"  stop_positions={len(osm_stops)}, entrances={len(osm_entrances)}, "
          f"platforms(node)={len(osm_platforms)}, stop_areas={len(stop_areas)}, "
          f"route_rels={len(route_rels)}, railway_ways={len(railway_ways)}")
else:
    print(f"  [경고] PBF 파일 없음: {PBF_FILE}")

# stop_area 역방향 인덱스
node_to_areas: dict[int, list] = {}
for rel_id, sa in stop_areas.items():
    for nid in sa["node_ids"]:
        node_to_areas.setdefault(nid, []).append(rel_id)

# stop_position node_id → station_uid 매핑 구축
#   역사 node(station_node_to_uid)와 stop_position이 같은 stop_area에 속하는 점을 이용.
#   stop_area 내 station node로 uid를 확정한 뒤, 같은 stop_area의 stop_position들에 부여.
stop_area_to_uid: dict[int, str] = {}        # stop_area rel_id → station_uid
for rel_id, sa in stop_areas.items():
    for nid in sa["node_ids"]:
        uid = station_node_to_uid.get(nid)
        if uid:
            stop_area_to_uid[rel_id] = uid
            break

stop_pos_to_uid: dict[int, str] = {}         # stop_position node_id → station_uid
for rel_id, sa in stop_areas.items():
    uid = stop_area_to_uid.get(rel_id)
    if not uid:
        continue
    for nid in sa["node_ids"]:
        if nid in osm_stops:
            stop_pos_to_uid[nid] = uid

print(f"  stop_pos_to_uid 매핑: {len(stop_pos_to_uid)}")


# =============================================================================
# 3단계: route relation → stop 방향(다음 역) 계산
#   - 각 route의 way들을 greedy chain으로 연결 → LineString 구성
#   - stop_position들을 projection하여 경로상 거리 계산 → 거리 순 정렬
#   - stop[i] 의 방향 = stop[i+1] 의 station_uid
# =============================================================================
print("3단계: stop 방향 계산...")


def build_way_chain(way_ids: list) -> list:
    """
    주어진 way_id 목록을 연결하여 순서가 있는 (lon, lat) 리스트를 반환.
    노드 ID 매칭으로 연결, gap 발생 시 기하학적으로 가장 가까운 way를 붙임.
    """
    avail = {wid: railway_ways[wid] for wid in way_ids if wid in railway_ways}
    if not avail:
        return []

    remaining = set(avail.keys())
    start_id  = next(iter(remaining))
    remaining.remove(start_id)

    chain_nids   = list(avail[start_id]["node_ids"])
    chain_coords = list(avail[start_id]["coords"])

    while remaining:
        last_node  = chain_nids[-1]
        first_node = chain_nids[0]
        matched = False

        for wid in list(remaining):
            nids   = avail[wid]["node_ids"]
            coords = avail[wid]["coords"]
            if nids[0] == last_node:
                chain_nids.extend(nids[1:]);    chain_coords.extend(coords[1:])
            elif nids[-1] == last_node:
                chain_nids.extend(nids[-2::-1]); chain_coords.extend(coords[-2::-1])
            elif nids[-1] == first_node:
                chain_nids   = list(nids[:-1])   + chain_nids
                chain_coords = list(coords[:-1]) + chain_coords
            elif nids[0] == first_node:
                chain_nids   = list(nids[:0:-1])  + chain_nids
                chain_coords = list(coords[:0:-1]) + chain_coords
            else:
                continue
            remaining.remove(wid)
            matched = True
            break

        if not matched:
            # gap: 마지막 좌표에서 endpoint가 가장 가까운 way를 append
            lx, ly = chain_coords[-1]
            best_wid, best_flip, best_d2 = None, False, float("inf")
            for wid in remaining:
                coords = avail[wid]["coords"]
                d0 = (coords[0][0] - lx) ** 2 + (coords[0][1] - ly) ** 2
                dN = (coords[-1][0] - lx) ** 2 + (coords[-1][1] - ly) ** 2
                d, flip = (d0, False) if d0 <= dN else (dN, True)
                if d < best_d2:
                    best_d2, best_wid, best_flip = d, wid, flip
            nids   = list(avail[best_wid]["node_ids"])
            coords = list(avail[best_wid]["coords"])
            if best_flip:
                nids, coords = nids[::-1], coords[::-1]
            chain_nids.extend(nids)
            chain_coords.extend(coords)
            remaining.remove(best_wid)

    return chain_coords


def order_stops_on_chain(chain_coords: list, stop_node_ids: list) -> list:
    """
    stop_node_ids 를 chain_coords 에 projection하여 경로상 거리 순으로 정렬.
    Returns: [node_id, ...] (정렬됨)
    """
    if len(chain_coords) < 2:
        return stop_node_ids
    line = LineString(chain_coords)
    scored = []
    for nid in stop_node_ids:
        if nid not in osm_stops:
            continue
        lon, lat = osm_stops[nid]["coords"]
        dist = line.project(Point(lon, lat))
        scored.append((nid, dist))
    scored.sort(key=lambda x: x[1])
    return [nid for nid, _ in scored]


# stop_node_id → set of next-station uids
stop_direction: dict[int, set] = {}

for rel_id, route in tqdm(route_rels.items(), desc="route 방향"):
    stop_nids = [nid for nid, _ in route["stop_members"] if nid in osm_stops]
    if len(stop_nids) < 2:
        continue

    chain = build_way_chain(route["way_ids"])
    if chain:
        ordered = order_stops_on_chain(chain, stop_nids)
    else:
        # way 없음: stop member 순서 그대로 사용 (차선책)
        ordered = stop_nids

    for i in range(len(ordered) - 1):
        cur_nid = ordered[i]
        nxt_nid = ordered[i + 1]
        nxt_uid = stop_pos_to_uid.get(nxt_nid)
        if nxt_uid:
            stop_direction.setdefault(cur_nid, set()).add(nxt_uid)

print(f"  방향 확보된 stop_position: {len(stop_direction)}")


# =============================================================================
# 4단계: 수동 입력 CSV 로드
# =============================================================================
def load_manual_csv(path, comment_char="#"):
    if not os.path.exists(path):
        return pd.DataFrame()
    rows = []
    with open(path, encoding="utf-8-sig") as f:
        header = None
        for line in f:
            stripped = line.strip()
            if stripped.startswith(comment_char) or not stripped:
                continue
            if header is None:
                header = stripped.split(",")
                continue
            rows.append(stripped.split(",", len(header) - 1))
    if header is None:
        return pd.DataFrame()
    return pd.DataFrame(rows, columns=header)

manual_pf = load_manual_csv(MANUAL_PF)
manual_ex = load_manual_csv(MANUAL_EX)
print(f"4단계: 수동 플랫폼 {len(manual_pf)}행, 수동 출구 {len(manual_ex)}행 로드")


# =============================================================================
# 5단계: 역별 플랫폼 생성
# =============================================================================
print("5단계: 플랫폼 생성...")

platform_rows = []

for _, st in tqdm(stations.iterrows(), total=len(stations), desc="플랫폼"):
    uid       = st["station_uid"]
    osm_id_f  = st["osm_id"]
    osm_match = st["osm_match"]
    lat       = st["osm_lat"]
    lon       = st["osm_lon"]
    is_korail = st["source"] == "korail"

    # ── 수동 지정 우선 ──────────────────────────────────────────────────────
    if not manual_pf.empty and uid in manual_pf["station_uid"].values:
        for _, mrow in manual_pf[manual_pf["station_uid"] == uid].iterrows():
            pno       = mrow.get("platform_no", "")
            osm_mid   = mrow.get("osm_id", "")
            osm_mtype = mrow.get("osm_type", "")
            dirs      = mrow.get("direction_station_uids", "")
            pf_uid    = make_platform_uid(uid, pno if pno else "1")
            plat_lat, plat_lon = lat, lon
            if osm_mid and osm_mtype == "node":
                try:
                    nid = int(float(osm_mid))
                    if nid in osm_stops:
                        plat_lon, plat_lat = osm_stops[nid]["coords"]
                    elif nid in osm_platforms:
                        plat_lon, plat_lat = osm_platforms[nid]["coords"]
                except (ValueError, TypeError):
                    pass
            platform_rows.append({
                "platform_uid": pf_uid, "station_uid": uid,
                "platform_no": pno, "osm_id": osm_mid, "osm_type": osm_mtype,
                "lat": plat_lat, "lon": plat_lon,
                "direction_station_uids": dirs, "is_virtual": False,
                "note": mrow.get("note", "manual"),
            })
        continue

    # ── OSM 매칭 역: stop_area 내 stop_position ────────────────────────────
    if osm_match == "matched" and pd.notna(osm_id_f):
        station_osm_id = int(osm_id_f)
        area_ids = node_to_areas.get(station_osm_id, [])

        seen_nids = set()
        area_stops = []
        for area_id in area_ids:
            for nid in stop_areas[area_id]["node_ids"]:
                if nid in osm_stops and nid not in seen_nids:
                    seen_nids.add(nid)
                    area_stops.append((nid, osm_stops[nid]))

        if area_stops:
            pf_idx = 1
            for nid, sdata in area_stops:
                tags = sdata["tags"]
                plat_lon, plat_lat = sdata["coords"]

                # platform_no: 순수 1~99 숫자 ref만 인정
                ref = tags.get("ref", "")
                if is_valid_platform_no(ref):
                    pno = ref
                elif is_korail:
                    pno = str(pf_idx)
                else:
                    pno = ""

                pf_uid = make_platform_uid(uid, pno if pno else str(pf_idx))

                # 방향: route projection 결과 사용
                dirs = ";".join(sorted(stop_direction.get(nid, set())))

                platform_rows.append({
                    "platform_uid": pf_uid, "station_uid": uid,
                    "platform_no": pno, "osm_id": nid, "osm_type": "node",
                    "lat": plat_lat, "lon": plat_lon,
                    "direction_station_uids": dirs, "is_virtual": False,
                    "note": "osm_stop_position",
                })
                pf_idx += 1
            continue

    # ── 가상 플랫폼 ─────────────────────────────────────────────────────────
    labels = ["1"] if is_korail else ["up", "down"]
    for lbl in labels:
        platform_rows.append({
            "platform_uid": make_platform_uid(uid, lbl),
            "station_uid": uid, "platform_no": "",
            "osm_id": "", "osm_type": "",
            "lat": lat if pd.notna(lat) else "",
            "lon": lon if pd.notna(lon) else "",
            "direction_station_uids": "", "is_virtual": True,
            "note": f"virtual_{lbl}",
        })

platform_df = pd.DataFrame(platform_rows)
filled = (platform_df["direction_station_uids"] != "") & (~platform_df["is_virtual"])
print(f"  생성된 플랫폼: {len(platform_df)} (가상: {platform_df['is_virtual'].sum()})")
print(f"  방향 채워진 플랫폼: {filled.sum()} / {(~platform_df['is_virtual']).sum()}")


# =============================================================================
# 6단계: 역별 출구 생성
# =============================================================================
print("6단계: 출구 생성...")

exit_rows = []

for _, st in tqdm(stations.iterrows(), total=len(stations), desc="출구"):
    uid       = st["station_uid"]
    osm_id_f  = st["osm_id"]
    osm_match = st["osm_match"]
    lat       = st["osm_lat"]
    lon       = st["osm_lon"]

    if not manual_ex.empty and uid in manual_ex["station_uid"].values:
        for _, mrow in manual_ex[manual_ex["station_uid"] == uid].iterrows():
            eno       = mrow.get("exit_no", "")
            osm_mid   = mrow.get("osm_id", "")
            osm_mtype = mrow.get("osm_type", "node")
            ex_uid    = make_exit_uid(uid, eno if eno else "1")
            ex_lat, ex_lon = lat, lon
            if osm_mid:
                try:
                    nid = int(float(osm_mid))
                    if nid in osm_entrances:
                        ex_lon, ex_lat = osm_entrances[nid]["coords"]
                except (ValueError, TypeError):
                    pass
            exit_rows.append({
                "exit_uid": ex_uid, "station_uid": uid, "exit_no": eno,
                "osm_id": osm_mid, "osm_type": osm_mtype,
                "lat": ex_lat, "lon": ex_lon,
                "is_virtual": False, "note": mrow.get("note", "manual"),
            })
        continue

    if osm_match == "matched" and pd.notna(osm_id_f):
        station_osm_id = int(osm_id_f)
        area_ids = node_to_areas.get(station_osm_id, [])
        seen = set()
        area_entrances = []
        for area_id in area_ids:
            for nid in stop_areas[area_id]["node_ids"]:
                if nid in osm_entrances and nid not in seen:
                    seen.add(nid)
                    area_entrances.append((nid, osm_entrances[nid]))

        if area_entrances:
            for nid, edata in area_entrances:
                tags = edata["tags"]
                ex_lon, ex_lat = edata["coords"]
                ref  = tags.get("ref", "")
                name = tags.get("name", "")
                m    = re.search(r"(\d+)번?\s*출구", name)
                eno  = ref if ref.isdigit() else (m.group(1) if m else "")
                exit_rows.append({
                    "exit_uid": make_exit_uid(uid, eno if eno else str(nid)),
                    "station_uid": uid, "exit_no": eno,
                    "osm_id": nid, "osm_type": "node",
                    "lat": ex_lat, "lon": ex_lon,
                    "is_virtual": False, "note": "osm_entrance",
                })
            continue

    exit_rows.append({
        "exit_uid": make_exit_uid(uid, "1"),
        "station_uid": uid, "exit_no": "",
        "osm_id": "", "osm_type": "",
        "lat": lat if pd.notna(lat) else "",
        "lon": lon if pd.notna(lon) else "",
        "is_virtual": True, "note": "virtual",
    })

exit_df = pd.DataFrame(exit_rows)
print(f"  생성된 출구: {len(exit_df)} (가상: {exit_df['is_virtual'].sum()})")


# =============================================================================
# 7단계: 저장
# =============================================================================
os.makedirs(os.path.join(BASE, "data"), exist_ok=True)
platform_df.to_csv(OUT_PF, index=False, encoding="utf-8-sig")
exit_df.to_csv(OUT_EX, index=False, encoding="utf-8-sig")
print(f"\n저장 완료:")
print(f"  {OUT_PF}")
print(f"  {OUT_EX}")
