"""frequencies.txt builder — bus routes as headway-based service.

For each bus route × day type, creates:
  - one synthetic trip in trips.txt (via returned DataFrame)
  - one or more frequency entries covering the operating window

Headway strings can be:
  - single number: "10"
  - range: "9-17"  (we use the minimum)
  - "nan" / empty  → skip
"""
from __future__ import annotations
import re
import pandas as pd
from pathlib import Path

DAY_TYPES = [
    ("DAY", "weekday_headway", "weekday_first", "weekday_last"),
    ("SAT", "sat_headway",     "sat_first",     "sat_last"),
    ("HOL", "hol_headway",     "hol_first",     "hol_last"),
]


def _parse_headway_min(s: str) -> int | None:
    s = str(s).strip()
    if not s or s.lower() == "nan":
        return None
    nums = re.findall(r"\d+", s)
    if not nums:
        return None
    return min(int(n) for n in nums)


def _time_str_to_sec(s: str) -> int | None:
    s = str(s).strip()
    if not s or s.lower() == "nan":
        return None
    parts = s.split(":")
    if len(parts) < 2:
        return None
    try:
        h, m = int(parts[0]), int(parts[1])
        sec_s = int(float(parts[2])) if len(parts) == 3 else 0
        return h * 3600 + m * 60 + sec_s
    except ValueError:
        return None


def _sec_to_gtfs(sec: int) -> str:
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


# Speed fallback by route_type when travel_time_sec is missing
_SPEED_BY_TYPE: dict[str, float] = {
    "광역급행": 70_000 / 3600,  # 70 km/h — M버스 (전용차로+고속도로)
    "경기순환": 70_000 / 3600,  # 70 km/h — 경기순환버스
    "광역":    70_000 / 3600,   # 70 km/h — 고속도로 광역버스
    "직행좌석": 70_000 / 3600,
    "좌석":    50_000 / 3600,   # 50 km/h
    "시외":    80_000 / 3600,
    "고속":   100_000 / 3600,  # 100 km/h
}
_DEFAULT_SPEED = 30_000 / 3600  # 30 km/h — 시내버스

# Minimum segment time (seconds) when both travel_time_sec AND distance_m are 0
_MIN_T_BY_TYPE: dict[str, int] = {
    "광역급행": 180,  # 3분
    "경기순환": 180,  # 3분
    "광역":    180,  # 3분
    "직행좌석": 180,
    "시외":    180,
    "고속":    180,
}
_DEFAULT_MIN_T = 60  # 1분 — 시내버스


def _segment_time(t_sec_raw: int, dist_m: float, speed: float, min_t: int) -> int:
    """Compute inter-stop travel time in seconds."""
    if t_sec_raw > 0:
        return t_sec_raw
    if dist_m > 0:
        return max(int(dist_m / speed), min_t)
    return min_t


def _build_stop_times(
    bus_route_stop: pd.DataFrame,
    trip_rows: list[dict],
    route_to_type: dict[str, str],
    out: Path,
) -> None:
    """
    Append template stop_times rows for each synthetic bus trip to stop_times.txt.

    GTFS frequency service requires a template trip in stop_times.txt that
    defines the stop sequence and inter-stop travel times.  The absolute
    departure times in stop_times are meaningless for frequency trips; only
    the *differences* between consecutive stops matter — they define how long
    each segment takes.

    Speed fallback is route-type-aware: 광역/직행좌석 use 80 km/h, local use 30 km/h.
    """
    # Map route_uid → sorted list of (stop_order, stop_uid, dist_m, t_sec_raw)
    # Store raw values; per-route speed is applied later
    rs_by_route: dict[str, list[tuple[int, str, float, int]]] = {}
    for _, row in bus_route_stop.iterrows():
        rid = str(row["route_uid"])
        try:
            order = int(row["stop_order"])
        except (ValueError, TypeError):
            continue
        stop_uid  = str(row["stop_uid"])
        dist_m    = float(row.get("distance_m", 0) or 0)
        t_sec_raw = int(float(row.get("travel_time_sec", 0) or 0))
        rs_by_route.setdefault(rid, []).append((order, stop_uid, dist_m, t_sec_raw))

    for rid in rs_by_route:
        rs_by_route[rid].sort(key=lambda x: x[0])

    # One representative trip_id per route (all service_ids share the same shape)
    route_to_rep_trip: dict[str, str] = {}
    for tr in trip_rows:
        route_uid = tr["route_id"]
        if route_uid not in route_to_rep_trip:
            route_to_rep_trip[route_uid] = tr["trip_id"]

    # Build all stop_times rows; deduplicate by trip_id (one per service_id)
    trip_to_route: dict[str, str] = {tr["trip_id"]: tr["route_id"] for tr in trip_rows}

    st_rows: list[dict] = []
    for trip_id, route_uid in trip_to_route.items():
        stops = rs_by_route.get(route_uid, [])
        if not stops:
            continue
        rtype = route_to_type.get(route_uid, "간선")
        speed = _SPEED_BY_TYPE.get(rtype, _DEFAULT_SPEED)
        min_t = _MIN_T_BY_TYPE.get(rtype, _DEFAULT_MIN_T)
        cum_sec = 0
        for seq, (order, stop_uid, dist_m, t_sec_raw) in enumerate(stops, start=1):
            # t_sec_raw = 이전 정류장 → 이 정류장의 진입 소요시간.
            # 첫 정류장은 진입 없으므로 seq>1부터 더한다.
            if seq > 1:
                cum_sec += _segment_time(t_sec_raw, dist_m, speed, min_t)
            t_str = _sec_to_gtfs(cum_sec)
            st_rows.append({
                "trip_id":        trip_id,
                "arrival_time":   t_str,
                "departure_time": t_str,
                "stop_id":        stop_uid,
                "stop_sequence":  seq,
            })

    if not st_rows:
        print("  stop_times.txt (bus): no rows generated — check bus_route_stop.csv")
        return

    st_df = pd.DataFrame(st_rows)
    # Append to existing stop_times.txt (rail already written)
    existing_path = out / "stop_times.txt"
    if existing_path.exists():
        existing = pd.read_csv(existing_path, dtype=str)
        combined = pd.concat([existing, st_df.astype(str)], ignore_index=True)
        combined.to_csv(existing_path, index=False)
        print(f"  stop_times.txt (bus): +{len(st_df):,} rows → {len(combined):,} total")
    else:
        st_df.to_csv(existing_path, index=False)
        print(f"  stop_times.txt (bus): {len(st_df):,} rows")


def build(
    bus_route: pd.DataFrame,
    bus_route_stop: pd.DataFrame,
    out: Path,
    exact_route_uids: set[str] | None = None,
) -> pd.DataFrame:
    """Returns DataFrame of synthetic bus trip rows to be appended to trips.txt."""
    freq_rows: list[dict] = []
    trip_rows: list[dict] = []
    _exact = exact_route_uids or set()

    for _, r in bus_route.iterrows():
        route_uid = str(r["route_uid"])
        if route_uid in _exact:
            continue
        dest      = str(r.get("destination", ""))

        for service_id, hw_col, first_col, last_col in DAY_TYPES:
            hw_min = _parse_headway_min(str(r.get(hw_col, "")))
            if hw_min is None or hw_min <= 0:
                continue
            first_sec = _time_str_to_sec(str(r.get(first_col, "")))
            last_sec  = _time_str_to_sec(str(r.get(last_col, "")))
            if first_sec is None or last_sec is None:
                continue
            if last_sec <= first_sec:
                last_sec += 86400  # overnight

            trip_id = f"{route_uid}__{service_id}"

            trip_rows.append({
                "route_id":      route_uid,
                "service_id":    service_id,
                "trip_id":       trip_id,
                "trip_headsign": dest,
                "direction_id":  0,
                "block_id":      "",
            })

            freq_rows.append({
                "trip_id":      trip_id,
                "start_time":   _sec_to_gtfs(first_sec),
                "end_time":     _sec_to_gtfs(last_sec),
                "headway_secs": hw_min * 60,
                "exact_times":  0,
            })

    freq_df = pd.DataFrame(freq_rows)
    freq_df.to_csv(out / "frequencies.txt", index=False)

    trip_df = pd.DataFrame(trip_rows)
    print(f"  frequencies.txt: {len(freq_df)} entries for {len(trip_df)} bus trips")

    # Build route_uid → route_type mapping for speed-aware stop_times
    route_to_type = {
        str(r["route_uid"]): str(r.get("route_type", "간선"))
        for _, r in bus_route.iterrows()
    }

    # Generate template stop_times for each bus trip so RAPTOR can route them
    _build_stop_times(bus_route_stop, trip_rows, route_to_type, out)

    return trip_df
