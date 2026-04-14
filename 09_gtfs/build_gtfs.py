#!/usr/bin/env python3
"""
build_gtfs.py — GTFS data generator for Korean nationwide public transit.

Usage:
    uv run python3 09_gtfs/build_gtfs.py

Output: 09_gtfs/out/*.txt
"""
import sys
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).parent.parent
TIMETABLE_INPUT = ROOT / "05_timetable" / "input"
TIMETABLE_DATA  = ROOT / "05_timetable" / "data"
KORAIL_STOP     = ROOT / "03_unique_id"  / "data" / "stop_korail_unique.csv"
METRO_STOP      = ROOT / "03_unique_id"  / "data" / "stop_metro_unique.csv"
BUS_ROUTE       = ROOT / "07_busraw"     / "out"  / "bus_route.csv"
BUS_STOP        = ROOT / "07_busraw"     / "out"  / "bus_stop.csv"
BUS_RS          = ROOT / "07_busraw"     / "out"  / "bus_route_stop.csv"
BUS_STOP_TIMES  = ROOT / "07_busraw"     / "out"  / "bus_stop_times.csv"
FARE_LINE       = ROOT / "06_fare"       / "out"  / "fare_line.csv"
FARE_TARIFF     = ROOT / "06_fare"       / "out"  / "fare_tariff.csv"
FAST_XFER       = ROOT / "08_etcdata"    / "fast_transfer.jsonl"
STATION_GROUP   = ROOT / "03_unique_id"  / "data" / "station_group.csv"
OUT             = Path(__file__).parent  / "out"

sys.path.insert(0, str(Path(__file__).parent))

from builders import (
    agency, stops, routes, calendar,
    trips, stop_times, frequencies, transfers, fares, fast_transfers,
    bus_exact,
)


def _load(path: Path, **kwargs) -> pd.DataFrame:
    print(f"  loading {path.relative_to(ROOT)} ...", end=" ", flush=True)
    df = pd.read_csv(path, dtype=str, encoding="utf-8-sig", **kwargs)
    print(f"{len(df):,} rows")
    return df


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)

    print("\n=== Loading source data ===")
    stop_korail    = _load(KORAIL_STOP)
    stop_metro     = _load(METRO_STOP)
    bus_route_df   = _load(BUS_ROUTE)
    bus_stop_df    = _load(BUS_STOP)
    bus_rs_df      = _load(BUS_RS)
    bus_st_df      = _load(BUS_STOP_TIMES)
    fare_line_df   = _load(FARE_LINE)
    fare_tariff_df = _load(FARE_TARIFF)
    route_df       = _load(TIMETABLE_DATA / "route.csv")
    trip_df        = _load(TIMETABLE_DATA / "trip.csv")
    route_stop_df  = _load(TIMETABLE_DATA / "route_stop.csv")
    st_mapping_df  = _load(TIMETABLE_DATA / "station_mapping.csv")
    block_xfer_df  = _load(TIMETABLE_DATA / "block_transfer.csv")

    print("\n=== Building GTFS files ===")

    agency.build(OUT)

    stops.build(stop_korail, stop_metro, bus_stop_df, STATION_GROUP, OUT)

    routes.build(route_df, fare_line_df, bus_route_df, OUT)

    calendar.build(OUT)

    # trips.txt (rail) + block_id mapping
    trip_id_to_block = trips.build(trip_df, route_df, block_xfer_df, OUT)

    # stop_times.txt (rail)
    stop_times.build(TIMETABLE_INPUT, st_mapping_df, trip_df, route_stop_df, OUT)

    # exact bus trips (천안·아산·춘천 등 stop_times 보유 노선)
    exact_route_uids = bus_exact.build(bus_st_df, bus_rs_df, bus_route_df, OUT)

    # frequencies.txt + bus trip rows → append to trips.txt (exact 처리 노선 제외)
    bus_trips_df = frequencies.build(bus_route_df, bus_rs_df, OUT, exact_route_uids=exact_route_uids)

    # Append bus trips to trips.txt
    if len(bus_trips_df) > 0:
        existing = pd.read_csv(OUT / "trips.txt", dtype=str)
        combined = pd.concat([existing, bus_trips_df.astype(str)], ignore_index=True)
        combined.to_csv(OUT / "trips.txt", index=False)
        print(f"  trips.txt: +{len(bus_trips_df)} bus trips → {len(combined)} total")

    transfers.build(stop_korail, stop_metro, st_mapping_df, block_xfer_df, STATION_GROUP, OUT, bus_stop=bus_stop_df)

    fares.build(fare_tariff_df, fare_line_df, route_df, OUT)

    fast_transfers.build(FAST_XFER, st_mapping_df, OUT)

    print("\n=== Done ===")
    for f in sorted(OUT.iterdir()):
        size_kb = f.stat().st_size // 1024
        print(f"  {f.name:<30} {size_kb:>7} KB")


if __name__ == "__main__":
    main()
