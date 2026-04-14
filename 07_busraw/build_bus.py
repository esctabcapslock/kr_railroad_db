"""
버스 데이터 통합 빌드 스크립트
  서울 + 경기 + 인천 + 천안 + 아산 + 춘천 + 영월 + 원주 파서를 호출하고 결과를 합쳐서 out/ 에 저장.

  서울/경기는 수도권 BIS ID를 공유하므로 stop_uid가 동일 → dedup 처리.

출력:
  07_busraw/out/bus_stop.csv
  07_busraw/out/bus_route.csv
  07_busraw/out/bus_route_stop.csv
  07_busraw/out/bus_stop_times.csv
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bus_common import write_csv
from parse_asan import parse_asan
from parse_cheonan import parse_cheonan
from parse_chuncheon import parse_chuncheon
from parse_gyeonggi import parse_gyeonggi
from parse_incheon import parse_incheon
from parse_seoul import parse_seoul
from parse_wonju import parse_wonju
from parse_yeongwol import parse_yeongwol

_TIME_PREFIXES = ("weekday", "sat", "hol")
_TIME_DIRS = ("", "_down")


def _extend_last(first_str: str, last_str: str) -> str:
    """막차가 자정을 넘기는 경우 25:xx, 26:xx 표기로 변환.
    첫차 시각보다 막차 시각(0~23시)이 이른 경우 +24h."""
    if not first_str or not last_str:
        return last_str
    try:
        fh = int(first_str.split(":")[0])
        lh = int(last_str.split(":")[0])
        lm = last_str.split(":")[1]
        if lh < fh:   # 막차가 첫차보다 이른 시각 = 자정 이후
            return f"{lh + 24}:{lm}"
    except (ValueError, IndexError):
        pass
    return last_str


def _fill_schedule(r: dict) -> dict:
    """
    누락된 시간 필드를 같은 값으로 채운다.
    우선순위:
      1. down 없으면 → up 값으로
      2. sat 없으면 → weekday 값으로  (service_days가 평일전용이면 스킵)
      3. hol 없으면 → sat 값으로      (service_days가 평일전용이면 스킵)
    이후 각 (prefix, dir) 쌍에 대해 막차 자정 넘김 보정 적용.
    """
    r = dict(r)
    service_days = str(r.get("service_days", ""))
    weekday_only = service_days in ("평일", "월화수목")

    # 1. down 누락 → up으로
    for p in _TIME_PREFIXES:
        if not r.get(f"{p}_first_down"):
            r[f"{p}_first_down"] = r.get(f"{p}_first", "")
        if not r.get(f"{p}_last_down"):
            r[f"{p}_last_down"] = r.get(f"{p}_last", "")

    # 2. sat 누락 → weekday로 (주말 운행 없는 노선은 스킵)
    if not weekday_only:
        for s in ("first", "last", "first_down", "last_down"):
            if not r.get(f"sat_{s}"):
                r[f"sat_{s}"] = r.get(f"weekday_{s}", "")

    # 3. hol 누락 → sat으로
    if not weekday_only:
        for s in ("first", "last", "first_down", "last_down"):
            if not r.get(f"hol_{s}"):
                r[f"hol_{s}"] = r.get(f"sat_{s}", "")

    # 4. 막차 자정 넘김 보정
    for p in _TIME_PREFIXES:
        for d in _TIME_DIRS:
            r[f"{p}_last{d}"] = _extend_last(
                r.get(f"{p}_first{d}", ""),
                r.get(f"{p}_last{d}", ""),
            )

    return r

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")

STOP_FIELDS = [
    "stop_uid", "stop_id_local", "mobile_no", "stop_name", "lat", "lon", "region", "source",
]
ROUTE_FIELDS = [
    "route_uid", "route_id_local", "route_no", "route_type", "route_type_inferred",
    "region", "origin", "destination",
    "weekday_headway", "sat_headway", "hol_headway",
    "weekday_first", "weekday_last", "weekday_first_down", "weekday_last_down",
    "sat_first", "sat_last", "sat_first_down", "sat_last_down",
    "hol_first", "hol_last", "hol_first_down", "hol_last_down",
    "operator", "service_days", "source",
]
RS_FIELDS = [
    "route_uid", "stop_order", "stop_uid",
    "distance_m", "cumulative_m", "travel_time_sec",
    "direction", "is_distance_est", "source",
]
STOP_TIMES_FIELDS = [
    "route_uid", "day_type", "run_seq", "stop_order", "stop_uid", "departure_time",
]


def main():
    print("=== build_bus ===")

    print("\n[1/8] 서울 파싱...")
    stops_s, routes_s, rs_s = parse_seoul()

    print("\n[2/8] 경기 파싱...")
    stops_g, routes_g, rs_g = parse_gyeonggi()

    print("\n[3/8] 인천 파싱...")
    stops_i, routes_i, rs_i = parse_incheon()

    print("\n[4/8] 천안 파싱...")
    stops_cn, routes_cn, rs_cn, st_cn = parse_cheonan()

    print("\n[5/8] 아산 파싱...")
    stops_as, routes_as, rs_as, st_as = parse_asan()

    print("\n[6/8] 춘천 파싱...")
    stops_cc, routes_cc, rs_cc, st_cc = parse_chuncheon()

    print("\n[7/8] 영월 파싱...")
    stops_yw, routes_yw, rs_yw, st_yw = parse_yeongwol()

    print("\n[8/8] 원주 파싱...")
    stops_wj, routes_wj, rs_wj, st_wj = parse_wonju()

    # ── 정류장 중복 제거 ─────────────────────────────────────────────────
    # 1단계: 서울/경기 BIS ID 공유 → stop_uid 동일 → 먼저 등장한 쪽 유지 (서울 우선)
    print("\n[병합] 정류장 dedup...")
    seen_stop_uid: set[str] = set()
    all_stops: list[dict] = []
    for stop in stops_s + stops_g + stops_i:
        uid = stop["stop_uid"]
        if uid not in seen_stop_uid:
            seen_stop_uid.add(uid)
            all_stops.append(stop)
    dup_count = len(stops_s) + len(stops_g) + len(stops_i) - len(all_stops)
    print(f"  서울 {len(stops_s):,} + 경기 {len(stops_g):,} + 인천 {len(stops_i):,} "
          f"→ {len(all_stops):,} (중복 제거 {dup_count:,}개)")

    # 천안/아산/춘천/영월/원주는 별도 stop_id 체계 → BIS 충돌 없음, 단순 dedup
    for stop in stops_cn + stops_as + stops_cc + stops_yw + stops_wj:
        uid = stop["stop_uid"]
        if uid not in seen_stop_uid:
            seen_stop_uid.add(uid)
            all_stops.append(stop)
    print(f"  천안 {len(stops_cn):,} + 아산 {len(stops_as):,} + 춘천 {len(stops_cc):,}"
          f" + 영월 {len(stops_yw):,} + 원주 {len(stops_wj):,} 추가 "
          f"→ 전체 {len(all_stops):,}")

    # 2단계: 인천 노선이 서울/경기 정류소를 경유하는 케이스 처리
    # 경유표(route_stop)의 정류소명이 인천 정규 정류소명과 다르면 서울/경기 uid로 리다이렉트.
    # 예: 인천 3000번이 경기 '매수리마을'(35725) 경유 → BS_44c801e76f(경기)로 교체

    # 서울/경기: (mobile_no, stop_name) → stop_uid
    sg_by_mobile: dict[tuple[str, str], str] = {}
    for stop in stops_s + stops_g:
        mn = str(stop.get("mobile_no", "")).strip()
        sn = str(stop.get("stop_name", "")).strip()
        if mn and sn:
            sg_by_mobile[(mn, sn)] = stop["stop_uid"]

    # 인천: stop_uid → (mobile_no, canonical_stop_name)
    ic_stop_info: dict[str, tuple[str, str]] = {
        s["stop_uid"]: (str(s.get("mobile_no", "")).strip(), str(s.get("stop_name", "")).strip())
        for s in stops_i
    }

    uid_remap: dict[str, str] = {}   # incheon_uid → sg_uid
    redirect_uids: set[str] = set()

    for rs in rs_i:
        s_uid = rs["stop_uid"]
        rs_name = rs.get("_stop_name", "")
        if not rs_name or s_uid not in ic_stop_info:
            continue
        mobile_no, canonical_name = ic_stop_info[s_uid]
        if rs_name == canonical_name:
            continue  # 이름 일치 → 정상
        # 경유표 이름이 인천 정규 이름과 다름 → 서울/경기에서 찾기
        sg_uid = sg_by_mobile.get((mobile_no, rs_name))
        if sg_uid and sg_uid != s_uid:
            uid_remap[s_uid] = sg_uid

    # 리다이렉트된 인천 정류소 중 다른 노선에서도 정규 이름으로 쓰이는 경우 제거 안 함
    # (같은 uid가 정상 경유로도 쓰일 수 있으므로 stop 자체는 유지)
    if uid_remap:
        rs_i = [
            {**r, "stop_uid": uid_remap.get(r["stop_uid"], r["stop_uid"])}
            for r in rs_i
        ]
        print(f"  인천 route_stop 경기/서울 리다이렉트: {len(uid_remap):,}개 uid 패턴")

    all_routes = [_fill_schedule(r) for r in
                  routes_s + routes_g + routes_i + routes_cn + routes_as + routes_cc
                  + routes_yw + routes_wj]
    # _stop_name 임시 필드 제거 후 병합
    all_rs = (rs_s + rs_g
              + [{k: v for k, v in r.items() if k != "_stop_name"} for r in rs_i]
              + rs_cn + rs_as + rs_cc + rs_yw + rs_wj)
    all_stop_times = st_cn + st_as + st_cc + st_yw + st_wj

    # ── 최종 검증: bus_stop.csv에 없는 정류장을 bus_route_stop.csv에서 제거 ──
    # 가상 정류장(GPS 없음)이나 참조 오류로 인해 bus_stop에 없는 UID가
    # bus_route_stop에 포함되면 RAPTOR 라우팅 오류 발생.
    known_stop_uids: set[str] = {s["stop_uid"] for s in all_stops}
    pre_filter = len(all_rs)
    all_rs = [r for r in all_rs if r["stop_uid"] in known_stop_uids]
    ghost_removed = pre_filter - len(all_rs)
    if ghost_removed:
        print(f"  [필터] bus_stop에 없는 정류장 제거: {ghost_removed:,}개 route_stop 행")

    # ── 저장 ──────────────────────────────────────────────────────────────
    print("\n[저장]")
    write_csv(os.path.join(OUT, "bus_stop.csv"), all_stops, STOP_FIELDS)
    write_csv(os.path.join(OUT, "bus_route.csv"), all_routes, ROUTE_FIELDS)
    write_csv(os.path.join(OUT, "bus_route_stop.csv"), all_rs, RS_FIELDS)
    write_csv(os.path.join(OUT, "bus_stop_times.csv"), all_stop_times, STOP_TIMES_FIELDS)

    print(f"\n노선 합계: 서울 {len(routes_s):,} + 경기 {len(routes_g):,} + 인천 {len(routes_i):,}"
          f" + 천안 {len(routes_cn):,} + 아산 {len(routes_as):,} + 춘천 {len(routes_cc):,}"
          f" + 영월 {len(routes_yw):,} + 원주 {len(routes_wj):,} = {len(all_routes):,}")
    print(f"노선-정류장 합계: {len(all_rs):,}")
    print(f"stop_times 합계: 천안 {len(st_cn):,} + 아산 {len(st_as):,} + 춘천 {len(st_cc):,}"
          f" + 영월 {len(st_yw):,} + 원주 {len(st_wj):,} = {len(all_stop_times):,}")
    print("done.")


if __name__ == "__main__":
    main()
