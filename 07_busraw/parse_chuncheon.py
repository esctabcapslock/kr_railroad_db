"""
춘천 버스 데이터 파서 (강원도)
입력:
  input/강원도/춘천시/routes/{id}/info.json     (노선 기본정보)
  input/강원도/춘천시/routes/{id}/details.json  (정류장+정차시각 full timetable)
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

INPUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "input", "강원도", "춘천시")
REGION = "춘천"

# days 필드 → service_days 정규화
def _parse_service_days(days: str) -> str:
    d = str(days).strip()
    if d in ("매일", "일, 월, 화, 수, 목, 금, 토"):
        return "매일"
    if d == "월, 화, 수, 목, 금":
        return "평일"
    if d == "월, 화, 수, 목":
        return "월화수목"
    if d in ("토, 일", "토,일"):
        return "주말"
    if d == "토":
        return "토"
    return d  # 알 수 없는 값은 그대로


def _day_types_for(service_days: str) -> list[str]:
    """service_days → 생성할 day_type 목록."""
    if service_days in ("매일", ""):
        return ["weekday", "sat", "hol"]
    if service_days in ("평일", "월화수목"):
        return ["weekday"]
    if service_days == "주말":
        return ["sat", "hol"]
    if service_days == "토":
        return ["sat"]
    return ["weekday"]


def parse_chuncheon() -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    routes_dir = os.path.join(INPUT, "routes")

    stops: list[dict] = []
    routes: list[dict] = []
    route_stops: list[dict] = []
    stop_times: list[dict] = []
    seen_stop_ids: set[str] = set()
    skipped = 0

    for rid in sorted(os.listdir(routes_dir)):
        route_dir = os.path.join(routes_dir, rid)
        details_path = os.path.join(route_dir, "details.json")
        info_path = os.path.join(route_dir, "info.json")

        if not os.path.isfile(details_path):
            skipped += 1
            continue

        with open(details_path, encoding="utf-8") as f:
            details = json.load(f)

        info: dict = {}
        if os.path.isfile(info_path):
            with open(info_path, encoding="utf-8") as f:
                info = json.load(f)

        route_uid = make_route_uid(REGION, rid)
        service_days = _parse_service_days(details.get("days", "매일"))
        active_day_types = _day_types_for(service_days)

        stop_list = details.get("stops", [])
        if not stop_list:
            skipped += 1
            continue

        n_trips = len(stop_list[0].get("times", []))

        # ── 정류장 & route_stops ─────────────────────────────────────
        this_route_stops: list[dict] = []
        prev_lat = prev_lon = None
        cumul = 0.0

        for order_0, s in enumerate(stop_list):
            raw_sid = s.get("stop_id")
            # stop_id가 None 또는 ""이면 service_id로 대체 (str(None)="None" 해시 충돌 방지)
            sid = str(raw_sid).strip() if raw_sid else ""
            if not sid:
                svc = str(s.get("service_id", "")).strip()
                sid = f"SVC_{svc}" if svc else ""
            if not sid:
                continue
            lat = s.get("lat")
            lon = s.get("lng")
            s_uid = make_stop_uid(sid)

            if sid not in seen_stop_ids:
                seen_stop_ids.add(sid)
                stops.append({
                    "stop_uid": s_uid,
                    "stop_id_local": sid,
                    "mobile_no": str(s.get("service_id", "")).strip(),
                    "stop_name": str(s.get("name", "")).strip(),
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
                "stop_order": order_0 + 1,
                "stop_uid": s_uid,
                "distance_m": round(dist_m, 1),
                "cumulative_m": round(cumul, 1),
                "travel_time_sec": travel_sec,
                "direction": "",
                "is_distance_est": True,
                "source": f"routes/{rid}/details.json",
            })
            prev_lat, prev_lon = lat, lon

        route_stops.extend(this_route_stops)

        # ── stop_times ───────────────────────────────────────────────
        for day_type in active_day_types:
            for trip_idx in range(n_trips):
                run_seq = trip_idx + 1
                for rs in this_route_stops:
                    s_data = stop_list[rs["stop_order"] - 1]
                    times_arr = s_data.get("times", [])
                    if trip_idx >= len(times_arr):
                        continue
                    dep = fmt_time(times_arr[trip_idx])
                    if not dep:
                        continue
                    stop_times.append({
                        "route_uid": route_uid,
                        "day_type": day_type,
                        "run_seq": run_seq,
                        "stop_order": rs["stop_order"],
                        "stop_uid": rs["stop_uid"],
                        "departure_time": dep,
                    })

        # ── 노선 ─────────────────────────────────────────────────────
        first_stop_times = stop_list[0].get("times", []) if stop_list else []
        wf = fmt_time(first_stop_times[0])  if first_stop_times else ""
        wl = fmt_time(first_stop_times[-1]) if first_stop_times else ""
        sf = wf if "sat" in active_day_types else ""
        sl = wl if "sat" in active_day_types else ""
        hf = wf if "hol" in active_day_types else ""
        hl = wl if "hol" in active_day_types else ""

        rno = str(info.get("num", rid)).strip()
        origin = ""
        destination = ""
        if stop_list:
            origin = str(stop_list[0].get("name", "")).strip()
            destination = str(stop_list[-1].get("name", "")).strip()

        routes.append({
            "route_uid": route_uid,
            "route_id_local": rid,
            "route_no": rno,
            "route_type": "일반",
            "route_type_inferred": True,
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
            "service_days": service_days,
            "operator": "",
            "source": f"routes/{rid}/details.json",
        })

    print(f"  [춘천] stops={len(stops):,}  routes={len(routes):,}  "
          f"route_stops={len(route_stops):,}  stop_times={len(stop_times):,}  "
          f"(건너뜀={skipped})")
    return stops, routes, route_stops, stop_times
