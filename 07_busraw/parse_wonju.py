"""
원주 버스 데이터 파서 (강원도)
입력:
  input/강원도/원주시/routes/{id}/info.json     (노선 기본정보: num, direction)
  input/강원도/원주시/routes/{id}/details.json  (busStop 정류장 순서 + BusTerm 운행 요약)
  input/강원도/원주시/timetables/{num}({요일}).json  (출발 시각 목록)

- updnDir="0" 정류장만 route_stops로 사용 (상행 방향)
- BusTerm.holyNm: 평일/토요일/일,공휴일/""(매일)
- timetable의 두 번째 컬럼 = 상행 기점 출발 시각
- 통학/고장/공차 노선 제외
"""

import json
import os
import re

from bus_common import (
    estimate_distance_m,
    estimate_travel_time_sec,
    fmt_time,
    make_route_uid,
    make_stop_uid,
)

INPUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "input", "강원도", "원주시")
REGION = "원주"

_SKIP_PREFIXES = ("통학",)
_SKIP_EXACT = {"고장", "공차"}

_ROUTE_TYPE_MAP: dict[str, tuple[str, bool]] = {
    "13":  ("일반", False),
    "13 ": ("일반", False),
    "14":  ("좌석", False),
    "14 ": ("좌석", False),
}


def _num_clean(num: str) -> str:
    """'6(일반)' → '6',  '공영 1(공영)' → '공영 1'"""
    return re.sub(r'\([^)]+\)', '', num).strip()


def _tt_day_types(tag: str) -> list[str]:
    """timetable 파일명 괄호 안 텍스트 → day_type 목록."""
    if not tag:
        return ["weekday", "sat", "hol"]
    if "방학" in tag or ("휴일" in tag and "공휴일" not in tag):
        return ["hol"]
    if "평일" in tag and "토요일" in tag:
        return ["weekday", "sat"]
    if "주말" in tag:
        return ["sat", "hol"]
    if "평일" in tag:
        return ["weekday"]
    if "토요일" in tag:
        return ["sat"]
    if "일" in tag and "공휴일" in tag:
        return ["hol"]
    return ["weekday"]


def _load_tt_map(tt_dir: str) -> dict[str, list[tuple[str, list[str]]]]:
    """timetable 폴더 → route_num: [(filepath, [day_types])] 매핑."""
    result: dict[str, list[tuple[str, list[str]]]] = {}
    for fname in sorted(os.listdir(tt_dir)):
        if not fname.endswith(".json"):
            continue
        m = re.match(r'^(.+?)(?:\(([^)]+)\))?\.json$', fname)
        if not m:
            continue
        route_num = m.group(1).strip()
        day_tag = m.group(2) or ""
        filepath = os.path.join(tt_dir, fname)
        result.setdefault(route_num, []).append((filepath, _tt_day_types(day_tag)))
    return result


def _read_tt_times(filepath: str) -> list[str]:
    """timetable JSON에서 두 번째 컬럼(상행 기점 출발 시각) 추출."""
    with open(filepath, encoding="utf-8") as f:
        rows = json.load(f)
    times = []
    for row in rows:
        keys = list(row.keys())
        if len(keys) < 2:
            continue
        t = fmt_time(str(row[keys[1]]).strip())
        if t:
            times.append(t)
    return times


def parse_wonju() -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    routes_dir = os.path.join(INPUT, "routes")
    tt_dir = os.path.join(INPUT, "timetables")
    tt_map = _load_tt_map(tt_dir)

    stops: list[dict] = []
    routes: list[dict] = []
    route_stops: list[dict] = []
    stop_times: list[dict] = []
    seen_stop_ids: set[str] = set()
    skipped = 0

    for rid in sorted(os.listdir(routes_dir)):
        route_dir = os.path.join(routes_dir, rid)
        info_path = os.path.join(route_dir, "info.json")
        details_path = os.path.join(route_dir, "details.json")

        if not os.path.isfile(info_path) or not os.path.isfile(details_path):
            skipped += 1
            continue

        with open(info_path, encoding="utf-8") as f:
            info = json.load(f)
        with open(details_path, encoding="utf-8") as f:
            details = json.load(f)

        num_raw = info.get("num", "")
        route_num = _num_clean(num_raw)

        # 통학/고장/공차 제외
        if any(route_num.startswith(p) for p in _SKIP_PREFIXES) or route_num in _SKIP_EXACT:
            skipped += 1
            continue

        # BusTerm 없으면 건너뜀
        bt_list = details.get("BusTerm", [])
        if not bt_list:
            skipped += 1
            continue

        bt_by_holy: dict[str, dict] = {}
        for bt in bt_list:
            bt_by_holy[bt.get("holyNm", "")] = bt

        rtype_raw = bt_list[0].get("routeTp", "")
        rt, inferred = _ROUTE_TYPE_MAP.get(rtype_raw, ("일반", True))

        route_uid = make_route_uid(REGION, rid)

        # ── 정류장 & route_stops (updnDir=0 상행만) ──────────────────
        bus_stops_raw = [s for s in details.get("busStop", []) if s.get("updnDir") == "0"]
        if not bus_stops_raw:
            skipped += 1
            continue

        bus_stops_raw.sort(key=lambda s: s.get("stationOrd", 0))

        this_route_stops: list[dict] = []
        prev_lat = prev_lon = None
        cumul = 0.0

        for i, s in enumerate(bus_stops_raw):
            sid = str(s.get("stationId", "")).strip()
            if not sid:
                continue
            lat = s.get("localY")
            lon = s.get("localX")
            s_uid = make_stop_uid(sid)

            if sid not in seen_stop_ids:
                seen_stop_ids.add(sid)
                stops.append({
                    "stop_uid": s_uid,
                    "stop_id_local": sid,
                    "mobile_no": str(s.get("mobiNum", "")).strip(),
                    "stop_name": str(s.get("stationNm", "")).strip(),
                    "lat": lat,
                    "lon": lon,
                    "region": REGION,
                    "source": f"routes/{rid}/details.json",
                })

            if prev_lat is not None and lat is not None:
                dist_m = estimate_distance_m(prev_lat, prev_lon, lat, lon)
                travel_sec = estimate_travel_time_sec(dist_m)
            else:
                dist_m = 0.0
                travel_sec = 0

            cumul += dist_m
            this_route_stops.append({
                "route_uid": route_uid,
                "stop_order": i + 1,
                "stop_uid": s_uid,
                "distance_m": round(dist_m, 1),
                "cumulative_m": round(cumul, 1),
                "travel_time_sec": travel_sec,
                "direction": "",
                "is_distance_est": True,
                "source": f"routes/{rid}/details.json",
            })
            prev_lat, prev_lon = lat, lon

        if not this_route_stops:
            skipped += 1
            continue

        route_stops.extend(this_route_stops)
        first_stop_uid = this_route_stops[0]["stop_uid"]

        # ── 시간표 (timetable 파일 매핑) ────────────────────────────
        times_by_day: dict[str, list[str]] = {"weekday": [], "sat": [], "hol": []}

        for filepath, day_types in tt_map.get(route_num, []):
            raw_times = _read_tt_times(filepath)
            for dt in day_types:
                if dt in times_by_day:
                    times_by_day[dt].extend(raw_times)

        # dedup + sort
        for dt in list(times_by_day):
            seen: set[str] = set()
            deduped = []
            for t in times_by_day[dt]:
                if t not in seen:
                    seen.add(t)
                    deduped.append(t)
            times_by_day[dt] = sorted(deduped)

        # BusTerm holyNm="" → 매일 운행이면 weekday/sat/hol 모두 채움
        if "" in bt_by_holy and not any(times_by_day.values()):
            # timetable 없고 holyNm="" → 단일 스케줄, weekday만 표시
            pass  # stop_times 없이 first/last만 BusTerm에서

        for day_type, times in times_by_day.items():
            for seq, dep in enumerate(times, 1):
                stop_times.append({
                    "route_uid": route_uid,
                    "day_type": day_type,
                    "run_seq": seq,
                    "stop_order": 1,
                    "stop_uid": first_stop_uid,
                    "departure_time": dep,
                })

        # ── first/last time ──────────────────────────────────────────
        def _bt_first(holy_keys: list[str]) -> str:
            for k in holy_keys:
                bt = bt_by_holy.get(k)
                if bt and bt.get("upFirstTime"):
                    return fmt_time(bt["upFirstTime"])
            return ""

        wf = times_by_day["weekday"][0]  if times_by_day["weekday"]  else _bt_first(["평일", ""])
        wl = times_by_day["weekday"][-1] if times_by_day["weekday"]  else ""
        sf = times_by_day["sat"][0]      if times_by_day["sat"]      else _bt_first(["토요일", ""])
        sl = times_by_day["sat"][-1]     if times_by_day["sat"]      else ""
        hf = times_by_day["hol"][0]      if times_by_day["hol"]      else _bt_first(["일,공휴일", ""])
        hl = times_by_day["hol"][-1]     if times_by_day["hol"]      else ""

        # origin/destination from direction 필드
        direction = info.get("direction", "")
        origin, destination = "", ""
        if "↔" in direction:
            parts = direction.split("↔")
            origin, destination = parts[0].strip(), parts[-1].strip()
        elif "→" in direction:
            parts = direction.split("→")
            origin, destination = parts[0].strip(), parts[-1].strip()

        routes.append({
            "route_uid": route_uid,
            "route_id_local": rid,
            "route_no": route_num,
            "route_type": rt,
            "route_type_inferred": inferred,
            "region": REGION,
            "origin": origin,
            "destination": destination,
            "weekday_headway": "",
            "sat_headway": "",
            "hol_headway": "",
            "weekday_first": wf, "weekday_last": wl,
            "weekday_first_down": "", "weekday_last_down": "",
            "sat_first": sf, "sat_last": sl,
            "sat_first_down": "", "sat_last_down": "",
            "hol_first": hf, "hol_last": hl,
            "hol_first_down": "", "hol_last_down": "",
            "service_days": "",
            "operator": "",
            "source": f"routes/{rid}/info.json",
        })

    print(f"  [원주] stops={len(stops):,}  routes={len(routes):,}  "
          f"route_stops={len(route_stops):,}  stop_times={len(stop_times):,}  "
          f"(건너뜀={skipped})")
    return stops, routes, route_stops, stop_times
