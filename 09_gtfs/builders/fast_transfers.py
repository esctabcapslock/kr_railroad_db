"""x_fast_transfers.txt builder (non-standard GTFS extension).

Parses 08_etcdata/fast_transfer.jsonl and generates a CSV that maps
station + direction → optimal boarding car and door number.

Format:
  stop_id, from_line_hint, to_line_hint, car_number, door_number

'from_line_hint' and 'to_line_hint' are human-readable strings
(e.g., "1호선 (연천 방면)", "의정부 경전철") useful for display.
'car_number' and 'door_number' are integers (1-indexed).
A value of 0 means not specified.

See EXTENSIONS.md for more details.
"""
from __future__ import annotations
import json
import re
import pandas as pd
from pathlib import Path


def _parse_car_door(s: str) -> tuple[int, int]:
    """Parse '5-3' → (car=5, door=3). Returns (0,0) on failure."""
    s = s.strip()
    m = re.match(r"(\d+)-(\d+)", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    # Some entries: "1-3 8-1[2]" — take the first pair
    m = re.search(r"(\d+)-(\d+)", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    return 0, 0


def _parse_line_direction(s: str) -> tuple[str, str]:
    """Parse '1호선 (연천 방면) → 의정부 경전철' → (from, to)."""
    s = s.replace("\n", " ").strip()
    if "→" in s:
        parts = s.split("→", 1)
        return parts[0].strip(), parts[1].strip()
    return s, ""


def build(
    fast_transfer_path: Path,
    station_mapping: pd.DataFrame,
    out: Path,
) -> None:
    if not fast_transfer_path.exists():
        print("  x_fast_transfers.txt: source not found, skipping")
        return

    # Build station name → station_uid (use first match)
    name_to_uid: dict[str, str] = {}
    for _, r in station_mapping.iterrows():
        name = str(r["역사명"])
        uid  = str(r["station_uid"])
        # Many names look like "회룡" — raw fast_transfer uses "회룡역"
        name_to_uid[name] = uid
        # Also index without 역 suffix
        if name.endswith("역"):
            name_to_uid[name[:-1]] = uid

    rows: list[dict] = []
    unmatched_stations: set[str] = set()

    with open(fast_transfer_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            raw_name = str(obj.get("stationName", "")).strip()
            # Strip 역 suffix for lookup
            lookup_name = raw_name[:-1] if raw_name.endswith("역") else raw_name
            stop_id = name_to_uid.get(raw_name) or name_to_uid.get(lookup_name)
            if stop_id is None:
                unmatched_stations.add(raw_name)
                stop_id = ""  # still emit row with empty stop_id

            for entry in obj.get("table", []):
                if len(entry) < 2:
                    continue
                from_line, to_line = _parse_line_direction(str(entry[0]))
                car, door = _parse_car_door(str(entry[1]))
                rows.append({
                    "stop_id":        stop_id,
                    "station_name":   raw_name,
                    "from_line_hint": from_line,
                    "to_line_hint":   to_line,
                    "car_number":     car,
                    "door_number":    door,
                })

    df = pd.DataFrame(rows)
    df.to_csv(out / "x_fast_transfers.txt", index=False)
    if unmatched_stations:
        print(f"    unmatched fast-transfer stations ({len(unmatched_stations)}): "
              f"{', '.join(sorted(unmatched_stations)[:5])}...")
    print(f"  x_fast_transfers.txt: {len(df)} entries from {len(set(r['station_name'] for r in rows))} stations")
