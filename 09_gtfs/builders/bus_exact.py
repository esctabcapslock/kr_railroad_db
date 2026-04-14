"""bus_exact.py — 정확한 시간표 기반 버스 trip/stop_times 빌더.

bus_stop_times.csv에 데이터가 있는 노선(천안·아산·춘천 등)을 처리한다.
- 전 정류장 시각이 있는 경우(춘천): 그대로 사용
- 첫 정류장만 있는 경우(천안·아산): travel_time_sec 누적으로 나머지 추산

반환: exact_route_uids (set[str]) — frequencies.py에서 이 노선들은 skip
"""
from __future__ import annotations
import pandas as pd
from pathlib import Path

DAY_TYPE_MAP = {"weekday": "DAY", "sat": "SAT", "hol": "HOL"}


def _time_str_to_sec(s: str) -> int | None:
    s = str(s).strip()
    if not s or s.lower() == "nan":
        return None
    parts = s.split(":")
    if len(parts) < 2:
        return None
    try:
        h, m = int(parts[0]), int(parts[1])
        return h * 3600 + m * 60
    except ValueError:
        return None


def _sec_to_gtfs(sec: int) -> str:
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def build(
    bus_stop_times: pd.DataFrame,   # bus_stop_times.csv
    bus_route_stop: pd.DataFrame,   # bus_route_stop.csv
    bus_route: pd.DataFrame,        # bus_route.csv
    out: Path,
) -> set[str]:
    """trips.txt / stop_times.txt에 exact bus 데이터를 append하고 exact_route_uids 반환."""

    exact_route_uids: set[str] = set(bus_stop_times["route_uid"].unique())
    if not exact_route_uids:
        print("  bus_exact: no routes with stop_times data")
        return exact_route_uids

    # ── route 메타 (행선지, 노선번호) ─────────────────────────────────
    route_meta: dict[str, dict] = {}
    for _, r in bus_route.iterrows():
        uid = str(r["route_uid"])
        route_meta[uid] = {
            "destination": str(r.get("destination", "")),
            "route_no":    str(r.get("route_no", "")),
        }

    # ── bus_route_stop: route_uid → sorted [(stop_order, stop_uid, travel_time_sec)] ──
    rs_by_route: dict[str, list[tuple[int, str, int]]] = {}
    for _, row in bus_route_stop.iterrows():
        rid = str(row["route_uid"])
        if rid not in exact_route_uids:
            continue
        try:
            order = int(row["stop_order"])
        except (ValueError, TypeError):
            continue
        t_sec = int(float(row.get("travel_time_sec") or 0))
        rs_by_route.setdefault(rid, []).append((order, str(row["stop_uid"]), t_sec))
    for rid in rs_by_route:
        rs_by_route[rid].sort(key=lambda x: x[0])

    # ── bus_stop_times 그룹화: (route_uid, day_type, run_seq) → {stop_order: dep_sec} ──
    st_grouped: dict[tuple[str, str, int], dict[int, int]] = {}
    for _, row in bus_stop_times.iterrows():
        rid = str(row["route_uid"])
        dt  = str(row["day_type"])
        try:
            seq = int(row["run_seq"])
            order = int(row["stop_order"])
        except (ValueError, TypeError):
            continue
        dep_sec = _time_str_to_sec(str(row["departure_time"]))
        if dep_sec is None:
            continue
        st_grouped.setdefault((rid, dt, seq), {})[order] = dep_sec

    trip_rows: list[dict] = []
    st_rows:   list[dict] = []

    for (rid, day_type, run_seq), order_to_sec in sorted(st_grouped.items()):
        service_id = DAY_TYPE_MAP.get(day_type, day_type.upper())
        trip_id    = f"{rid}__exact__{day_type}__{run_seq:04d}"
        meta       = route_meta.get(rid, {})

        trip_rows.append({
            "route_id":        rid,
            "service_id":      service_id,
            "trip_id":         trip_id,
            "trip_headsign":   meta.get("destination", ""),
            "direction_id":    0,
            "block_id":        "",
            "trip_service_type": "",
        })

        route_stops = rs_by_route.get(rid, [])
        has_full_times = any(o > 1 for o in order_to_sec)

        if has_full_times:
            # 춘천 방식: stop_times에 모든 정류장 시각 있음
            for seq_idx, (order, stop_uid, _) in enumerate(route_stops, start=1):
                dep_sec = order_to_sec.get(order)
                if dep_sec is None:
                    continue
                # 자정 넘김 보정: 이전 정류장보다 2분 이상 이른 경우 +24h
                if st_rows and st_rows[-1]["trip_id"] == trip_id:
                    prev_sec = _time_str_to_sec(st_rows[-1]["departure_time"])
                    if prev_sec is not None and dep_sec < prev_sec - 120:
                        dep_sec += 86400
                st_rows.append({
                    "trip_id":        trip_id,
                    "arrival_time":   _sec_to_gtfs(dep_sec),
                    "departure_time": _sec_to_gtfs(dep_sec),
                    "stop_id":        stop_uid,
                    "stop_sequence":  seq_idx,
                })
        else:
            # 천안/아산 방식: stop_order=1 시각만 있음 → travel_time_sec 누적
            start_sec = order_to_sec.get(1)
            if start_sec is None or not route_stops:
                continue
            cum_sec = start_sec
            for seq_idx, (order, stop_uid, travel_sec) in enumerate(route_stops, start=1):
                if seq_idx > 1:
                    cum_sec += travel_sec if travel_sec > 0 else 60
                st_rows.append({
                    "trip_id":        trip_id,
                    "arrival_time":   _sec_to_gtfs(cum_sec),
                    "departure_time": _sec_to_gtfs(cum_sec),
                    "stop_id":        stop_uid,
                    "stop_sequence":  seq_idx,
                })

    # ── trips.txt append ───────────────────────────────────────────────
    trips_path = out / "trips.txt"
    trip_df = pd.DataFrame(trip_rows)
    if trips_path.exists():
        existing = pd.read_csv(trips_path, dtype=str)
        combined = pd.concat([existing, trip_df.astype(str)], ignore_index=True)
        combined.to_csv(trips_path, index=False)
    else:
        trip_df.to_csv(trips_path, index=False)

    # ── stop_times.txt append ──────────────────────────────────────────
    st_path = out / "stop_times.txt"
    st_df = pd.DataFrame(st_rows)
    if st_path.exists():
        existing = pd.read_csv(st_path, dtype=str)
        combined = pd.concat([existing, st_df.astype(str)], ignore_index=True)
        combined.to_csv(st_path, index=False)
    else:
        st_df.to_csv(st_path, index=False)

    print(f"  bus_exact: {len(exact_route_uids)} routes, "
          f"{len(trip_rows)} trips, {len(st_rows)} stop_times rows")
    return exact_route_uids
