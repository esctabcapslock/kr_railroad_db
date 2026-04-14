"""
천안/아산 공통 API 포맷 파서 — 천안 담당
입력:
  input/충청남도/천안시/getRouteList.json    (노선 목록)
  input/충청남도/천안시/routes/{id}/stops.json      (정류장 순서+좌표)
  input/충청남도/천안시/routes/{id}/timetable.json  (출발시각 목록)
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

INPUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "input", "충청남도", "천안시")
REGION = "천안"

_ROUTE_TYPE_MAP: dict[str, tuple[str, bool]] = {
    "13":  ("일반", False),
    "13 ": ("일반", False),
    "14":  ("좌석", False),
    "14 ": ("좌석", False),
    "101": ("일반", True),
    "102": ("일반", True),
}


def _military_to_hhmm(s) -> str:
    """"0635" / "06:35" → "06:35",  빈값/None → ""."""
    if not s:
        return ""
    s = str(s).strip()
    if len(s) == 4 and s.isdigit():
        return f"{s[:2]}:{s[2:]}"
    return fmt_time(s)


def parse_cheonan() -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    routes_dir = os.path.join(INPUT, "routes")

    with open(os.path.join(INPUT, "getRouteList.json"), encoding="utf-8") as f:
        route_list = json.load(f)["resultList"]

    stops: list[dict] = []
    routes: list[dict] = []
    route_stops: list[dict] = []
    stop_times: list[dict] = []
    seen_stop_ids: set[str] = set()

    for r in route_list:
        rid = str(r["ROUTE_ID"])
        rno = str(r.get("ROUTE_NAME", "")).strip()
        rtype_raw = str(r.get("ROUTE_TYPE", "")).strip()
        rt, inferred = _ROUTE_TYPE_MAP.get(rtype_raw, ("일반", True))
        route_uid = make_route_uid(REGION, rid)

        route_dir = os.path.join(routes_dir, rid)
        if not os.path.isdir(route_dir):
            continue

        # ── 정류장 & route_stops ─────────────────────────────────────
        stops_path = os.path.join(route_dir, "stops.json")
        this_route_stops: list[dict] = []
        first_stop_uid = ""

        if os.path.exists(stops_path):
            with open(stops_path, encoding="utf-8") as f:
                stop_data = json.load(f)

            prev_lat = prev_lon = None
            cumul = 0.0

            for i, s in enumerate(stop_data):
                sid = str(s["STOP_ID"])
                lat = float(s["LAT"]) if s.get("LAT") is not None else None
                lon = float(s["LNG"]) if s.get("LNG") is not None else None
                s_uid = make_stop_uid(sid)

                if sid not in seen_stop_ids:
                    seen_stop_ids.add(sid)
                    stops.append({
                        "stop_uid": s_uid,
                        "stop_id_local": sid,
                        "mobile_no": str(s.get("SERVICE_ID", "")).strip(),
                        "stop_name": str(s.get("STOP_NAME", "")).strip(),
                        "lat": lat,
                        "lon": lon,
                        "region": REGION,
                        "source": f"routes/{rid}/stops.json",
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
                    "source": f"routes/{rid}/stops.json",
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
            weekday_times = [t for t in (fmt_time(x) for x in tt.get("평일 출발시간", [])) if t]
            sat_times     = [t for t in (fmt_time(x) for x in tt.get("주말 출발시간", [])) if t]
            hol_times     = [t for t in (fmt_time(x) for x in tt.get("공휴일 출발시간", [])) if t]
            # "임시 출발시간" 제외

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
        wf = weekday_times[0]  if weekday_times else _military_to_hhmm(r.get("FST_TIME"))
        wl = weekday_times[-1] if weekday_times else _military_to_hhmm(r.get("LST_TIME"))
        routes.append({
            "route_uid": route_uid,
            "route_id_local": rid,
            "route_no": rno,
            "route_type": rt,
            "route_type_inferred": inferred,
            "region": REGION,
            "origin": str(r.get("ST_STOP_NAME", "")).strip(),
            "destination": str(r.get("ED_STOP_NAME", "")).strip(),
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
            "operator": "",
            "source": "getRouteList.json",
        })

    print(f"  [천안] stops={len(stops):,}  routes={len(routes):,}  "
          f"route_stops={len(route_stops):,}  stop_times={len(stop_times):,}")
    return stops, routes, route_stops, stop_times
