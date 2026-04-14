"""
인천 버스 데이터 파서
입력:
  input/인천광역시/인천광역시_버스 노선명 및 노선ID_*.csv
  input/인천광역시/인천광역시_버스노선별 정류장 현황_*.csv
  input/인천광역시/인천버스조회.json  (routeid → routetpcd 유형 코드)
  input/국토교통부_전국 버스정류장 위치정보_*.csv  (정류장 좌표 — 모바일단축번호+이름 매칭)

좌표 매칭 전략 (우선순위):
  1차: 모바일단축번호 == 정류소번호  AND  정류장명 == 정류소명  (번호+이름 동시)
  2차: 모바일단축번호 == 정류소번호  (번호만, 이름 불일치 허용)
  3차: 정류장명 == 정류소명          (이름만, 번호 없는 경우)
  중복 좌표는 평균값 사용

routetpcd 매핑:
  1 → 마을 (군내버스강화 포함)
  2 → 간선
  3 → 좌석
  4 → 광역 (M버스 포함)
  5 → 심야
  6 → 마을 (도서마을)
  8 → 급행
  9 → 마을 (강화마을)
  10 → 좌석
"""

import json
import os
import re

import pandas as pd

from bus_common import (
    estimate_travel_time_sec,
    fmt_headway,
    fmt_time,
    make_route_uid,
    make_stop_uid,
)


# routetpcd → route_type
INPUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "input")
INPUT_IC = os.path.join(INPUT, "인천광역시")

REGION = "인천"

# routetpcd → route_type
_TPCD_MAP: dict[str, str] = {
    "1": "마을",
    "2": "간선",
    "3": "좌석",
    "4": "광역",
    "5": "심야",
    "6": "마을",
    "8": "급행",
    "9": "마을",
    "10": "좌석",
}


def _load_route_meta_from_json() -> dict[str, dict]:
    """인천버스조회.json → {routeid: {route_type, origin, destination, operator,
                                      weekday_headway_min, sat_headway_min, sun_headway_min,
                                      first_dep_up, last_dep_up, first_dep_down, last_dep_down}}"""
    json_path = os.path.join(INPUT_IC, "인천버스조회.json")
    if not os.path.exists(json_path):
        return {}
    with open(json_path, encoding="utf-8") as f:
        data = json.load(f)

    def _s(v: str) -> str:
        return str(v).strip() if v else ""

    result: dict[str, dict] = {}
    for r in data.get("routeList", []):
        rid = _s(r.get("routeid", ""))
        if not rid:
            continue
        rno = _s(r.get("routeno", ""))
        tpcd = _s(r.get("routetpcd", ""))
        # M버스는 routetpcd=4(광역)로 이미 분류되지만 명시적으로 확인
        if re.match(r"^M\d{4}$", rno, re.IGNORECASE):
            rt = "광역"
        else:
            rt = _TPCD_MAP.get(tpcd, "일반")
        wh = fmt_headway(r.get("day_busdispt"))
        sh = fmt_headway(r.get("satday_busdispt"))   # 데이터 없으면 빈값
        hh = fmt_headway(r.get("holiyday_busdispt"))  # 데이터 없으면 빈값
        result[rid] = {
            "route_type":  rt,
            "origin":      _s(r.get("originbstopkr", "")),
            "destination": _s(r.get("destbstopkr", "")),
            "operator":    _s(r.get("compnm", "")),
            "weekday_headway": wh,
            "sat_headway":     sh,
            "hol_headway":     hh,
            "weekday_first":      fmt_time(r.get("first_tm")),
            "weekday_last":       fmt_time(r.get("last_tm")),
            "weekday_first_down": fmt_time(r.get("turn_first_tm")),
            "weekday_last_down":  fmt_time(r.get("turn_last_tm")),
            "sat_first":      fmt_time(r.get("first_tm_sat")),
            "sat_last":       fmt_time(r.get("last_tm_sat")),
            "sat_first_down": fmt_time(r.get("turn_first_tm_sat")),
            "sat_last_down":  fmt_time(r.get("turn_last_tm_sat")),
            "hol_first":      fmt_time(r.get("first_tm_holi")),
            "hol_last":       fmt_time(r.get("last_tm_holi")),
            "hol_first_down": fmt_time(r.get("turn_first_tm_holi")),
            "hol_last_down":  fmt_time(r.get("turn_last_tm_holi")),
        }
    return result


def _find(folder: str, prefix: str) -> str:
    for f in os.listdir(folder):
        if f.startswith(prefix):
            return os.path.join(folder, f)
    raise FileNotFoundError(f"{prefix}* not found in {folder}")


def _build_coord_lookup(ic_stops: pd.DataFrame) -> dict[str, dict]:
    """
    국토부 전국 버스정류장 파일 기반 인천 정류소 좌표 조회 딕셔너리 생성.
    key = 아이에스씨 번호, value = {stop_name, lat, lon, mobile_no, match_type}

    매칭 조건: 인천 국토부 데이터에서 모바일단축번호 == 정류소번호 AND 정류장명 == 정류소명 모두 일치하는 경우만.
    """
    path = _find(INPUT, "국토교통부_전국 버스정류장 위치정보")
    nat = pd.read_csv(
        path,
        dtype={"정류장번호": str, "모바일단축번호": str},
        encoding="cp949",
    )
    nat["모바일단축번호"] = nat["모바일단축번호"].fillna("").str.strip()
    nat["정류장명"] = nat["정류장명"].str.strip()
    nat_ic = nat[nat["도시명"].str.contains("인천", na=False)].copy()

    def _avg_coord(rows: pd.DataFrame) -> tuple[float | None, float | None]:
        lats = pd.to_numeric(rows["위도"], errors="coerce").dropna()
        lons = pd.to_numeric(rows["경도"], errors="coerce").dropna()
        if len(lats) == 0:
            return None, None
        return float(lats.mean()), float(lons.mean())

    result: dict[str, dict] = {}

    # 아이에스씨 번호를 키로 사용하며 국토부 매칭은 정류소번호+이름으로 진행
    for _, row in ic_stops.iterrows():
        isc = str(row["아이에스씨 번호"]).strip()
        sno = str(row["정류소번호"]).strip() if pd.notna(row["정류소번호"]) else ""
        sname = str(row["정류소명"]).strip() if pd.notna(row["정류소명"]) else ""
        
        if not isc:
            continue

        matched = nat_ic[
            (nat_ic["모바일단축번호"] == sno) & (nat_ic["정류장명"] == sname)
        ]
        
        if not matched.empty:
            lat, lon = _avg_coord(matched)
            result[isc] = {
                "stop_name": sname,
                "lat": lat, "lon": lon,
                "mobile_no": sno,
                "match_type": "번호+이름",
            }
        else:
            result[isc] = {
                "stop_name": sname,
                "lat": None, "lon": None,
                "mobile_no": sno,
                "match_type": "미매칭",
            }

    # 통계 출력
    by_type: dict[str, int] = {}
    for v in result.values():
        t = v.get("match_type", "?")
        by_type[t] = by_type.get(t, 0) + 1
        
    total = len(result)
    matched_cnt = by_type.get("번호+이름", 0)
    
    print(f"  [인천 좌표 매칭] 총 {total}개(ISC 기준) → 매칭 {matched_cnt}개 "
          f"({(matched_cnt/total*100) if total else 0:.1f}%)")
    for t, cnt in sorted(by_type.items()):
        if t != "미매칭":
            print(f"    {t}: {cnt}개")
    print(f"    미매칭: {by_type.get('미매칭', 0)}개")

    return result


def parse_incheon() -> tuple[list[dict], list[dict], list[dict]]:
    # ── JSON 메타 로드 (유형 + 배차 + 첫/막차 + 기종점 + 운영사) ─────────
    json_meta = _load_route_meta_from_json()
    print(f"  [인천 JSON] routeid 매핑 {len(json_meta):,}개 로드")

    # ── 노선-정류장 파일 먼저 로드 (정류소번호·이름 세트 필요) ──────────────
    route_name_file = _find(INPUT_IC, "인천광역시_버스 노선명 및 노선ID")
    df_route_name = pd.read_csv(
        route_name_file,
        dtype={"노선아이디": str, "노선명": str},
        encoding="cp949",
    )
    route_name_map: dict[str, str] = dict(
        zip(df_route_name["노선아이디"].str.strip(), df_route_name["노선명"].str.strip())
    )

    # ── 노선-정류장 (아이에스씨 번호 포함) ───────────────────────────────
    rs_file = _find(INPUT_IC, "인천광역시_버스노선별 정류장 현황")
    df_rs = pd.read_csv(
        rs_file,
        dtype={"노선아이디": str, "정류소번호": str, "아이에스씨 번호": str},
        encoding="cp949",
    )
    df_rs = df_rs.sort_values(["노선아이디", "순번"])

    # ── 좌표 조회 딕셔너리 구성 (아이에스씨 번호 기준, 매칭은 번호+이름) ─────
    ic_stop_ref = (
        df_rs[["아이에스씨 번호", "정류소번호", "정류소명"]]
        .dropna(subset=["아이에스씨 번호"])
        .drop_duplicates("아이에스씨 번호")
        .copy()
    )
    coord_lookup = _build_coord_lookup(ic_stop_ref)

    # ── 노선 목록 구성 ────────────────────────────────────────────────────
    # CSV에서 노선번호 추출 (첫 행 기준). 기타 메타는 JSON 우선.
    csv_route_no: dict[str, str] = {}
    for _, r in df_rs.drop_duplicates("노선아이디").iterrows():
        rid = str(r["노선아이디"]).strip()
        rno = str(r["노선번호"]).strip() if pd.notna(r.get("노선번호")) else route_name_map.get(rid, rid)
        csv_route_no[rid] = rno

    routes: list[dict] = []
    route_uid_map: dict[str, str] = {}
    seen_routes: set[str] = set()
    type_stats: dict[str, int] = {}
    for _, r in df_rs.iterrows():
        rid = str(r["노선아이디"]).strip()
        if rid in seen_routes:
            continue
        seen_routes.add(rid)
        rno = csv_route_no.get(rid, rid)
        # 괄호 suffix 제거: (출근), (퇴근), (예약) 등
        rno_clean = re.sub(r"\s*\([^)]+\)\s*$", "", rno).strip()

        jm = json_meta.get(rid)
        if jm:
            rt       = jm["route_type"]
            inferred = False
            origin      = jm["origin"]
            destination = jm["destination"]
            operator    = jm["operator"]
            sched = {k: jm[k] for k in (
                "weekday_headway", "sat_headway", "hol_headway",
                "weekday_first", "weekday_last", "weekday_first_down", "weekday_last_down",
                "sat_first", "sat_last", "sat_first_down", "sat_last_down",
                "hol_first", "hol_last", "hol_first_down", "hol_last_down",
            )}
        else:
            if re.match(r"^M\d{4}$", rno_clean, re.IGNORECASE):
                rt, inferred = "광역", False
            else:
                rt, inferred = "일반", True
            origin = destination = operator = ""
            sched = {k: "" for k in (
                "weekday_headway", "sat_headway", "hol_headway",
                "weekday_first", "weekday_last", "weekday_first_down", "weekday_last_down",
                "sat_first", "sat_last", "sat_first_down", "sat_last_down",
                "hol_first", "hol_last", "hol_first_down", "hol_last_down",
            )}

        type_stats[rt] = type_stats.get(rt, 0) + 1
        uid = make_route_uid(REGION, rid)
        route_uid_map[rid] = uid
        routes.append({
            "route_uid": uid,
            "route_id_local": rid,
            "route_no": rno,
            "route_type": rt,
            "route_type_inferred": inferred,
            "region": REGION,
            "origin": origin,
            "destination": destination,
            **sched,
            "operator": operator,
            "source": os.path.basename(rs_file),
        })

    for t, cnt in sorted(type_stats.items(), key=lambda x: -x[1]):
        print(f"    {t}: {cnt}개")

    # ── 정류장 목록 구성 (아이에스씨 번호 기준) ─────────────────────────
    all_isc_nos = df_rs["아이에스씨 번호"].dropna().astype(str).str.strip().unique()
    stops: list[dict] = []
    seen_stops: set[str] = set()
    for isc in all_isc_nos:
        if isc in seen_stops:
            continue
        seen_stops.add(isc)
        info = coord_lookup.get(isc, {})
        
        stops.append({
            "stop_uid": make_stop_uid(isc),
            "stop_id_local": isc,
            "mobile_no": info.get("mobile_no", ""),
            "stop_name": info.get("stop_name", ""),
            "lat": info.get("lat"),
            "lon": info.get("lon"),
            "region": REGION,
            "source": os.path.basename(rs_file),
        })

    # ── 노선-정류장 행 구성 ───────────────────────────────────────────────
    route_stops: list[dict] = []
    for _, r in df_rs.iterrows():
        rid = str(r["노선아이디"]).strip()
        isc = str(r["아이에스씨 번호"]).strip() if pd.notna(r.get("아이에스씨 번호")) else ""
        order = int(r["순번"]) if pd.notna(r.get("순번")) else 0
        
        uid = route_uid_map.get(rid, make_route_uid(REGION, rid))
        s_uid = make_stop_uid(isc) if isc else ""

        raw_dist = r.get("정류소구간거리")
        raw_cumul = r.get("정류소간누적거리")
        dist_m = float(raw_dist) if pd.notna(raw_dist) else 0.0
        cumul_m = float(raw_cumul) if pd.notna(raw_cumul) else 0.0
        travel_sec = estimate_travel_time_sec(dist_m) if dist_m > 0 else 0

        direction = str(r["상_하행"]).strip() if pd.notna(r.get("상_하행")) else ""

        rs_name = str(r["정류소명"]).strip() if pd.notna(r.get("정류소명")) else ""
        route_stops.append({
            "route_uid": uid,
            "stop_order": order,
            "stop_uid": s_uid,
            "_stop_name": rs_name,   # 경유표 정류소명 (cross-region 리다이렉트용, 저장 제외)
            "distance_m": round(dist_m, 1),
            "cumulative_m": round(cumul_m, 1),
            "travel_time_sec": travel_sec,
            "direction": direction,
            "is_distance_est": False,
            "source": os.path.basename(rs_file),
        })

    print(f"  [인천] stops={len(stops):,}  routes={len(routes):,}  route_stops={len(route_stops):,}")
    return stops, routes, route_stops
