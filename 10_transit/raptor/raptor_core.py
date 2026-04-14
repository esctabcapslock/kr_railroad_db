"""
RAPTOR (Round-Based Public Transit Routing Algorithm) implementation.

Reference: Delling et al., "Round-Based Public Transit Routing" (2012).

Supports:
  - Timetable-based trips (stop_times.txt)
  - Frequency-based trips (frequencies.txt — bus)
  - Block transfers (연결운행: in-seat continuation via block_id)
  - Station footpath transfers (co-located stops)
"""
from __future__ import annotations
import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Optional

from raptor.frequency import next_departure_sec

INFINITY = 10 ** 9

DEFAULT_WALK_SPEED_MPS = 1.2   # m/s (기본 도보 속도)
WALK_OVERHEAD_SEC      = 60    # fixed per walk transfer
SPATIAL_CELL_DEG       = 0.004 # grid cell size ≈ 444 m (lat) × 356 m (lon)
DEFAULT_BUS_DWELL_SEC  = 30    # 시내버스 정류장당 정차 시간


@dataclass
class Label:
    """Earliest arrival label at a stop after k trips."""
    arrival_sec: int = INFINITY
    trip_id: Optional[str] = None
    board_stop_id: Optional[str] = None
    prev_stop_id: Optional[str] = None   # where we came from (via transfer or alighting)
    is_transfer: bool = False


class Raptor:
    """Stateful RAPTOR runner bound to a TransitData instance."""

    def __init__(self, td) -> None:
        self.td = td
        # Cache: trip_id → {stop_id: index_in_stop_times}
        self._stop_idx_cache: dict[str, dict[str, int]] = {}
        # Spatial index for proximity walking: grid_cell → [stop_id, ...]
        self._stop_grid: dict[tuple, list[str]] = defaultdict(list)
        self._stop_coords: dict[str, tuple[float, float]] = {}
        for stop_id, stop in td.stops.items():
            if stop.lat and stop.lon:
                self._stop_coords[stop_id] = (stop.lat, stop.lon)
                cell = (int(stop.lat / SPATIAL_CELL_DEG),
                        int(stop.lon / SPATIAL_CELL_DEG))
                self._stop_grid[cell].append(stop_id)

    def _stop_index(self, trip_id: str) -> dict[str, int]:
        if trip_id not in self._stop_idx_cache:
            sts = self.td.stop_times.get(trip_id, [])
            d: dict[str, int] = {}
            for i, st in enumerate(sts):
                if st.stop_id not in d:   # keep first occurrence (circular line fix)
                    d[st.stop_id] = i
            self._stop_idx_cache[trip_id] = d
        return self._stop_idx_cache[trip_id]

    def run(
        self,
        source_stop_id: str,
        target_stop_id: str,
        departure_sec: int,
        service_id: str,
        max_rounds: int = 5,
        max_walk_m: float = float("inf"),
        walk_speed_mps: float = DEFAULT_WALK_SPEED_MPS,
        bus_dwell_sec: int = DEFAULT_BUS_DWELL_SEC,
        excluded_route_ids: set[str] | None = None,
    ) -> list[dict[str, Label]]:
        """
        Returns list[dict[stop_id → Label]], one entry per round (0..max_rounds).
        labels[k] = Pareto-optimal labels reachable with at most k boardings.
        labels[0] = initial (only source with departure_sec).
        """
        td = self.td
        if source_stop_id not in td.stops or target_stop_id not in td.stops:
            return []

        # --- 💡 [수정된 부분] 0라운드(출발지점) 초기 라벨 세팅 ---
        initial_labels: dict[str, Label] = {
            source_stop_id: Label(arrival_sec=departure_sec)
        }
        marked: set[str] = {source_stop_id}
        # 근접 도보로만 도달한 정류장 추적 (transit으로 개선되기 전까지 추가 도보 금지)
        walk_reached: set[str] = set()

        # 1. 출발지에서 정적 환승 (transfers.txt - 기차/지하철역 내부)
        for xfer in td.transfers.get(source_stop_id, []):
            if xfer.transfer_type == 3:
                continue
            arr = departure_sec + xfer.min_transfer_time
            if arr < initial_labels.get(xfer.to_stop_id, Label()).arrival_sec:
                initial_labels[xfer.to_stop_id] = Label(
                    arrival_sec=arr,
                    trip_id=None,
                    board_stop_id=None,
                    prev_stop_id=source_stop_id,
                    is_transfer=True
                )
                marked.add(xfer.to_stop_id)

        # 2. 출발지에서 동적 도보 탐색 (Grid 기반 _nearby_stops 활용)
        if max_walk_m < float("inf"):
            for to_id, walk_sec in self._nearby_stops(source_stop_id, max_walk_m, walk_speed_mps):
                arr = departure_sec + walk_sec
                if arr < initial_labels.get(to_id, Label()).arrival_sec:
                    initial_labels[to_id] = Label(
                        arrival_sec=arr,
                        trip_id=None,
                        board_stop_id=None,
                        prev_stop_id=source_stop_id,
                        is_transfer=True
                    )
                    marked.add(to_id)
                    walk_reached.add(to_id)

        # 이제 initial_labels가 포함된 리스트로 시작
        labels: list[dict[str, Label]] = [initial_labels]
        # --------------------------------------------------------

        for _k in range(max_rounds):
            prev = labels[-1]
            # Copy previous round (we improve in-place on cur)
            cur: dict[str, Label] = {sid: Label(lbl.arrival_sec, lbl.trip_id,
                                                  lbl.board_stop_id, lbl.prev_stop_id,
                                                  lbl.is_transfer)
                                      for sid, lbl in prev.items()}

            # --- Collect routes to scan ---
            routes_to_scan: dict[str, str] = {}  # route_id → pivot stop
            for stop_id in marked:
                for route_id in td.routes_by_stop.get(stop_id, []):
                    rte_stops = td.route_stops.get(route_id, [])
                    if stop_id not in rte_stops:
                        continue
                    if route_id not in routes_to_scan:
                        routes_to_scan[route_id] = stop_id
                    else:
                        # Keep earlier stop along route
                        existing = routes_to_scan[route_id]
                        if (stop_id in rte_stops and existing in rte_stops and
                                rte_stops.index(stop_id) < rte_stops.index(existing)):
                            routes_to_scan[route_id] = stop_id

            new_marked: set[str] = set()

            # --- Scan each route ---
            for route_id, pivot_stop in routes_to_scan.items():
                if excluded_route_ids and route_id in excluded_route_ids:
                    continue
                rte_stops = td.route_stops.get(route_id, [])
                tids = [t for t in td.trips_by_route.get(route_id, [])
                        if td.trip_service.get(t, "") == service_id]
                if not tids and service_id != "DAY":
                    # Fallback: use weekday schedule when no SAT/HOL trips exist
                    tids = [t for t in td.trips_by_route.get(route_id, [])
                            if td.trip_service.get(t, "") == "DAY"]
                if not tids:
                    continue

                is_freq = bool(td.frequencies.get(tids[0]))

                if not is_freq:
                    self._scan_timetable(route_id, rte_stops, tids, pivot_stop,
                                          prev, cur, new_marked)
                else:
                    self._scan_frequency(route_id, rte_stops, tids, pivot_stop,
                                          prev, cur, new_marked, bus_dwell_sec)

            # --- Apply transfers and proximity walking ---
            # Snapshot: only process stops reached by route scanning this round.
            # Transit 개선된 정류장은 walk_reached에서 제거 (이제 도보 연장 가능)
            walk_reached -= new_marked
            transit_marked = list(new_marked)
            for stop_id in transit_marked:
                lbl = cur.get(stop_id)
                if lbl is None:
                    continue

                # 1. Rail↔rail same-station transfers (from transfers.txt)
                for xfer in td.transfers.get(stop_id, []):
                    if xfer.transfer_type == 3:
                        continue
                    arr = lbl.arrival_sec + xfer.min_transfer_time
                    to_id = xfer.to_stop_id
                    if arr < cur.get(to_id, Label()).arrival_sec:
                        cur[to_id] = Label(
                            arrival_sec=arr,
                            trip_id=lbl.trip_id,
                            board_stop_id=lbl.board_stop_id,
                            prev_stop_id=stop_id,
                            is_transfer=True,
                        )
                        new_marked.add(to_id)

                # 2. Proximity walking: walk_reached 정류장에서는 추가 도보 금지
                #    (도보→도보 연쇄를 막아 비현실적인 다단계 도보 경로 차단)
                if max_walk_m < float("inf") and stop_id not in walk_reached:
                    for to_id, walk_sec in self._nearby_stops(stop_id, max_walk_m, walk_speed_mps):
                        arr = lbl.arrival_sec + walk_sec
                        if arr < cur.get(to_id, Label()).arrival_sec:
                            cur[to_id] = Label(
                                arrival_sec=arr,
                                trip_id=lbl.trip_id,
                                board_stop_id=lbl.board_stop_id,
                                prev_stop_id=stop_id,
                                is_transfer=True,
                            )
                            new_marked.add(to_id)
                            walk_reached.add(to_id)

            labels.append(cur)
            marked = new_marked
            if not marked:
                break

        return labels

    # ── Proximity walking ─────────────────────────────────────────────────

    def _nearby_stops(
        self, stop_id: str, max_walk_m: float,
        walk_speed_mps: float = DEFAULT_WALK_SPEED_MPS,
    ) -> list[tuple[str, int]]:
        """Return [(to_stop_id, walk_time_sec)] for all stops within max_walk_m."""
        coords = self._stop_coords.get(stop_id)
        if coords is None:
            return []
        lat, lon = coords
        cell_lat = int(lat / SPATIAL_CELL_DEG)
        cell_lon = int(lon / SPATIAL_CELL_DEG)
        n_lat = int(max_walk_m / (SPATIAL_CELL_DEG * 111000)) + 2
        n_lon = int(max_walk_m / (SPATIAL_CELL_DEG * 89000)) + 2
        result: list[tuple[str, int]] = []
        for dlat in range(-n_lat, n_lat + 1):
            for dlon in range(-n_lon, n_lon + 1):
                for other_id in self._stop_grid.get(
                        (cell_lat + dlat, cell_lon + dlon), []):
                    if other_id == stop_id:
                        continue
                    oc = self._stop_coords[other_id]
                    d = math.sqrt(((lat - oc[0]) * 111000) ** 2 +
                                  ((lon - oc[1]) * 89000) ** 2)
                    if d <= max_walk_m:
                        walk_sec = int(d / walk_speed_mps) + WALK_OVERHEAD_SEC
                        result.append((other_id, walk_sec))
        return result

    # ── Timetable scan ────────────────────────────────────────────────────

    def _scan_timetable(
        self,
        route_id: str,
        rte_stops: list[str],
        tids: list[str],
        pivot_stop: str,
        prev: dict[str, Label],
        cur: dict[str, Label],
        new_marked: set[str],
    ) -> None:
        td = self.td
        try:
            pivot_idx = rte_stops.index(pivot_stop)
        except ValueError:
            return

        current_trip: Optional[str] = None
        board_stop: Optional[str] = None
        board_trip_idx: int = 0  # index in current_trip's stop_times where boarded

        for i in range(pivot_idx, len(rte_stops)):
            stop_id = rte_stops[i]
            earliest = prev.get(stop_id, Label()).arrival_sec

            # Can we board (or switch to earlier trip) at this stop?
            if earliest < INFINITY:
                et = self._earliest_trip_at(tids, stop_id, earliest)
                if et is not None:
                    new_tid, new_dep, new_idx = et
                    if current_trip is None:
                        current_trip = new_tid
                        board_stop = stop_id
                        board_trip_idx = new_idx
                    else:
                        # Switch if we can board an earlier-departing trip here
                        cur_dep = self._dep_at_after(current_trip, stop_id, board_trip_idx)
                        if cur_dep is not None and new_dep < cur_dep:
                            current_trip = new_tid
                            board_stop = stop_id
                            board_trip_idx = new_idx

            if current_trip is None:
                continue

            # Arrival on current_trip at this stop (must be after boarding index
            # to handle circular routes where a stop appears twice in the timetable)
            arr = self._arr_at_after(current_trip, stop_id, board_trip_idx)
            if arr is None:
                continue

            prev_arr = cur.get(stop_id, Label()).arrival_sec
            if arr < prev_arr:
                cur[stop_id] = Label(
                    arrival_sec=arr,
                    trip_id=current_trip,
                    board_stop_id=board_stop,
                    prev_stop_id=None,
                )
                new_marked.add(stop_id)

    def _earliest_trip_at(
        self, tids: list[str], stop_id: str, earliest_sec: int
    ) -> Optional[tuple[str, int, int]]:
        """Find the earliest trip serving stop_id with departure >= earliest_sec.
        Returns (trip_id, dep_sec, idx_in_stop_times)."""
        best_tid: Optional[str] = None
        best_dep = INFINITY
        best_idx = 0
        for tid in tids:
            idx = self._stop_index(tid).get(stop_id, -1)
            if idx < 0:
                continue
            sts = self.td.stop_times.get(tid, [])
            if idx >= len(sts):
                continue
            dep = sts[idx].departure_sec
            if dep >= earliest_sec and dep < best_dep:
                best_dep = dep
                best_tid = tid
                best_idx = idx
        return (best_tid, best_dep, best_idx) if best_tid else None

    def _dep_at_after(self, trip_id: str, stop_id: str, min_idx: int) -> Optional[int]:
        """Departure at stop_id in trip at the first occurrence at index >= min_idx."""
        sts = self.td.stop_times.get(trip_id, [])
        for i in range(min_idx, len(sts)):
            if sts[i].stop_id == stop_id:
                return sts[i].departure_sec
        return None

    def _arr_at_after(self, trip_id: str, stop_id: str, min_idx: int) -> Optional[int]:
        """Arrival at stop_id in trip at the first occurrence at index >= min_idx."""
        sts = self.td.stop_times.get(trip_id, [])
        for i in range(min_idx, len(sts)):
            if sts[i].stop_id == stop_id:
                return sts[i].arrival_sec
        return None

    def _dep_at(self, trip_id: str, stop_id: str) -> Optional[int]:
        idx = self._stop_index(trip_id).get(stop_id, -1)
        if idx < 0:
            return None
        sts = self.td.stop_times.get(trip_id, [])
        return sts[idx].departure_sec if idx < len(sts) else None

    def _arr_at(self, trip_id: str, stop_id: str) -> Optional[int]:
        idx = self._stop_index(trip_id).get(stop_id, -1)
        if idx < 0:
            return None
        sts = self.td.stop_times.get(trip_id, [])
        return sts[idx].arrival_sec if idx < len(sts) else None

    # ── Frequency scan ───────────────────────────────────────────────────

    def _scan_frequency(
        self,
        route_id: str,
        rte_stops: list[str],
        tids: list[str],
        pivot_stop: str,
        prev: dict[str, Label],
        cur: dict[str, Label],
        new_marked: set[str],
        bus_dwell_sec: int = DEFAULT_BUS_DWELL_SEC,
    ) -> None:
        td = self.td
        if not tids:
            return
        rep_tid = tids[0]
        specs = td.frequencies.get(rep_tid, [])
        if not specs:
            return

        try:
            pivot_idx = rte_stops.index(pivot_stop)
        except ValueError:
            return

        # --- 💡 [수정된 부분] 딕셔너리 덮어쓰기 방지 및 순서(Index) 기반 소요시간 매칭 ---
        sts = td.stop_times.get(rep_tid, [])
        cum_times: list[int] = [] # dict 대신 list 사용
        if sts:
            base = sts[0].departure_sec
            j = 0
            for r_stop in rte_stops:
                # rte_stops의 순서에 맞춰 stop_times에서 순차적으로 시간을 찾음
                while j < len(sts) and sts[j].stop_id != r_stop:
                    j += 1
                if j < len(sts):
                    cum_times.append(sts[j].arrival_sec - base)
                    j += 1  # 다음 정류장은 이 위치 이후부터 검색 (순환선 핵심)
                else:
                    # 혹시 매칭 안 되면 방어 코드
                    cum_times.append(cum_times[-1] if cum_times else 0)
        else:
            return

        # Boarding constraint
        earliest_at_pivot = prev.get(pivot_stop, Label()).arrival_sec
        if earliest_at_pivot >= INFINITY:
            return

        # 이제 딕셔너리가 아닌 정확한 인덱스 위치의 누적 시간을 가져옵니다.
        cum_pivot = cum_times[pivot_idx]

        min_dep = max(0, earliest_at_pivot - cum_pivot)

        for i in range(pivot_idx, len(rte_stops)):
            stop_id = rte_stops[i]
            cum_stop = cum_times[i]  # 여기서도 해당 인덱스의 정확한 시간을 사용!
            # 탑승 후 지나치는 정류장 수 × 정차시간 추가 (pivot 이후 정류장부터 적용)
            dwell_offset = (i - pivot_idx) * bus_dwell_sec
            best_arr: Optional[int] = None
            for spec in specs:
                dep = next_departure_sec(spec, min_dep)
                if dep is None:
                    continue
                # Verify bus actually passes pivot_stop after we arrive there
                if dep + cum_pivot < earliest_at_pivot:
                    continue
                arr = dep + cum_stop + dwell_offset
                # Guard: arrival must be no earlier than when user reaches pivot
                if arr < earliest_at_pivot:
                    continue
                if best_arr is None or arr < best_arr:
                    best_arr = arr

            if best_arr is None:
                continue

            prev_arr = cur.get(stop_id, Label()).arrival_sec
            if best_arr < prev_arr:
                cur[stop_id] = Label(
                    arrival_sec=best_arr,
                    trip_id=rep_tid,
                    board_stop_id=pivot_stop,
                    prev_stop_id=None,
                )
                new_marked.add(stop_id)
