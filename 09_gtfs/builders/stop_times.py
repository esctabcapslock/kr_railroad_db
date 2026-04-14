"""stop_times.txt builder — rail only.

Joins 10 input timetable CSVs with station_mapping → trip → route_stop
to produce GTFS stop_times rows with real departure/arrival times.

Day types in source: DAY / SAT / END
  → GTFS service_id: DAY / SAT / HOL
"""
from __future__ import annotations
import pandas as pd
from pathlib import Path

# Map input filename → source_file key used in station_mapping / trip.csv
INPUT_SOURCE_MAP: dict[str, str] = {
    "korail_timetable.csv":              "korail",
    "smrt_timetable_20260212.csv":       "smrt",
    "GTX-A.csv":                         "gtx_a",
    "신분당선.csv":                        "신분당선",
    "인천국제공항철도.csv":                 "인천국제공항철도",
    "용인경전철.csv":                       "용인경전철",
    "대전교통공사_20240930_변환.csv":       "대전교통공사",
    "부산-김해경전철_20220516_변환.csv":   "부산김해경전철",
    "부산교통공사_20220831_변환.csv":       "부산교통공사",
    "대구교통공사_20251231_변환.csv":       "대구교통공사",
    '신림선.csv':     'smrt',
    '우이신설선.csv':     'smrt',
    '의정부경전철.csv':     '의정부경전철',
    '인천1호선.csv':     '인천교통공사',
    '인천2호선.csv':     '인천교통공사',
    '인천2호선.csv':     '인천교통공사',
    '광주1호선.csv':     '광주교통공사',
    '김포골드.csv':     '김포 골드라인',
}

DAY_TYPE_MAP = {"DAY": "DAY", "SAT": "SAT", "END": "HOL"}


def _time_to_sec(t: str) -> int | None:
    """Parse 'HH:MM:SS' → seconds since midnight, or None if blank."""
    t = str(t).strip()
    if not t or t in ("nan", "00:00:00"):
        return None
    parts = t.split(":")
    if len(parts) != 3:
        return None
    try:
        h, m, s = int(parts[0]), int(parts[1]), int(float(parts[2]))
        return h * 3600 + m * 60 + s
    except ValueError:
        return None


def _sec_to_gtfs(sec: int) -> str:
    """Convert seconds-since-midnight → GTFS HH:MM:SS (HH can be ≥ 24)."""
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def _fix_midnight_wrap_combined(arrs: list[int | None], deps: list[int | None]) -> tuple[list[int | None], list[int | None]]:
    """
    Ensure times are monotonically increasing across BOTH arrivals and departures.
    Overnight trips get +86400. Handles cases where only arr or dep exists.
    """
    out_arr: list[int | None] = []
    out_dep: list[int | None] = []
    offset = 0
    prev: int | None = None

    for a, d in zip(arrs, deps):
        # Process arrival
        if a is not None:
            adj_a = a + offset
            if prev is not None and adj_a < prev - 120:  # allow 2 min slack
                offset += 86400
                adj_a = a + offset
            out_arr.append(adj_a)
            prev = adj_a
        else:
            out_arr.append(None)
        
        # Process departure
        if d is not None:
            adj_d = d + offset
            if prev is not None and adj_d < prev - 120:  # allow 2 min slack
                offset += 86400
                adj_d = d + offset
            out_dep.append(adj_d)
            prev = adj_d
        else:
            out_dep.append(None)
            
    return out_arr, out_dep


def build(
    timetable_dir: Path,           # 05_timetable/input/
    station_mapping: pd.DataFrame, # 05_timetable/data/station_mapping.csv
    trip_df: pd.DataFrame,         # 05_timetable/data/trip.csv
    route_stop: pd.DataFrame,      # 05_timetable/data/route_stop.csv
    out: Path,
) -> None:
    # Precompute lookup tables
    # (source_file, 호선, 역사명) → station_uid
    st_map: dict[tuple[str, str, str], str] = {}
    for _, r in station_mapping.iterrows():
        key = (str(r["source_file"]), str(r["호선"]), str(r["역사명"]))
        st_map[key] = str(r["station_uid"])

    # (source_file, 호선, 열차코드, service_id) → route_uid / canonical trip_id
    # Some sources prefix codes: trip.csv stores "{호선}_{raw_code}" but
    # input files store just the raw code. Build lookup for both.
    trip_key_to_route: dict[tuple[str, str, str, str], str] = {}
    trip_key_to_trip_id: dict[tuple[str, str, str, str], str] = {}
    for _, r in trip_df.iterrows():
        src  = str(r["source_file"])
        line = str(r["호선"])
        code = str(r["열차코드"])
        day  = DAY_TYPE_MAP.get(str(r["주중주말"]), str(r["주중주말"]))
        route_uid = str(r["route_uid"])
        canonical_trip_id = f"{src}__{code}__{day}"
        # Exact key
        trip_key_to_route[(src, line, code, day)] = route_uid
        trip_key_to_trip_id[(src, line, code, day)] = canonical_trip_id
        # Also try stripping "{호선}_" prefix so raw input codes match
        prefix = line + "_"
        if code.startswith(prefix):
            raw_code = code[len(prefix):]
            trip_key_to_route[(src, line, raw_code, day)] = route_uid
            trip_key_to_trip_id[(src, line, raw_code, day)] = canonical_trip_id

    # (route_uid, station_uid) → stop_order
    rs_order: dict[tuple[str, str], int] = {}
    for _, r in route_stop.iterrows():
        k = (str(r["route_uid"]), str(r["station_uid"]))
        # Only keep the first occurrence so circular loop terminals sort together initially
        if k not in rs_order: 
            rs_order[k] = int(r["stop_order"])

    all_rows: list[dict] = []
    skipped = 0
    total_trips = 0

    for fname, source_key in INPUT_SOURCE_MAP.items():
        fpath = timetable_dir / fname
        if not fpath.exists():
            print(f"    [skip] {fname} not found")
            continue

        try:
            raw = pd.read_csv(fpath, dtype=str, encoding="utf-8-sig")
        except Exception as e:
            print(f"    [skip] {fname}: {e}")
            continue

        # Normalise column names (some files lack 고유번호 / 역사코드)
        raw.columns = [c.strip() for c in raw.columns]

        needed = {"호선", "역사명", "주중주말", "열차코드", "열차도착시간", "열차출발시간"}
        if not needed.issubset(set(raw.columns)):
            print(f"    [skip] {fname}: missing columns {needed - set(raw.columns)}")
            continue

        raw = raw.fillna("")

        # Group by (호선, 열차코드, 주중주말) → one trip
        grouped = raw.groupby(["호선", "열차코드", "주중주말"], sort=False)

        for (호선, code, day_raw), grp in grouped:
            day = DAY_TYPE_MAP.get(day_raw, day_raw)
            trip_key = (source_key, 호선, code, day)
            route_uid = trip_key_to_route.get(trip_key)
            if route_uid is None:
                skipped += 1
                continue

            trip_id = trip_key_to_trip_id.get(trip_key, f"{source_key}__{code}__{day}")

            # Resolve station_uid for each row
            secs_arr: list[int | None] = []
            secs_dep: list[int | None] = []
            station_uids: list[str | None] = []

            for _, row in grp.iterrows():
                st_key = (source_key, 호선, str(row["역사명"]))
                uid = st_map.get(st_key)
                station_uids.append(uid)
                secs_arr.append(_time_to_sec(row["열차도착시간"]))
                secs_dep.append(_time_to_sec(row["열차출발시간"]))

            # Use departure if available, else arrival for sequencing
            stop_secs = [d if d is not None else a for d, a in zip(secs_dep, secs_arr)]
            # Filter out rows with no time and no station_uid
            valid = [(u, a, d, ss) for u, a, d, ss in
                     zip(station_uids, secs_arr, secs_dep, stop_secs)
                     if u is not None and ss is not None]
            if len(valid) < 2:
                skipped += 1
                continue

            # Sort by route_stop order first (primary), then stop_sec (tiebreak).
            # This ensures unsorted timetables are correctly ordered spatially.
            # Do NOT use raw stop_sec as primary: overnight trains have early-morning
            # arrival times (00:32) that sort before departure times (22:08),
            # causing the midnight-wrap fix to fail.
            valid.sort(key=lambda x: (
                rs_order.get((route_uid, x[0]), 999),
                x[3],
            ))
            # Circular line fix: if a stop appears twice (e.g. 성수 on 2호선, terminal
            # of the loop), the second occurrence ends up between position 1 and 2 in
            # the sorted list, making _fix_midnight_wrap add +86400 to all subsequent
            # arrival times.  Move every duplicate-uid occurrence to the end so the
            # trip stays monotonically increasing.
            seen_uids: set[str] = set()
            main_stops: list = []
            deferred_dups: list = []
            for item in valid:
                if item[0] not in seen_uids:
                    seen_uids.add(item[0])
                    main_stops.append(item)
                else:
                    deferred_dups.append(item)
            valid = main_stops + deferred_dups

            uids_sorted  = [v[0] for v in valid]
            arrs_sorted  = [v[1] for v in valid]
            deps_sorted  = [v[2] for v in valid]

            # Fix midnight wrap considering BOTH arrivals and departures in one timeline
            # This correctly handles origin stations (only dep) and destinations (only arr)
            fixed_arrs, fixed_deps = _fix_midnight_wrap_combined(arrs_sorted, deps_sorted)

            seq = 1
            total_trips += 1
            for uid, arr, dep in zip(uids_sorted, fixed_arrs, fixed_deps):
                arr_str = _sec_to_gtfs(arr) if arr is not None else ""
                dep_str = _sec_to_gtfs(dep) if dep is not None else ""
                
                # Missing departure gets arrival time, missing arrival gets departure time
                if not arr_str:
                    arr_str = dep_str
                if not dep_str:
                    dep_str = arr_str
                    
                all_rows.append({
                    "trip_id":         trip_id,
                    "arrival_time":    arr_str,
                    "departure_time":  dep_str,
                    "stop_id":         uid,
                    "stop_sequence":   seq,
                })
                seq += 1

    df = pd.DataFrame(all_rows)
    df.to_csv(out / "stop_times.txt", index=False)
    print(f"  stop_times.txt: {len(df):,} rows from {total_trips:,} trips ({skipped} unmatched)")
