"""
06_fare/patch_metro_network.py
fare_network_edge.csv에 누락된 수도권 광역철도 노선 엣지를 추가한다.

현재 누락 노선:
  - 수인분당선 (분당선+수인선)  FL_수인분당선
  - 신분당선                    FL_신분당선  (stop_korail_unique.csv에 있음)
  - 경의중앙선 (중앙선 구간)    FL_경의중앙선
  - 경강선 (성남~여주)          FL_경강선    (추후)
  - GTX-A                       FL_GTX-A    (추후)

방법:
  1. GTFS stop_times에서 각 노선의 대표 trip 추출 → stop_id 목록 + 역명
  2. stop_korail.csv의 역간 거리 데이터와 역명으로 매핑
  3. 인접 stop_id 쌍의 거리를 계산해 fare_network_edge.csv에 추가
"""
import csv
import hashlib
import os
from pathlib import Path

ROOT = Path(__file__).parent.parent
GTFS_DIR  = ROOT / "09_gtfs" / "out"
RAW_DIR   = ROOT / "00_raw_data" / "data"
UNIQUE_DIR = ROOT / "03_unique_id" / "data"
OUT_DIR   = Path(__file__).parent / "out"

EDGE_FILE = OUT_DIR / "fare_network_edge.csv"


def make_edge_uid(uid_a: str, uid_b: str, line_uid: str) -> str:
    a, b = sorted([uid_a, uid_b])
    return "ED_" + hashlib.md5(f"{a}_{b}_{line_uid}".encode()).hexdigest()[:10]


def load_stops_txt() -> dict[str, str]:
    """stop_id → stop_name"""
    m = {}
    with open(GTFS_DIR / "stops.txt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            m[r["stop_id"]] = r["stop_name"]
    return m


def load_stop_times_for_route(line_uid: str) -> list[str]:
    """해당 line_uid를 사용하는 첫 번째 trip의 stop_id 순서 반환."""
    # trips.txt에서 route → trip_id 찾기
    trip_id = None
    with open(GTFS_DIR / "trips.txt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r.get("line_uid", "") == line_uid or \
               _route_has_line_uid(r["route_id"], line_uid):
                trip_id = r["trip_id"]
                break
    if not trip_id:
        print(f"  [warn] No trip found for line_uid={line_uid}")
        return []
    # stop_times에서 해당 trip의 stop_id 목록 추출
    rows = []
    with open(GTFS_DIR / "stop_times.txt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["trip_id"] == trip_id:
                rows.append((int(r["stop_sequence"]), r["stop_id"]))
    rows.sort()
    return [sid for _, sid in rows]


def _route_has_line_uid(route_id: str, line_uid: str) -> bool:
    """routes.txt에서 route_id의 line_uid 확인."""
    # 캐시 없이 간단히 처리
    return False


def load_routes_line_uid() -> dict[str, str]:
    """route_id → line_uid"""
    m = {}
    with open(GTFS_DIR / "routes.txt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            m[r["route_id"]] = r.get("line_uid", "")
    return m


def load_stop_times_for_line(line_uid: str, route_line_uid: dict[str, str]) -> list[str]:
    """line_uid에 해당하는 첫 번째 trip의 stop_id 순서 반환."""
    # 해당 line_uid를 가진 route_id 목록
    route_ids = {rid for rid, lu in route_line_uid.items() if lu == line_uid}

    trip_id = None
    with open(GTFS_DIR / "trips.txt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["route_id"] in route_ids and r["service_id"] == "DAY":
                trip_id = r["trip_id"]
                break

    if not trip_id:
        print(f"  [warn] No trip found for {line_uid}")
        return []

    rows = []
    with open(GTFS_DIR / "stop_times.txt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["trip_id"] == trip_id:
                rows.append((int(r["stop_sequence"]), r["stop_id"]))
    rows.sort()
    return [sid for _, sid in rows]


def load_korail_distances(line_no: int) -> dict[str, float]:
    """stop_korail.csv에서 해당 노선번호의 역명 → 누계거리 매핑."""
    m: dict[str, float] = {}
    with open(RAW_DIR / "stop_korail.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if str(r.get("노선번호", "")).strip() == str(line_no):
                name = r.get("역명", "").strip()
                try:
                    cum = float(r.get("누계", "0") or 0)
                    if name and name not in m:  # 첫 등장 우선
                        m[name] = cum
                except ValueError:
                    pass
    return m


def load_korail_unique_distances(line_name: str) -> dict[str, float]:
    """stop_korail_unique.csv에서 특정 노선명의 역명 → 누계거리."""
    m: dict[str, float] = {}
    with open(UNIQUE_DIR / "stop_korail_unique.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r.get("노선명", "").strip() == line_name:
                name = r.get("역명", "").strip()
                uid  = r.get("station_uid", "").strip()
                try:
                    cum = float(r.get("누계", "0") or 0)
                    if uid and name:
                        m[uid] = cum   # uid → cum
                except ValueError:
                    pass
    return m  # uid → cum


def load_existing_edge_keys() -> set[tuple]:
    """이미 있는 엣지의 (uid_a, uid_b, line_uid) 집합."""
    keys = set()
    with open(EDGE_FILE, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            keys.add((r["station_uid_a"], r["station_uid_b"], r["line_uid"]))
    return keys


def build_edges_from_gtfs_and_korail(
    line_uid: str,
    gtfs_stop_ids: list[str],
    stop_names: dict[str, str],
    name_to_cum: dict[str, float],
    existing_keys: set[tuple],
    fare_zone: str = "수도권_내",
) -> list[dict]:
    """GTFS stop_id 목록 + 역명→누계거리 매핑으로 엣지 생성."""
    # stop_id → 누계거리 매핑
    uid_to_cum: dict[str, float] = {}
    unmatched = []
    for sid in gtfs_stop_ids:
        name = stop_names.get(sid, "")
        if name in name_to_cum:
            uid_to_cum[sid] = name_to_cum[name]
        else:
            unmatched.append((sid, name))

    if unmatched:
        print(f"  [warn] {line_uid} 미매핑 역: {unmatched}")

    # 인접 쌍 엣지 생성 (순서대로)
    edges = []
    matched_ids = [sid for sid in gtfs_stop_ids if sid in uid_to_cum]
    for i in range(len(matched_ids) - 1):
        a = matched_ids[i]
        b = matched_ids[i + 1]
        dist = abs(uid_to_cum[b] - uid_to_cum[a])
        if dist < 0.01:
            continue
        uid_a, uid_b = min(a, b), max(a, b)
        key = (uid_a, uid_b, line_uid)
        if key in existing_keys:
            continue
        existing_keys.add(key)
        edges.append({
            "edge_uid":       make_edge_uid(a, b, line_uid),
            "line_uid":       line_uid,
            "station_uid_a":  uid_a,
            "station_uid_b":  uid_b,
            "distance_km":    round(dist, 3),
            "fare_zone_segment": fare_zone,
            "ktx_line_type":  "",
            "is_transfer_edge": False,
        })
    return edges


def append_edges(new_edges: list[dict]) -> None:
    if not new_edges:
        return
    fieldnames = [
        "edge_uid", "line_uid", "station_uid_a", "station_uid_b",
        "distance_km", "fare_zone_segment", "ktx_line_type", "is_transfer_edge",
    ]
    with open(EDGE_FILE, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        for e in new_edges:
            w.writerow(e)
    print(f"  → {len(new_edges)}개 엣지 추가")


def main():
    stop_names = load_stops_txt()
    route_line_uid = load_routes_line_uid()
    existing_keys = load_existing_edge_keys()

    total = 0

    # ── 1. 수인분당선 (분당선 구간: 왕십리~죽전/수원) ──────────────────
    print("▶ 수인분당선 (FL_수인분당선)")
    bundang_stops = load_stop_times_for_line("FL_수인분당선", route_line_uid)
    # stop_korail.csv 노선번호 318 = 분당선
    bundang_cum = load_korail_distances(318)
    # 수인선 구간 (30205): 수원~인천
    suin_cum = load_korail_distances(30205)
    # 두 구간 합치기 (분당선 우선, 수인선은 수원 기준 0에서 시작하므로 offset 필요)
    # 분당선 수원역 누계 = 52.9km (stop_korail.csv 기준 왕십리~수원)
    # 하지만 GTFS trip에서는 하나의 trip이 전 구간을 커버하지 않을 수 있으므로
    # 우선 분당선 구간만 처리
    merged_cum = {**suin_cum, **bundang_cum}  # 분당선 우선
    edges = build_edges_from_gtfs_and_korail(
        "FL_수인분당선", bundang_stops, stop_names, merged_cum, existing_keys
    )
    append_edges(edges)
    total += len(edges)

    # 수인선 구간 별도 trip 처리 (수원↔인천 구간)
    # 수인선 trip을 찾아서 추가 처리
    suin_route_ids = {rid for rid, lu in route_line_uid.items() if lu == "FL_수인분당선"}
    processed_trips = set()
    suin_edges = []
    with open(GTFS_DIR / "trips.txt", encoding="utf-8") as f:
        all_suin_trips = [r["trip_id"] for r in csv.DictReader(f)
                          if r["route_id"] in suin_route_ids and r["service_id"] == "DAY"]

    for trip_id in all_suin_trips:
        rows = []
        with open(GTFS_DIR / "stop_times.txt", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["trip_id"] == trip_id:
                    rows.append((int(r["stop_sequence"]), r["stop_id"]))
        rows.sort()
        stop_ids = [sid for _, sid in rows]
        # 이 trip이 기존에 처리한 역 집합과 대부분 겹치면 skip
        new_sids = [s for s in stop_ids if s not in {sid for sid in bundang_stops}]
        if not new_sids:
            continue
        e = build_edges_from_gtfs_and_korail(
            "FL_수인분당선", stop_ids, stop_names, merged_cum, existing_keys
        )
        suin_edges.extend(e)

    if suin_edges:
        append_edges(suin_edges)
        total += len(suin_edges)

    # ── 2. 신분당선 (stop_korail_unique.csv에 있음) ────────────────────
    print("▶ 신분당선 (FL_신분당선)")
    shindang_stops = load_stop_times_for_line("FL_신분당선", route_line_uid)
    # stop_korail_unique.csv에서 신분당선 station_uid → 누계
    uid_to_cum_shin: dict[str, float] = {}
    with open(UNIQUE_DIR / "stop_korail_unique.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r.get("노선명", "").strip() == "신분당선":
                uid = r.get("station_uid", "").strip()
                try:
                    uid_to_cum_shin[uid] = float(r.get("누계", "0") or 0)
                except ValueError:
                    pass
    # stop_id 순서대로 엣지 생성 (uid_to_cum 직접 사용)
    shin_edges = []
    matched = [sid for sid in shindang_stops if sid in uid_to_cum_shin]
    if len(matched) < len(shindang_stops):
        unm = [(s, stop_names.get(s,"")) for s in shindang_stops if s not in uid_to_cum_shin]
        print(f"  [warn] 신분당선 미매핑: {unm}")
    for i in range(len(matched) - 1):
        a, b = matched[i], matched[i+1]
        dist = abs(uid_to_cum_shin[b] - uid_to_cum_shin[a])
        if dist < 0.01:
            continue
        uid_a, uid_b = min(a, b), max(a, b)
        key = (uid_a, uid_b, "FL_신분당선")
        if key in existing_keys:
            continue
        existing_keys.add(key)
        shin_edges.append({
            "edge_uid":       make_edge_uid(a, b, "FL_신분당선"),
            "line_uid":       "FL_신분당선",
            "station_uid_a":  uid_a,
            "station_uid_b":  uid_b,
            "distance_km":    round(dist, 3),
            "fare_zone_segment": "수도권_내",
            "ktx_line_type":  "",
            "is_transfer_edge": False,
        })
    append_edges(shin_edges)
    total += len(shin_edges)

    # ── 3. 경의중앙선 (중앙선 + 경의선 합산) ──────────────────────────
    print("▶ 경의중앙선 (FL_경의중앙선)")
    gyeongui_stops = load_stop_times_for_line("FL_경의중앙선", route_line_uid)
    # 중앙선(203) + 경의선(306 or similar)
    jungang_cum = load_korail_distances(203)
    # 경의선 노선번호 찾기
    gyeongui_cum = load_korail_distances(306)
    gyeongui_merged = {**jungang_cum, **gyeongui_cum}
    e = build_edges_from_gtfs_and_korail(
        "FL_경의중앙선", gyeongui_stops, stop_names, gyeongui_merged, existing_keys
    )
    append_edges(e)
    total += len(e)

    # ── 4. 수도권 전철 1호선 경부선/장항선 구간 (FL_1) ─────────────────
    # 경부선 본선: 구로 이남 → 두정 (수도권_내: 구로~평택지제, 수도권_외: 평택~두정)
    # 천안직결선: 두정 → 천안 (수도권_외)
    # 장항선 본선: 천안 → 신창 (수도권_외, 탕정 포함)
    print("▶ 수도권 전철 1호선 경부선/장항선 구간 (FL_1)")

    # 수도권_외에 해당하는 station_uid (사용자 정의)
    OUTER_1_UIDS = {
        "ST_13efb3bbd1",  # 평택
        "ST_e2123d7255",  # 성환
        "ST_72a9afce99",  # 직산
        "ST_0c8cf0a3ca",  # 두정
        "ST_d223b6d9b3",  # 천안
        "ST_988dfcbefd",  # 봉명
        "ST_6c99346e44",  # 쌍용(나사렛대)
        "ST_70308f54f0",  # 아산
        "ST_971dfb8cf0",  # 탕정
        "ST_74661f891d",  # 배방
        "ST_5fddcf685e",  # 온양온천
        "ST_f598db20d6",  # 신창(순천향대)
    }

    # 이름에 "분기" "연결선" "삼각선" 포함된 가상역 제외
    VIRTUAL_KEYWORDS = ("분기", "연결선", "삼각선", "(기점)")

    def _is_virtual(name: str) -> bool:
        return any(k in name for k in VIRTUAL_KEYWORDS)

    # ── 경부선 본선: 구로(11.7km) ~ 천안(96.6km) ──
    gyeongbu_seq: list[tuple[str, float]] = []   # [(uid, cum), ...]
    with open(UNIQUE_DIR / "stop_korail_unique.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if (r.get("노선명","").strip() == "경부선"
                    and r.get("노선명_sub","").strip() == "본선"):
                uid  = r.get("station_uid","").strip()
                name = r.get("역명","").strip()
                try:
                    cum = float(r.get("누계","0") or 0)
                except ValueError:
                    continue
                if uid and not _is_virtual(name) and 11.7 <= cum <= 96.7:
                    gyeongbu_seq.append((uid, cum))
    gyeongbu_seq.sort(key=lambda x: x[1])

    # ── 천안직결선: 두정(0.0) → 천안(3.1) → offset으로 두정_base 사용 ──
    두정_uid  = "ST_0c8cf0a3ca"
    천안_uid  = "ST_d223b6d9b3"
    두정_base = next((c for u, c in gyeongbu_seq if u == 두정_uid), 93.6)

    jikgyeol_seq: list[tuple[str, float]] = []
    with open(UNIQUE_DIR / "stop_korail_unique.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if (r.get("노선명","").strip() == "경부선"
                    and r.get("노선명_sub","").strip() == "천안직결선"):
                uid  = r.get("station_uid","").strip()
                name = r.get("역명","").strip()
                try:
                    cum = float(r.get("누계","0") or 0)
                except ValueError:
                    continue
                if uid and not _is_virtual(name):
                    jikgyeol_seq.append((uid, 두정_base + cum))
    jikgyeol_seq.sort(key=lambda x: x[1])

    # ── 장항선 본선: 천안(0.0) → 신창(19.4) → offset은 경부선 천안 누계 ──
    천안_base = next((c for u, c in gyeongbu_seq if u == 천안_uid),
                     두정_base + 3.1)

    janghangu_seq: list[tuple[str, float]] = []
    with open(UNIQUE_DIR / "stop_korail_unique.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if (r.get("노선명","").strip() == "장항선"
                    and r.get("노선명_sub","").strip() == "본선"):
                uid  = r.get("station_uid","").strip()
                name = r.get("역명","").strip()
                try:
                    cum = float(r.get("누계","0") or 0)
                except ValueError:
                    continue
                if uid and not _is_virtual(name):
                    janghangu_seq.append((uid, 천안_base + cum))
    janghangu_seq.sort(key=lambda x: x[1])

    # 탕정역(ST_971dfb8cf0)이 장항선 데이터에 없으면 아산~배방 사이에 삽입
    탕정_uid = "ST_971dfb8cf0"
    if not any(u == 탕정_uid for u, _ in janghangu_seq):
        아산_cum  = next((c for u, c in janghangu_seq if u == "ST_70308f54f0"), None)
        배방_cum  = next((c for u, c in janghangu_seq if u == "ST_74661f891d"), None)
        if 아산_cum is not None and 배방_cum is not None:
            # 탕정역은 아산~배방 간 약 4.0/4.9 지점
            탕정_cum = 아산_cum + (배방_cum - 아산_cum) * (4.0 / 4.9)
            janghangu_seq.append((탕정_uid, round(탕정_cum, 3)))
            janghangu_seq.sort(key=lambda x: x[1])
            print(f"  탕정역 누계 추정: {탕정_cum:.3f}km")

    # ── 세 구간 합쳐서 엣지 생성 ──
    # 경부선 본선 → 천안직결선(두정→천안)이 없으면 경부선 본선의 두정→천안 사용
    # 두 경로 중 직결선 우선
    combined: list[tuple[str, float]] = list(gyeongbu_seq)

    # 직결선이 있으면 경부선의 두정~천안 엣지 대신 사용 (중복 방지 목적으로 그냥 추가)
    # 어차피 existing_keys 체크로 중복 방지됨
    combined.extend(jikgyeol_seq)

    # 장항선 (천안 이후)
    combined.extend([(u, c) for u, c in janghangu_seq if c > 천안_base + 0.01])

    # uid 기준 중복 제거 (같은 uid → 낮은 cum 유지)
    uid_cum_map: dict[str, float] = {}
    for uid, cum in combined:
        if uid not in uid_cum_map or cum < uid_cum_map[uid]:
            uid_cum_map[uid] = cum

    final_seq = sorted(uid_cum_map.items(), key=lambda x: x[1])

    line1_edges = []
    for i in range(len(final_seq) - 1):
        a, acum = final_seq[i]
        b, bcum = final_seq[i + 1]
        dist = bcum - acum
        if dist < 0.01 or dist > 20.0:   # 비연속 구간 skip (최대 간격 20km)
            continue
        uid_a, uid_b = min(a, b), max(a, b)
        key = (uid_a, uid_b, "FL_1")
        if key in existing_keys:
            continue
        existing_keys.add(key)
        zone = ("수도권_외" if (a in OUTER_1_UIDS or b in OUTER_1_UIDS)
                else "수도권_내")
        line1_edges.append({
            "edge_uid":          make_edge_uid(a, b, "FL_1"),
            "line_uid":          "FL_1",
            "station_uid_a":     uid_a,
            "station_uid_b":     uid_b,
            "distance_km":       round(dist, 3),
            "fare_zone_segment": zone,
            "ktx_line_type":     "일반선",
            "is_transfer_edge":  False,
        })

    append_edges(line1_edges)
    total += len(line1_edges)

    # ── 5. FL_1 서동탄 지선 (병점 ↔ 서동탄) ─────────────────────────────
    # 서동탄역(ST_62aa93fbd2) ↔ 병점(ST_6c8f8db368): 2.4km, 수도권_내
    print("▶ 서동탄 지선 (FL_1)")
    서동탄_uid = "ST_62aa93fbd2"
    병점_uid   = "ST_6c8f8db368"
    key_sd = (min(서동탄_uid, 병점_uid), max(서동탄_uid, 병점_uid), "FL_1")
    if key_sd not in existing_keys:
        existing_keys.add(key_sd)
        sd_edge = {
            "edge_uid":          make_edge_uid(서동탄_uid, 병점_uid, "FL_1"),
            "line_uid":          "FL_1",
            "station_uid_a":     min(서동탄_uid, 병점_uid),
            "station_uid_b":     max(서동탄_uid, 병점_uid),
            "distance_km":       2.4,
            "fare_zone_segment": "수도권_내",
            "ktx_line_type":     "일반선",
            "is_transfer_edge":  False,
        }
        append_edges([sd_edge])
        total += 1

    print(f"\n완료: 총 {total}개 엣지 추가")


if __name__ == "__main__":
    main()
