"""trips.txt builder — one trip per (source_file, 열차코드, day_type).

Also assigns block_id from block_transfer.csv using union-find,
so that consecutively connected trains share the same block_id.
"""
import pandas as pd
from pathlib import Path

# Map raw day-type strings → GTFS service_id
DAY_TYPE_MAP = {"DAY": "DAY", "SAT": "SAT", "END": "HOL"}


# ---------- union-find -------------------------------------------------
class _UF:
    def __init__(self) -> None:
        self._p: dict[str, str] = {}

    def find(self, x: str) -> str:
        self._p.setdefault(x, x)
        while self._p[x] != x:
            self._p[x] = self._p[self._p[x]]
            x = self._p[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self._p[ra] = rb


def _make_trip_id(source: str, code: str, day: str) -> str:
    return f"{source}__{code}__{day}"


def build(
    trip_df: pd.DataFrame,         # 05_timetable/data/trip.csv
    route_df: pd.DataFrame,        # 05_timetable/data/route.csv
    block_transfer: pd.DataFrame,  # 05_timetable/data/block_transfer.csv
    out: Path,
) -> dict[str, str]:
    """Returns trip_id → block_id mapping (also used by stop_times builder)."""

    # Build route_uid → direction_id, headsign, and service_type
    dir_map: dict[str, int] = {}
    headsign_map: dict[str, str] = {}
    service_map: dict[str, str] = {}  # [수정됨] 정규식 대신 route_df의 서비스종류를 직접 매핑
    
    for _, r in route_df.iterrows():
        uid = r["route_uid"]
        dir_map[uid] = 0 if str(r.get("방향", "UP")).upper() == "UP" else 1
        headsign_map[uid] = str(r.get("도착역", ""))
        service_map[uid] = str(r.get("서비스종류", ""))  # route.csv에서 바로 가져옴

    # --- Build block_id using union-find ---
    uf = _UF()
    for _, bt in block_transfer.iterrows():
        src      = str(bt["source_file"])
        day_raw  = str(bt["주중주말"])
        day      = DAY_TYPE_MAP.get(day_raw, day_raw)
        arr_code = str(bt["arriving_trip"])
        dep_code = str(bt["departing_trip"])
        tid_a = _make_trip_id(src, arr_code, day)
        tid_b = _make_trip_id(src, dep_code, day)
        uf.union(tid_a, tid_b)

    # Root → canonical block label (sequential integers)
    root_to_block: dict[str, str] = {}
    block_counter = 1

    def _block_id(trip_id: str) -> str:
        nonlocal block_counter
        root = uf.find(trip_id)
        if root not in root_to_block:
            root_to_block[root] = f"BLK{block_counter:05d}"
            block_counter += 1
        return root_to_block[root]

    # --- Build trips rows ---
    rows = []
    trip_id_to_block: dict[str, str] = {}

    for _, r in trip_df.iterrows():
        src      = str(r["source_file"])
        code     = str(r["열차코드"])
        day_raw  = str(r["주중주말"])
        day      = DAY_TYPE_MAP.get(day_raw, day_raw)
        route_uid = str(r["route_uid"])
        trip_id  = _make_trip_id(src, code, day)
        blk      = _block_id(trip_id)

        trip_id_to_block[trip_id] = blk

        rows.append({
            "route_id":    route_uid,
            "service_id":  day,
            "trip_id":     trip_id,
            "trip_headsign": headsign_map.get(route_uid, ""),
            "direction_id":  dir_map.get(route_uid, 0),
            "block_id":    blk,
            "trip_service_type": service_map.get(route_uid, ""),  # [수정됨] 매핑 딕셔너리 사용
        })

    df = pd.DataFrame(rows).drop_duplicates(subset=["trip_id"])
    df.to_csv(out / "trips.txt", index=False)

    # Count real blocks (chains of ≥2)
    root_counts: dict[str, int] = {}
    for tid in trip_id_to_block:
        r = uf.find(tid)
        root_counts[r] = root_counts.get(r, 0) + 1
    chain_blocks = sum(1 for c in root_counts.values() if c >= 2)

    print(f"  trips.txt: {len(df)} rail trips, {chain_blocks} block-transfer chains")
    return trip_id_to_block
