"""
경기 버스 데이터 파서
입력:
  input/경기도/GGD_StationInfo_M.xlsx   (정류장: STATION_ID, STATION_NM, X=경도, Y=위도)
  input/경기도/GGD_RouteInfo_M.xlsx     (노선: 노선ID, 노선번호, 관할관청, 기점, 종점, 배차, 첫/막차)
  input/경기도/GGD_RouteStationInfo_M.xlsx  (노선-정류장: ROUTE_ID, STA_ORDER, STATION_ID)
  input/경기도/gyeonggi_bus_info.csv    (일반/직좌: 평일·토요일·일요일·공휴일 배차·시간)
  input/경기도/gyeonggi_townbus_info.csv (마을버스: 평일·주말 배차·시간)
"""

import os
import re

import pandas as pd

from bus_common import (
    estimate_distance_m,
    estimate_travel_time_sec,
    fmt_headway,
    fmt_time,
    make_route_uid,
    make_stop_uid,
)

INPUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "input", "경기도")

REGION = "경기"

# 경기 순환버스 노선번호 (고정 목록)
_CIRCULAR = {"8106", "8109", "8401", "8407", "8409", "8906"}

# 좌석버스 (현재 운행 중) — city → route_no set
_SEAT_ROUTES: dict[str, set[str]] = {
    "고양":  {"85", "830"},
    "안산":  {"301", "320"},
    "파주":  {"101", "202"},
    "포천":  {"138", "138-5"},
    "광명":  {"200"},
    "김포":  {"21"},
    "부천":  {"700"},
    "평택":  {"8000"},
}

# 4자리 미만이지만 직행좌석인 예외 목록 — city → route_no set
_JIKHAENG_EXCEPTIONS: dict[str, set[str]] = {
    "광주":   {"500-1", "500-1A", "500-2"},
    "남양주": {"11", "100", "105", "105-1"},
    "성남":   {"333"},
}


def _city_from_jurisdiction(jurisdiction: str) -> str:
    """' 고양시' → '고양',  ' 가평군' → '가평'"""
    s = str(jurisdiction).strip()
    for suffix in ("특례시", "광역시", "시", "군"):
        if s.endswith(suffix):
            return s[: -len(suffix)]
    return s


def _parse_time_range(s: str) -> tuple[str, str]:
    """
    "06:00 ~ 22:30" → ("06:00", "22:30")
    "~" 또는 빈값 → ("", "")
    """
    if not s or str(s).strip() in ("~", "-", "nan", "None", ""):
        return "", ""
    parts = str(s).split("~")
    if len(parts) == 2:
        return fmt_time(parts[0].strip()), fmt_time(parts[1].strip())
    return "", ""


def _parse_headway(s: str) -> str:
    """
    "13  ~ 45 분" → "13-45"
    "40  ~ 60 분" → "40-60"
    그 외 → fmt_headway 위임
    """
    if not s or str(s).strip() in ("-", "nan", "None", ""):
        return ""
    return fmt_headway(str(s).replace("분", "").strip())


# ── 경기 상세 스케줄 참조 데이터 로드 ────────────────────────────────────────
# key: (지역, 운수사명, 노선번호)  →  schedule dict
def _load_gyeonggi_schedule_map() -> dict[tuple[str, str, str], dict]:
    result: dict[tuple[str, str, str], dict] = {}

    # 1. 일반/직좌: 평일·토요일·일요일·공휴일 각각
    bus_path = os.path.join(INPUT, "gyeonggi_bus_info.csv")
    if os.path.exists(bus_path):
        df = pd.read_csv(bus_path, encoding="utf-8-sig", dtype=str)
        for _, r in df.iterrows():
            key = (str(r["지역"]).strip(), str(r["운수사명"]).strip(), str(r["노선번호"]).strip())
            wf, wl   = _parse_time_range(r.get("상행_평일", ""))
            wfd, wld = _parse_time_range(r.get("하행_평일", ""))
            sf, sl   = _parse_time_range(r.get("상행_토요일", ""))
            sfd, sld = _parse_time_range(r.get("하행_토요일", ""))
            hf, hl   = _parse_time_range(r.get("상행_일요일", ""))
            hfd, hld = _parse_time_range(r.get("하행_일요일", ""))
            result[key] = {
                "route_type_ref": str(r.get("노선종류", "")).strip(),
                "weekday_first": wf, "weekday_last": wl,
                "weekday_first_down": wfd, "weekday_last_down": wld,
                "weekday_headway": _parse_headway(r.get("배차_평일", "")),
                "sat_first": sf, "sat_last": sl,
                "sat_first_down": sfd, "sat_last_down": sld,
                "sat_headway": _parse_headway(r.get("배차_토요일", "")),
                "hol_first": hf, "hol_last": hl,
                "hol_first_down": hfd, "hol_last_down": hld,
                "hol_headway": _parse_headway(r.get("배차_일요일", "")),
            }

    # 2. 마을버스: 평일·주말 (주말 → sat + hol 동일)
    town_path = os.path.join(INPUT, "gyeonggi_townbus_info.csv")
    if os.path.exists(town_path):
        df = pd.read_csv(town_path, encoding="utf-8-sig", dtype=str)
        for _, r in df.iterrows():
            key = (str(r["지역"]).strip(), str(r["운수사명"]).strip(), str(r["노선번호"]).strip())
            wf, wl   = _parse_time_range(r.get("상행_평일", ""))
            wfd, wld = _parse_time_range(r.get("하행_평일", ""))
            xf, xl   = _parse_time_range(r.get("상행_주말", ""))
            xfd, xld = _parse_time_range(r.get("하행_주말", ""))
            wh = _parse_headway(r.get("배차_평일", ""))
            xh = _parse_headway(r.get("배차_주말", ""))
            result[key] = {
                "route_type_ref": "마을",
                "weekday_first": wf, "weekday_last": wl,
                "weekday_first_down": wfd, "weekday_last_down": wld,
                "weekday_headway": wh,
                "sat_first": xf, "sat_last": xl,
                "sat_first_down": xfd, "sat_last_down": xld,
                "sat_headway": xh,
                "hol_first": xf, "hol_last": xl,
                "hol_first_down": xfd, "hol_last_down": xld,
                "hol_headway": xh,
            }

    return result


def _infer_type_gyeonggi(route_no: str, operator: str,
                          jurisdiction: str) -> tuple[str, bool]:
    """
    (route_no, operator, jurisdiction) → (route_type, is_inferred)

    우선순위:
      1. 광역급행 M버스   M[4자리]
      1b. 프리미엄버스    P[4자리]
      2. 마을버스         운영사에 '-' 포함  →  마을_{도시}
      3. 경기순환버스     고정 노선번호 목록
      4. 좌석버스         도시별 명시 목록
      5. 직행좌석 예외    광주/남양주/성남 특정 노선
      6. 직행좌석 패턴    G[4자리]  또는  [4자리](-숫자+문자)?
      7. 일반             그 외 (단일 시군 운행)

    BIS상 (출근)/(퇴근) suffix는 먼저 제거 후 판별.
    """
    # BIS 괄호 suffix 제거: (출근), (퇴근), (예약) 등
    s = re.sub(r"\s*\([^)]+\)\s*$", "", str(route_no).strip()).strip()
    op = str(operator).strip()
    city = _city_from_jurisdiction(jurisdiction)

    # 1. 광역급행 M버스
    if re.match(r"^M\d{4}$", s, re.IGNORECASE):
        return "광역급행", False

    # 1b. 프리미엄버스 (편하G버스) P\d{4}
    if re.match(r"^P\d{4}$", s, re.IGNORECASE):
        return "프리미엄", False

    # 2. 마을버스 — 운영사명에 '-' 포함
    if "-" in op:
        op_city = op.split("-")[0].strip()
        return f"마을_{op_city}", False

    # 3. 경기순환버스
    if s in _CIRCULAR:
        return "경기순환", False

    # 4. 좌석버스 (도시+노선번호 명시 목록)
    if city in _SEAT_ROUTES and s in _SEAT_ROUTES[city]:
        return "좌석", False

    # 5. 직행좌석 예외 (4자리 미만이지만 직행좌석)
    if city in _JIKHAENG_EXCEPTIONS and s in _JIKHAENG_EXCEPTIONS[city]:
        return "직행좌석", False

    # 6. 직행좌석 패턴: G\d{4}  또는  \d{4}(-\d+[A-Za-z]*)?
    if re.match(r"^G\d{4}$", s, re.IGNORECASE):
        return "직행좌석", False
    if re.match(r"^\d{4}(-\d+[A-Za-z]*)?$", s):
        return "직행좌석", False

    # 7. 일반
    return "일반", True


def parse_gyeonggi() -> tuple[list[dict], list[dict], list[dict]]:
    # ── 정류장 ──────────────────────────────────────────────────────────
    df_stop = pd.read_excel(
        os.path.join(INPUT, "GGD_StationInfo_M.xlsx"),
        dtype={"STATION_ID": str, "MOBILE_NO": str},
    )
    stops: list[dict] = []
    stop_coord: dict[str, tuple[float, float]] = {}
    for _, r in df_stop.iterrows():
        sid = str(r["STATION_ID"]).strip()
        lat = float(r["Y"]) if pd.notna(r.get("Y")) else None
        lon = float(r["X"]) if pd.notna(r.get("X")) else None
        mobile = str(r["MOBILE_NO"]).strip() if pd.notna(r.get("MOBILE_NO")) else ""
        stops.append({
            "stop_uid": make_stop_uid(sid),
            "stop_id_local": sid,
            "mobile_no": mobile,
            "stop_name": str(r["STATION_NM"]).strip(),
            "lat": lat,
            "lon": lon,
            "region": REGION,
            "source": "GGD_StationInfo_M.xlsx",
        })
        if lat is not None and lon is not None:
            stop_coord[sid] = (lat, lon)

    # ── 상세 스케줄 참조 맵 로드 ─────────────────────────────────────────
    sched_map = _load_gyeonggi_schedule_map()

    # ── 노선 ─────────────────────────────────────────────────────────────
    df_route = pd.read_excel(
        os.path.join(INPUT, "GGD_RouteInfo_M.xlsx"),
        dtype={"노선ID": str, "노선번호": str},
    )
    # ── 제외 노선 패턴 ────────────────────────────────────────────────────
    _RE_EXCLUDE = [
        re.compile(r"통학[가-힣\w\d]+"),          # 통학 전용 (통학버스, 통학1 등)
        re.compile(r"[가-힣\w]+똑버스\d+"),        # DRT 수요응답형 (고양똑버스1 등)
        re.compile(r".+\(예약\)\s*$"),             # (예약) suffix — 일반 버전이 별도 존재
        re.compile(r".+\(등교\)\s*$"),             # 등교 전용 통학버스
        re.compile(r".+\(하교\)\s*$"),             # 하교 전용 통학버스
        re.compile(r".+\(광역콜버스\)\s*$"),             # 광역콜버스
    ]

    # ── reference CSV 노선종류 → route_type 매핑 ──────────────────────────
    _REF_TYPE_MAP = {
        "직좌": "직행좌석",
        "일반": "일반",
        "좌석": "좌석",
        "광역": "광역",
        "마을": None,   # 마을은 운영사명 기반 '마을_도시' 유지
    }

    def _is_excluded(rno: str) -> bool:
        for pat in _RE_EXCLUDE:
            if pat.search(rno):
                return True
        return False

    routes: list[dict] = []
    route_uid_map: dict[str, str] = {}
    type_stats: dict[str, int] = {}
    sched_matched = 0
    excluded_count = 0

    _SCHED_FIELDS = [
        "weekday_headway", "sat_headway", "hol_headway",
        "weekday_first", "weekday_last", "weekday_first_down", "weekday_last_down",
        "sat_first", "sat_last", "sat_first_down", "sat_last_down",
        "hol_first", "hol_last", "hol_first_down", "hol_last_down",
    ]

    for _, r in df_route.iterrows():
        rid = str(r["노선ID"]).strip()
        rno = str(r["노선번호"]).strip()

        if _is_excluded(rno):
            excluded_count += 1
            continue

        op = str(r["운행업체"]).strip() if pd.notna(r.get("운행업체")) else ""
        jur = str(r["관할관청"]) if pd.notna(r.get("관할관청")) else ""
        rt, inferred = _infer_type_gyeonggi(rno, op, jur)
        type_stats[rt] = type_stats.get(rt, 0) + 1

        uid = make_route_uid(REGION, rid)
        route_uid_map[rid] = uid

        # GGD 기본 스케줄
        base_sched = {
            "weekday_headway": fmt_headway(r.get("주중배차간격")),
            "sat_headway":     fmt_headway(r.get("주말배차간격")) or fmt_headway(r.get("주중배차간격")),
            "hol_headway":     fmt_headway(r.get("주말배차간격")) or fmt_headway(r.get("주중배차간격")),
            "weekday_first":      fmt_time(r.get("상행첫차")),
            "weekday_last":       fmt_time(r.get("상행막차")),
            "weekday_first_down": fmt_time(r.get("하행첫차")),
            "weekday_last_down":  fmt_time(r.get("하행막차")),
            "sat_first": "", "sat_last": "", "sat_first_down": "", "sat_last_down": "",
            "hol_first": "", "hol_last": "", "hol_first_down": "", "hol_last_down": "",
        }

        # 지역+운수사명+노선번호 3-way 매칭 → 상세 스케줄 + 노선종류 override
        region_key = jur.strip()  # "수원시" 형태
        sched_key = (region_key, op, rno)
        type_overridden = False
        if sched_key in sched_map:
            ref = sched_map[sched_key]
            base_sched.update(ref)
            sched_matched += 1
            # 노선종류 override: 마을 계열은 운영사 기반 '마을_도시' 유지
            ref_type_raw = ref.get("route_type_ref", "")
            mapped = _REF_TYPE_MAP.get(ref_type_raw)
            # Don't downgrade more-specific inferred types (광역급행, 경기순환) to 광역
            _NO_DOWNGRADE = {"광역급행", "경기순환"}
            if mapped is not None and mapped != rt and not (rt in _NO_DOWNGRADE and mapped == "광역"):
                rt = mapped
                inferred = False
                type_overridden = True

        routes.append({
            "route_uid": uid,
            "route_id_local": rid,
            "route_no": rno,
            "route_type": rt,
            "route_type_inferred": inferred,
            "region": REGION,
            "origin": str(r["기점"]).strip() if pd.notna(r.get("기점")) else "",
            "destination": str(r["종점"]).strip() if pd.notna(r.get("종점")) else "",
            **{f: base_sched[f] for f in _SCHED_FIELDS},
            "operator": op,
            "source": "GGD_RouteInfo_M.xlsx",
        })

    # 유형 분포 출력
    for t, cnt in sorted(type_stats.items(), key=lambda x: -x[1]):
        print(f"    {t}: {cnt}개")
    print(f"    [제외] 통학/똑버스/(예약)/(등교)/(하교): {excluded_count}개")
    print(f"    [스케줄 참조 매칭] {sched_matched}/{len(routes)}개 노선 업데이트")

    # ── 노선-정류장 ──────────────────────────────────────────────────────
    # df_rs = pd.read_excel(
    #     os.path.join(INPUT, "GGD_RouteStationInfo_M.xlsx"),
    #     dtype={"ROUTE_ID": str, "STATION_ID": str},
    # )
    # df_rs = df_rs.sort_values(["ROUTE_ID", "STA_ORDER"])
    # 1. sheet_name=None을 사용하여 모든 시트를 딕셔너리 형태로 불러오기
    all_sheets = pd.read_excel(
        os.path.join(INPUT, "GGD_RouteStationInfo_M.xlsx"),
        sheet_name=None,
        dtype={"ROUTE_ID": str, "STATION_ID": str},
    )

    # 2. 딕셔너리의 값(데이터프레임들)을 하나로 통합하기
    # ignore_index=True를 설정하면 기존 시트들의 인덱스를 무시하고 0부터 새롭게 인덱스를 부여합니다.
    df_rs = pd.concat(all_sheets.values(), ignore_index=True)


    route_stops: list[dict] = []
    cumul: dict[str, float] = {}
    prev_coord: dict[str, tuple[float, float]] = {}

    for _, r in df_rs.iterrows():
        rid = str(r["ROUTE_ID"]).strip()
        sid = str(r["STATION_ID"]).strip()
        order = int(r["STA_ORDER"])

        uid = route_uid_map.get(rid, make_route_uid(REGION, rid))
        coord = stop_coord.get(sid)

        # 가상 정류장(GPS 없음)은 route_stop에서 제외.
        # prev_coord도 갱신하지 않아야 다음 실제 정류장이
        # 마지막 실제 정류장으로부터 거리를 올바르게 이어받는다.
        if coord is None:
            continue

        s_uid = make_stop_uid(sid)
        prev = prev_coord.get(rid)
        if prev:
            dist_m = estimate_distance_m(prev[0], prev[1], coord[0], coord[1])
            travel_sec = estimate_travel_time_sec(dist_m)
        else:
            dist_m = 0.0
            travel_sec = 0

        cumul[rid] = cumul.get(rid, 0.0) + dist_m
        prev_coord[rid] = coord

        route_stops.append({
            "route_uid": uid,
            "stop_order": order,
            "stop_uid": s_uid,
            "distance_m": round(dist_m, 1),
            "cumulative_m": round(cumul[rid], 1),
            "travel_time_sec": travel_sec,
            "direction": "",
            "is_distance_est": True,
            "source": "GGD_RouteStationInfo_M.xlsx",
        })

    print(f"  [경기] stops={len(stops):,}  routes={len(routes):,}  route_stops={len(route_stops):,}")
    return stops, routes, route_stops
