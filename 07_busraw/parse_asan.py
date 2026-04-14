"""
아산 버스 데이터 파서
입력:
  input/충청남도/아산시/busRouteList.json       (노선 목록)
  input/충청남도/아산시/busStopList.json        (전체 정류장)
  input/충청남도/아산시/routes/{id}/map.json    (busStopMapList — 정류장 순서)
  input/충청남도/아산시/routes/{id}/timetable.json  (출발시각 목록)
"""

import json
import os

from bus_common import (
    estimate_distance_m,
    estimate_travel_time_sec,
    fmt_time,
    make_route_uid,
    make_stop_uid,
)

INPUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "input", "충청남도", "아산시")
REGION = "아산"

_ROUTE_TYPE_MAP: dict[str, tuple[str, bool]] = {
    "13":  ("일반", False),
    "13 ": ("일반", False),
    "14":  ("좌석", False),
    "14 ": ("좌석", False),
    "101": ("일반", True),
    "102": ("일반", True),
    "103": ("일반", True),
}


def _military_to_hhmm(s) -> str:
    if not s:
        return ""
    s = str(s).strip()
    if len(s) == 4 and s.isdigit():
        return f"{s[:2]}:{s[2:]}"
    return fmt_time(s)


def parse_asan() -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    routes_dir = os.path.join(INPUT, "routes")

    # ── 전체 정류장 로드 ─────────────────────────────────────────────
    with open(os.path.join(INPUT, "busStopList.json"), encoding="utf-8") as f:
        stop_list_data = json.load(f)["busStopList"]

    stops: list[dict] = []
    seen_stop_ids: set[str] = set()

    for s in stop_list_data:
        sid = str(s.get("stop_id", "")).strip()
        if not sid or sid in seen_stop_ids:
            continue
        seen_stop_ids.add(sid)
        lat_raw = s.get("lat", "")
        lon_raw = s.get("lng", "")
        try:
            lat = float(lat_raw) if lat_raw else None
        except (ValueError, TypeError):
            lat = None
        try:
            lon = float(lon_raw) if lon_raw else None
        except (ValueError, TypeError):
            lon = None
        stops.append({
            "stop_uid": make_stop_uid(sid),
            "stop_id_local": sid,
            "mobile_no": str(s.get("service_id", "")).strip(),
            "stop_name": str(s.get("stop_name", "")).strip(),
            "lat": lat,
            "lon": lon,
            "region": REGION,
            "source": "busStopList.json",
        })

    # ── 노선 로드 ────────────────────────────────────────────────────
    with open(os.path.join(INPUT, "busRouteList.json"), encoding="utf-8") as f:
        route_list_data = json.load(f)["busRouteList"]

    routes: list[dict] = []
    route_stops: list[dict] = []
    stop_times: list[dict] = []

    for r in route_list_data:
        rid = str(r.get("route_id", "")).strip()
        rno = str(r.get("route_name", "")).strip()
        rtype_raw = str(r.get("route_type", "")).strip()
        rt, inferred = _ROUTE_TYPE_MAP.get(rtype_raw, ("일반", True))
        route_uid = make_route_uid(REGION, rid)

        route_dir = os.path.join(routes_dir, rid)
        if not os.path.isdir(route_dir):
            continue

        # ── 정류장 순서 (map.json → busStopMapList) ──────────────────
        map_path = os.path.join(route_dir, "map.json")
        this_route_stops: list[dict] = []
        first_stop_uid = ""

        if os.path.exists(map_path):
            with open(map_path, encoding="utf-8") as f:
                map_data = json.load(f)

            stop_map_list = map_data.get("busStopMapList", [])
            prev_lat = prev_lon = None
            cumul = 0.0

            for i, s in enumerate(stop_map_list):
                sid = str(s.get("stop_id", "")).strip()
                if not sid:
                    continue
                lat_raw = s.get("lat", "")
                lon_raw = s.get("lng", "")
                try:
                    lat = float(lat_raw) if lat_raw else None
                except (ValueError, TypeError):
                    lat = None
                try:
                    lon = float(lon_raw) if lon_raw else None
                except (ValueError, TypeError):
                    lon = None

                s_uid = make_stop_uid(sid)

                # busStopMapList의 정류장이 busStopList에 없으면 추가
                if sid not in seen_stop_ids:
                    seen_stop_ids.add(sid)
                    stops.append({
                        "stop_uid": s_uid,
                        "stop_id_local": sid,
                        "mobile_no": str(s.get("service_id", "")).strip(),
                        "stop_name": str(s.get("stop_name", "")).strip(),
                        "lat": lat,
                        "lon": lon,
                        "region": REGION,
                        "source": f"routes/{rid}/map.json",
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
                    "source": f"routes/{rid}/map.json",
                })
                prev_lat, prev_lon = lat, lon

            if this_route_stops:
                first_stop_uid = this_route_stops[0]["stop_uid"]

        route_stops.extend(this_route_stops)

        # ── 시간표 ───────────────────────────────────────────────────
        tt_path = os.path.join(route_dir, "timetable.json")
        weekday_times: list[str] = []
        sat_times: list[str] = []
        hol_times: list[str] = []

        if os.path.exists(tt_path):
            with open(tt_path, encoding="utf-8") as f:
                tt = json.load(f)

            for entry in tt.get("busTimeList", []):
                dep = _military_to_hhmm(entry.get("departure_time", ""))
                if not dep:
                    continue
                if entry.get("week_operation_flag") == "1":
                    weekday_times.append(dep)
                if entry.get("sat_operation_flag") == "1":
                    sat_times.append(dep)
                if entry.get("holidy_operation_flag") == "1":
                    hol_times.append(dep)

            # busTimeList는 이미 ord 순이지만 혹시 중복될 수 있으므로 dedup 유지 순서
            def _dedup_sorted(lst: list[str]) -> list[str]:
                seen: set[str] = set()
                result = []
                for x in lst:
                    if x not in seen:
                        seen.add(x)
                        result.append(x)
                return sorted(result)

            weekday_times = _dedup_sorted(weekday_times)
            sat_times     = _dedup_sorted(sat_times)
            hol_times     = _dedup_sorted(hol_times)

        for day_type, times in (("weekday", weekday_times), ("sat", sat_times), ("hol", hol_times)):
            for seq, dep in enumerate(times, 1):
                stop_times.append({
                    "route_uid": route_uid,
                    "day_type": day_type,
                    "run_seq": seq,
                    "stop_order": 1,
                    "stop_uid": first_stop_uid,
                    "departure_time": dep,
                })

        # ── 노선 ─────────────────────────────────────────────────────
        wf = weekday_times[0]  if weekday_times else _military_to_hhmm(r.get("start_time"))
        wl = weekday_times[-1] if weekday_times else _military_to_hhmm(r.get("end_time"))
        routes.append({
            "route_uid": route_uid,
            "route_id_local": rid,
            "route_no": rno,
            "route_type": rt,
            "route_type_inferred": inferred,
            "region": REGION,
            "origin": str(r.get("st_stop_name", "")).strip(),
            "destination": str(r.get("ed_stop_name", "")).strip(),
            "weekday_headway": "",
            "sat_headway": "",
            "hol_headway": "",
            "weekday_first": wf, "weekday_last": wl,
            "weekday_first_down": "", "weekday_last_down": "",
            "sat_first": sat_times[0]  if sat_times else "",
            "sat_last":  sat_times[-1] if sat_times else "",
            "sat_first_down": "", "sat_last_down": "",
            "hol_first": hol_times[0]  if hol_times else "",
            "hol_last":  hol_times[-1] if hol_times else "",
            "hol_first_down": "", "hol_last_down": "",
            "service_days": "",
            "operator": str(r.get("company_name", "") or "").strip(),
            "source": "busRouteList.json",
        })

    print(f"  [아산] stops={len(stops):,}  routes={len(routes):,}  "
          f"route_stops={len(route_stops):,}  stop_times={len(stop_times):,}")
    return stops, routes, route_stops, stop_times
