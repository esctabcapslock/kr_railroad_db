"""Load GTFS files from 09_gtfs/out/ into in-memory data structures for RAPTOR."""
from __future__ import annotations
import csv
from collections import defaultdict
from pathlib import Path
from typing import Optional

from models import Stop, StopTime, FrequencySpec, Transfer


class TransitData:
    """All GTFS data needed for RAPTOR routing."""

    def __init__(self) -> None:
        self.stops: dict[str, Stop] = {}
        # route_id → ordered list of stop_ids
        self.route_stops: dict[str, list[str]] = {}
        # stop_id → list of route_ids serving it
        self.routes_by_stop: dict[str, list[str]] = defaultdict(list)
        # trip_id → sorted list of StopTime
        self.stop_times: dict[str, list[StopTime]] = {}
        # route_id → list of trip_ids (sorted by first departure)
        self.trips_by_route: dict[str, list[str]] = defaultdict(list)
        # trip_id → route_id
        self.trip_route: dict[str, str] = {}
        # trip_id → service_id (DAY/SAT/HOL)
        self.trip_service: dict[str, str] = {}
        # trip_id → block_id
        self.block_map: dict[str, str] = {}
        # block_id → sorted list of trip_ids (by their first stop departure)
        self.block_trips: dict[str, list[str]] = defaultdict(list)
        # trip_id → list of FrequencySpec
        self.frequencies: dict[str, list[FrequencySpec]] = defaultdict(list)
        # stop_id → list of Transfer (footpaths and block transfers)
        self.transfers: dict[str, list[Transfer]] = defaultdict(list)
        # trip_id → line_uid (from routes.txt extended field)
        self.trip_line_uid: dict[str, str] = {}
        # trip_id → route description (service_type: 급행전철, 고속열차, …)
        self.trip_desc: dict[str, str] = {}
        # trip_id → intercity service type ("KTX", "무궁화", "ITX-새마을", …); "" for rail metro/bus
        self.trip_service_type: dict[str, str] = {}
        # trip_id → headsign (destination display name, e.g. "부산", "왕십리")
        self.trip_headsign: dict[str, str] = {}
        # route_id → route_short_name (for stop search display)
        self.route_name: dict[str, str] = {}
        # route_id → route_color hex (e.g. "f72f08"); empty string if not set
        self.route_color: dict[str, str] = {}
        # route_id → GTFS route_type (1=metro, 2=rail, 3=bus, 12=LRT, 700+=express bus)
        self.route_type: dict[str, int] = {}
        # stop_name → list of stop_ids (for name-based search)
        self.stops_by_name: dict[str, list[str]] = defaultdict(list)
        # stop_id → station_group_uid (SG_xxx)  — only for grouped stops
        self.stop_group: dict[str, str] = {}
        # station_group_uid → group display name
        self.group_name: dict[str, str] = {}


def load(gtfs_dir: Path) -> TransitData:
    td = TransitData()
    d = gtfs_dir

    print("Loading GTFS...", end=" ", flush=True)

    # --- stops.txt ---
    with open(d / "stops.txt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                lat = float(r["stop_lat"]) if r["stop_lat"] else 0.0
                lon = float(r["stop_lon"]) if r["stop_lon"] else 0.0
            except ValueError:
                lat = lon = 0.0
            loc_type = int(r.get("location_type") or 0)
            parent = r.get("parent_station", "")
            td.stops[r["stop_id"]] = Stop(
                stop_id=r["stop_id"],
                name=r["stop_name"],
                lat=lat,
                lon=lon,
                location_type=loc_type,
                parent_station=parent,
            )
            # Group parent nodes (location_type=1, stop_id starts with SG_)
            if r["stop_id"].startswith("SG_") and loc_type == 1:
                td.group_name[r["stop_id"]] = r["stop_name"]
            # Individual stop → record its group
            if parent and parent.startswith("SG_"):
                td.stop_group[r["stop_id"]] = parent

    # --- routes.txt ---
    route_line_uid: dict[str, str] = {}
    route_desc: dict[str, str] = {}
    with open(d / "routes.txt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rid = r["route_id"]
            route_line_uid[rid] = r.get("line_uid", "")
            route_desc[rid] = r.get("route_desc", "")
            td.route_name[rid] = r.get("route_short_name", "") or r.get("route_long_name", "")
            td.route_color[rid] = r.get("route_color", "")
            try:
                td.route_type[rid] = int(r.get("route_type") or 3)
            except ValueError:
                td.route_type[rid] = 3

    # --- trips.txt ---
    with open(d / "trips.txt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            tid  = r["trip_id"]
            rid  = r["route_id"]
            sid  = r["service_id"]
            blk  = r.get("block_id", "")
            td.trip_route[tid]    = rid
            td.trip_service[tid]  = sid
            td.trips_by_route[rid].append(tid)
            td.trip_line_uid[tid] = route_line_uid.get(rid, "")
            td.trip_desc[tid]         = route_desc.get(rid, "")
            td.trip_headsign[tid]     = r.get("trip_headsign", "")
            td.trip_service_type[tid] = r.get("trip_service_type", "")
            if blk:
                td.block_map[tid] = blk
                td.block_trips[blk].append(tid)

    # --- stop_times.txt ---
    raw_st: dict[str, list[StopTime]] = defaultdict(list)
    with open(d / "stop_times.txt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            tid = r["trip_id"]
            raw_st[tid].append(StopTime(
                trip_id=tid,
                stop_id=r["stop_id"],
                arrival_sec=_parse_gtfs_time(r["arrival_time"]),
                departure_sec=_parse_gtfs_time(r["departure_time"]),
            ))

    for tid, rows in raw_st.items():
        rows.sort(key=lambda x: x.departure_sec)
        td.stop_times[tid] = rows

    # Build route_stops from stop_times (ordered by sequence)
    # We'll deduplicate: route canonical stop list = first trip's stop sequence
    route_seen: set[str] = set()
    for rid, tids in td.trips_by_route.items():
        if not tids:
            continue
        # Use timetable trip for stop order (skip frequency-only trips)
        for tid in tids:
            if tid in td.stop_times:
                stop_seq = [st.stop_id for st in td.stop_times[tid]]
                td.route_stops[rid] = stop_seq
                break

    # Build routes_by_stop
    for rid, stop_seq in td.route_stops.items():
        for stop_id in stop_seq:
            if rid not in td.routes_by_stop[stop_id]:
                td.routes_by_stop[stop_id].append(rid)

    # Sort trips_by_route by first departure
    def _first_dep(tid: str) -> int:
        sts = td.stop_times.get(tid, [])
        return sts[0].departure_sec if sts else 999999

    for rid in td.trips_by_route:
        td.trips_by_route[rid].sort(key=_first_dep)

    # --- frequencies.txt ---
    if (d / "frequencies.txt").exists():
        with open(d / "frequencies.txt", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                tid = r["trip_id"]
                td.frequencies[tid].append(FrequencySpec(
                    trip_id=tid,
                    start_sec=_parse_gtfs_time(r["start_time"]),
                    end_sec=_parse_gtfs_time(r["end_time"]),
                    headway_sec=int(r["headway_secs"]),
                ))

    # --- transfers.txt ---
    if (d / "transfers.txt").exists():
        with open(d / "transfers.txt", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                ttype = int(r.get("transfer_type") or 0)
                if ttype == 3:   # impossible transfer — skip
                    continue
                min_t = int(r.get("min_transfer_time") or 0)
                td.transfers[r["from_stop_id"]].append(Transfer(
                    from_stop_id=r["from_stop_id"],
                    to_stop_id=r["to_stop_id"],
                    transfer_type=ttype,
                    min_transfer_time=min_t,
                    from_trip_id=r.get("from_trip_id", ""),
                    to_trip_id=r.get("to_trip_id", ""),
                    distance_m=float(r.get("distance_m") or 0),
                ))

    # Build stops_by_name index
    for stop_id, stop in td.stops.items():
        td.stops_by_name[stop.name].append(stop_id)

    n_stops = len(td.stops)
    n_routes = len(td.route_stops)
    n_trips = len(td.stop_times)
    n_freq = sum(len(v) for v in td.frequencies.values())
    print(f"done. {n_stops:,} stops, {n_routes:,} routes, "
          f"{n_trips:,} timetable trips, {n_freq:,} frequency entries")
    return td


def _parse_gtfs_time(s: str) -> int:
    """Parse GTFS HH:MM:SS (HH can be ≥ 24) → seconds since midnight."""
    s = str(s).strip()
    if not s:
        return 0
    parts = s.split(":")
    try:
        h, m = int(parts[0]), int(parts[1])
        sec = int(float(parts[2])) if len(parts) > 2 else 0
        return h * 3600 + m * 60 + sec
    except (ValueError, IndexError):
        return 0
