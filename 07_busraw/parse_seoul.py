"""
서울 버스 데이터 파서
입력:
  input/서울특별시/서울시버스정류소위치정보(*.xlsx)
  input/서울특별시/서울시버스노선기본정보(*.xlsx)
  input/서울특별시/서울시버스노선ID정보(*.xlsx)
  input/서울특별시/정류장 운행 통계.csv
"""

import os
import re

import pandas as pd

from bus_common import fmt_headway, fmt_time, make_route_uid, make_stop_uid

INPUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "input", "서울특별시")

REGION = "서울"


def _seoul_headway(r) -> str:
    """서울 배차간격: 최소배차-최대배차 형식. 동일하거나 하나만 있으면 단일값."""
    mn = fmt_headway(r.get("최소배차"))
    mx = fmt_headway(r.get("최대배차"))
    if mn and mx and mn != mx:
        return f"{mn}-{mx}"
    if mn or mx:
        return mn or mx
    return fmt_headway(r.get("배차간격"))


def _find(prefix: str) -> str:
    """INPUT 폴더에서 prefix로 시작하는 파일 이름 반환"""
    for f in os.listdir(INPUT):
        if f.startswith(prefix):
            return f
    raise FileNotFoundError(f"{prefix}* not found in {INPUT}")


def parse_seoul() -> tuple[list[dict], list[dict], list[dict]]:
    # ── 정류장 ──────────────────────────────────────────────────────────
    stop_file = _find("서울시버스정류소위치정보")
    df_stop = pd.read_excel(os.path.join(INPUT, stop_file))
    stops: list[dict] = []
    for _, r in df_stop.iterrows():
        nid = str(int(r["NODE_ID"])) if pd.notna(r["NODE_ID"]) else str(r["NODE_ID"])
        ars = str(int(r["ARS_ID"])) if pd.notna(r["ARS_ID"]) else ""
        stops.append({
            "stop_uid": make_stop_uid(nid),
            "stop_id_local": nid,
            "mobile_no": ars,
            "stop_name": str(r["정류소명"]).strip(),
            "lat": r["Y좌표"],
            "lon": r["X좌표"],
            "region": REGION,
            "source": stop_file,
        })

    # ── 노선 ────────────────────────────────────────────────────────────���
    basic_file = _find("서울시버스노선기본정보")
    id_file = _find("서울시버스노선ID정보")
    xl = pd.ExcelFile(os.path.join(INPUT, basic_file))

    # 3개 시트 로드 (없는 시트는 무시)
    def _read_sheet(name: str) -> pd.DataFrame:
        if name in xl.sheet_names:
            df = xl.parse(name, dtype=str)
            df["노선번호"] = df["노선번호"].astype(str).str.strip()
            return df.set_index("노선번호")
        return pd.DataFrame()

    df_wd  = _read_sheet("평일공동배차")
    df_sat = _read_sheet("토요일공동배차")
    df_hol = _read_sheet("공휴일공동배차")

    # 노선 목록은 평일 시트 기준 (가장 완전)
    df_id = pd.read_excel(os.path.join(INPUT, id_file))
    df_id = df_id.rename(columns={"노선명": "노선번호"})
    df_id["노선번호"] = df_id["노선번호"].astype(str).str.strip()
    id_map: dict[str, str] = dict(zip(df_id["노선번호"], df_id["ROUTEID"].astype(str)))

    routes: list[dict] = []
    route_uid_map: dict[str, str] = {}
    seen_route_ids: set[str] = set()

    def _first_row(val):
        """동일 index 복수 행(DataFrame) → 첫 번째 행(Series). 이미 Series면 그대로."""
        if isinstance(val, pd.DataFrame):
            return val.iloc[0] if len(val) > 0 else None
        return val

    def _scalar_col(val):
        """컬럼 접근 결과가 복수 행 Series 일 때 첫 번째 스칼라 추출."""
        if isinstance(val, pd.Series):
            return val.iloc[0] if len(val) > 0 else None
        return val

    def _sh(df: pd.DataFrame, rno: str, col: str) -> str:
        if rno in df.index:
            return fmt_time(_scalar_col(df.loc[rno, col])) if col in df.columns else ""
        return ""

    def _hw(df: pd.DataFrame, fallback_df: pd.DataFrame, rno: str) -> str:
        if rno in df.index:
            row = _first_row(df.loc[rno])
        elif rno in fallback_df.index:
            row = _first_row(fallback_df.loc[rno])
        else:
            return ""
        if row is None:
            return ""
        return _seoul_headway(row)

    for rno, rwd in df_wd.iterrows():
        rno = str(rno).strip()

        rid_raw = id_map.get(rno, "")
        route_id = str(int(float(rid_raw))) if rid_raw and rid_raw != "nan" else rno
        # 동일 route_id 중복 행(공동배차) → 첫 번째만 사용
        if route_id in seen_route_ids:
            continue
        seen_route_ids.add(route_id)

        uid = make_route_uid(REGION, route_id)
        route_uid_map[route_id] = uid

        raw_rt = str(rwd.get("유형", "")).strip()
        if raw_rt and raw_rt not in ("nan", "None"):
            rt = "간선" if raw_rt == "동행" else raw_rt
        elif re.match(r"^N\d+$", rno):
            rt = "심야"
        else:
            rt = "일반"

        # 관광버스(서울시티투어버스 등)는 대중교통 경로 검색 대상 제외
        if rt == "관광":
            continue

        routes.append({
            "route_uid": uid,
            "route_id_local": route_id,
            "route_no": rno,
            "route_type": rt,
            "route_type_inferred": False,
            "region": REGION,
            "origin":      str(rwd.get("기점명", "")).strip() if pd.notna(rwd.get("기점명")) else "",
            "destination": str(rwd.get("종점명", "")).strip() if pd.notna(rwd.get("종점명")) else "",
            "weekday_headway": _seoul_headway(rwd),
            "sat_headway":     _hw(df_sat, df_wd, rno),
            "hol_headway":     _hw(df_hol, df_sat, rno),
            "weekday_first":      fmt_time(rwd.get("첫차시간")),
            "weekday_last":       fmt_time(rwd.get("막차시간")),
            "weekday_first_down": "", "weekday_last_down": "",
            "sat_first":      _sh(df_sat, rno, "첫차시간"),
            "sat_last":       _sh(df_sat, rno, "막차시간"),
            "sat_first_down": "", "sat_last_down": "",
            "hol_first":      _sh(df_hol, rno, "첫차시간"),
            "hol_last":       _sh(df_hol, rno, "막차시간"),
            "hol_first_down": "", "hol_last_down": "",
            "operator": str(rwd.get("업체명", "")).strip() if pd.notna(rwd.get("업체명")) else "",
            "source": basic_file,
        })

    # ── 노선-정류장 (통계 파일) ──────────────────────────────────────────
    stat_file = "정류장 운행 통계.csv"
    # BOM 문자가 값에 포함된 파일: 전 컬럼 str 로 읽어서 제거 후 재변환
    df_stat = pd.read_csv(
        os.path.join(INPUT, stat_file),
        encoding="utf-8-sig",
        dtype=str,
    )
    df_stat = df_stat.apply(lambda col: col.str.replace("\ufeff", "", regex=False))
    # 3일치 데이터 중복 → (노선ID, 노드순번) 기준 중복 제거 (구간거리·노드ID는 동일)
    df_stat = df_stat.drop_duplicates(subset=["노선ID", "노드순번"])
    # 노드순번을 정수 변환 후 정렬 (문자열 정렬 시 "10"<"2" 문제 방지)
    df_stat["_ord"] = pd.to_numeric(df_stat["노드순번"], errors="coerce").fillna(0).astype(int)
    df_stat = df_stat.sort_values(["노선ID", "_ord"])

    stop_uid_map = {s["stop_id_local"]: s["stop_uid"] for s in stops}

    route_stops: list[dict] = []
    cumul: dict[str, float] = {}

    for _, r in df_stat.iterrows():
        rid = str(r["노선ID"]).strip()
        uid = route_uid_map.get(rid, make_route_uid(REGION, rid))

        nid = str(r["노드ID"]).strip()
        # 가상 노드(bus_stop.csv에 없는 정류장)는 제외
        s_uid = stop_uid_map.get(nid)
        if s_uid is None:
            continue

        dist_m = float(r["구간거리"]) if pd.notna(r.get("구간거리")) else 0.0
        # 여행시간은 누적 센서값으로 신뢰 불가 → 통과시간누계/누계건수 사용
        try:
            cnt = float(r["누계건수"]) if pd.notna(r.get("누계건수")) else 0.0
            통과 = float(r["통과시간누계"]) if pd.notna(r.get("통과시간누계")) else 0.0
            travel_sec = 통과 / cnt if cnt > 0 else 0.0
        except (ValueError, ZeroDivisionError):
            travel_sec = 0.0

        cumul[rid] = cumul.get(rid, 0.0) + dist_m

        route_stops.append({
            "route_uid": uid,
            "stop_order": int(r["노드순번"]),
            "stop_uid": s_uid,
            "distance_m": round(dist_m, 1),
            "cumulative_m": round(cumul[rid], 1),
            "travel_time_sec": round(travel_sec),
            "direction": "",
            "is_distance_est": False,
            "source": stat_file,
        })

    print(f"  [서울] stops={len(stops):,}  routes={len(routes):,}  route_stops={len(route_stops):,}")
    return stops, routes, route_stops
