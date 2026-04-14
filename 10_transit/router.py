"""
10_transit/router.py — Main public transit routing API.

Usage:
    from router import Router, OptimizeMode
    from datetime import datetime

    r = Router()   # loads GTFS + fare data once
    journeys = r.plan_journey(
        from_stop_id="ST_fd0635b20e",   # 춘천
        to_stop_id="ST_1a3ade87db",     # 용산
        departure_datetime=datetime(2026, 4, 1, 8, 0),
        age="adult",
        optimize=OptimizeMode.FASTEST,
    )
    for j in journeys:
        print(j)
"""
from __future__ import annotations
import math
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

# Resolve imports regardless of working directory
_HERE = Path(__file__).parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

ROOT = _HERE.parent
GTFS_DIR  = ROOT / "09_gtfs" / "out"
FARE_DIR  = ROOT / "06_fare" / "out"

from models import (
    OptimizeMode, Journey, Leg, FareTrip, AgeCategory, DiscountModifier,
    StopCandidate,
)
from gtfs_loader import TransitData, load as load_gtfs
from raptor.raptor_core import Raptor, Label, INFINITY
from fare.data_loader import FareData, load as load_fare
from fare.fare_engine import calculate_fare


class Router:
    """
    Stateful router — loads GTFS and fare data once, then handles queries.
    """

    def __init__(
        self,
        gtfs_dir: Path = GTFS_DIR,
        fare_dir: Path = FARE_DIR,
    ) -> None:
        self.td = load_gtfs(gtfs_dir)
        self.fd = load_fare(fare_dir)
        self._raptor = Raptor(self.td)

    def search_stops(self, query: str, limit: int = 20) -> list[StopCandidate]:
        """
        Find stops/station-groups whose name matches *query*.

        Stops that belong to the same station_group (physical transfer station)
        are merged into a single StopCandidate with all member stop_ids and
        the union of their line names — so "서울역" appears once even though it
        has 5 separate station_uids (korail, 1호선, 4호선, 공항철도, GTX-A).

        Match priority (within each tier, rail before bus):
          1. Exact match
          2. Prefix match
          3. Substring match

        Returns at most *limit* candidates.

        Typical usage:
            candidates = router.search_stops("용산")
            show_candidates(candidates)
            idx = int(input("선택: "))
            stop_id = candidates[idx].stop_id   # use any member for routing
            journeys = router.plan_journey(from_stop_id=stop_id, ...)
        """
        td = self.td
        q = query.strip().lower()

        exact: list[StopCandidate] = []
        prefix: list[StopCandidate] = []
        substr: list[StopCandidate] = []

        # 1. group_uid → candidate (accumulated across all member stop_ids)
        group_candidates: dict[str, StopCandidate] = {}

        def _lines_for(stop_id: str) -> list[str]:
            seen: set[str] = set()
            out: list[str] = []
            for rid in td.routes_by_stop.get(stop_id, []):
                rn = td.route_name.get(rid, "")
                if rn and rn not in seen:
                    seen.add(rn)
                    out.append(rn)
            return out

        for name, ids in td.stops_by_name.items():
            name_lower = name.lower()
            if name_lower == q:
                bucket = exact
            elif name_lower.startswith(q):
                bucket = prefix
            elif q in name_lower:
                bucket = substr
            else:
                continue

            for stop_id in ids:
                stop = td.stops[stop_id]
                # Skip SG_ group parent nodes — they have no routes directly
                if stop_id.startswith("SG_"):
                    continue

                g_uid = td.stop_group.get(stop_id, "")

                if g_uid:
                    # Part of a multi-line station group → merge into one candidate
                    if g_uid in group_candidates:
                        c = group_candidates[g_uid]
                        # Accumulate lines
                        existing = set(c.lines)
                        for ln in _lines_for(stop_id):
                            if ln not in existing:
                                c.lines.append(ln)
                                existing.add(ln)
                        c.member_stop_ids.append(stop_id)
                        # Prefer stop with actual routes as representative
                        if not td.routes_by_stop.get(c.stop_id) and td.routes_by_stop.get(stop_id):
                            c.stop_id = stop_id
                    else:
                        g_name = td.group_name.get(g_uid, name)
                        g_stop = td.stops.get(g_uid)  # SG_ parent node for lat/lon
                        c = StopCandidate(
                            stop_id=stop_id,
                            name=g_name,
                            lat=g_stop.lat if g_stop else stop.lat,
                            lon=g_stop.lon if g_stop else stop.lon,
                            location_type=1,        # always rail
                            lines=_lines_for(stop_id),
                            station_group_uid=g_uid,
                            member_stop_ids=[stop_id],
                        )
                        group_candidates[g_uid] = c
                        bucket.append(c)
                else:
                    # Solo stop — no group
                    bucket.append(StopCandidate(
                        stop_id=stop_id,
                        name=stop.name,
                        lat=stop.lat,
                        lon=stop.lon,
                        location_type=stop.location_type,
                        lines=_lines_for(stop_id),
                        station_group_uid="",
                        member_stop_ids=[stop_id],
                    ))

        def _sort_key(c: StopCandidate) -> tuple:
            # Rail before bus; more lines = bigger/more important station
            return (0 if c.location_type == 1 else 1, -len(c.lines), c.stop_id)

        result: list[StopCandidate] = []
        for bucket in (exact, prefix, substr):
            bucket.sort(key=_sort_key)
            result.extend(bucket)
            if len(result) >= limit:
                break

        return result[:limit]

    def plan_journey(
        self,
        from_stop_id: str,
        to_stop_id: str,
        departure_datetime: datetime,
        age: AgeCategory = "adult",
        optimize: OptimizeMode = OptimizeMode.FASTEST,
        discounts: set[DiscountModifier] | None = None,
        payment: str = "card",
        max_transfers: int = 5,
        max_walk_m: float = float("inf"),
        walk_speed_mps: float = 1.2,
        bus_dwell_sec: int = 30,
        exclude: set[str] | None = None,
    ) -> list[Journey]:
        """
        Find journeys from from_stop_id to to_stop_id.

        Returns up to 5 Pareto-optimal journeys sorted by the chosen optimize mode.
        """
        service_id = _service_id_for(departure_datetime)
        dep_sec    = _datetime_to_sec(departure_datetime)

        excluded_route_ids = _compute_excluded_routes(exclude or set(), self.td)

        labels = self._raptor.run(
            source_stop_id=from_stop_id,
            target_stop_id=to_stop_id,
            departure_sec=dep_sec,
            service_id=service_id,
            max_rounds=max_transfers + 1,
            max_walk_m=max_walk_m,
            walk_speed_mps=walk_speed_mps,
            bus_dwell_sec=bus_dwell_sec,
            excluded_route_ids=excluded_route_ids or None,
        )

        journeys = _reconstruct_journeys(
            labels, from_stop_id, to_stop_id, dep_sec,
            departure_datetime, self.td,
        )

        if not journeys:
            return []

        # Compute fare + distances for each journey
        for j in journeys:
            fare_trips = _legs_to_fare_trips(j.legs, departure_datetime, self.td, self.fd)
            if fare_trips:
                try:
                    result = calculate_fare(fare_trips, age=age,
                                            discounts=discounts, payment=payment,
                                            fd=self.fd)
                    j.total_fare = result.total_fare
                    j.fare_breakdown = result
                except Exception as e:
                    j.total_fare = None
            # Transfer legs: 좌표 기반 직선거리 계산
            _fill_transfer_distances(j.legs, self.td)

        # Sort by optimize mode
        if optimize == OptimizeMode.FASTEST:
            journeys.sort(key=lambda j: j.total_time_sec)
        elif optimize == OptimizeMode.MIN_FARE:
            journeys.sort(key=lambda j: (
                j.total_fare if j.total_fare is not None else 99999,
                j.total_time_sec,
            ))
        elif optimize == OptimizeMode.MIN_XFER:
            journeys.sort(key=lambda j: (j.num_transfers, j.total_time_sec))

        return journeys[:5]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# route_type ranges: 1=metro, 2=rail(기차), 3=bus, 12=LRT, 700+=express bus
_RAIL_TYPES  = {2}           # 기차 (KTX, ITX-새마을, 무궁화 등 코레일 일반열차)
_METRO_TYPES = {1, 12}       # 도시철도/경전철
_BUS_TYPES   = {3, 700, 701, 702, 704, 200}  # 시내·마을·광역·시외버스

# 추가요금 노선 line_uid 목록
_SURCHARGE_LINE_UIDS = {"FL_GTX-A", "FL_신분당선", "FL_공항철도", "FL_의정부경전철"}


def _compute_excluded_routes(exclude: set[str], td) -> set[str]:
    """
    Convert human-readable exclusion keys to a set of route_ids to skip.

    Keys:
      "기차"    — GTFS route_type=2 (KTX, ITX, 무궁화, …)
      "전철"    — GTFS route_type=1 or 12 (metro, LRT)
      "버스"    — GTFS route_type=3, 200, 700+ (bus)
      "추가요금" — GTX-A, 신분당선, 공항철도, 의정부경전철
    """
    if not exclude:
        return set()

    # Build line_uid → route_ids index on demand
    line_uid_routes: dict[str, list[str]] = {}
    for tid, line_uid in td.trip_line_uid.items():
        if not line_uid:
            continue
        rid = td.trip_route.get(tid, "")
        if not rid:
            continue
        if line_uid not in line_uid_routes:
            line_uid_routes[line_uid] = []
        if rid not in line_uid_routes[line_uid]:
            line_uid_routes[line_uid].append(rid)

    excluded: set[str] = set()

    for rid, rtype in td.route_type.items():
        if "기차" in exclude and rtype in _RAIL_TYPES:
            excluded.add(rid)
        if "전철" in exclude and rtype in _METRO_TYPES:
            excluded.add(rid)
        if "버스" in exclude and (rtype in _BUS_TYPES or rtype >= 700):
            excluded.add(rid)

    if "추가요금" in exclude:
        for luid in _SURCHARGE_LINE_UIDS:
            for rid in line_uid_routes.get(luid, []):
                excluded.add(rid)

    return excluded


def _service_id_for(dt: datetime) -> str:
    wd = dt.weekday()
    if wd < 5:
        return "DAY"
    if wd == 5:
        return "SAT"
    return "HOL"


def _datetime_to_sec(dt: datetime) -> int:
    return dt.hour * 3600 + dt.minute * 60 + dt.second


def _reconstruct_journeys(
    labels: list[dict[str, Label]],
    source: str,
    target: str,
    dep_sec: int,
    dep_datetime: datetime,
    td: TransitData,
) -> list[Journey]:
    """Extract Pareto-optimal journeys from RAPTOR labels."""
    seen_arrivals: set[int] = set()
    journeys: list[Journey] = []

    # 💡 range(1, ...) 에서 range(0, ...) 으로 수정 (도보 직통 경로 허용)
    for k in range(0, len(labels)):
        lbl = labels[k].get(target)
        if lbl is None or lbl.arrival_sec >= INFINITY:
            continue
        arr_sec = lbl.arrival_sec
        if arr_sec in seen_arrivals:
            continue
        seen_arrivals.add(arr_sec)

        legs = _trace_back(labels, source, target, k, td)
        if not legs:
            continue

        legs = [l for l in legs if l.from_stop_id != l.to_stop_id]
        if not legs:
            continue

        invalid = any(l.departure_sec > l.arrival_sec for l in legs)
        if not invalid:
            for l in legs:
                if l.mode != "transfer" and l.departure_sec < dep_sec:
                    invalid = True
                    break
        if not invalid:
            prev_arr = 0
            for l in legs:
                if l.departure_sec < prev_arr:
                    invalid = True
                    break
                prev_arr = l.arrival_sec
        if invalid:
            continue

        actual_dep = dep_sec
        for leg in legs:
            if leg.mode != "transfer":
                actual_dep = leg.departure_sec
                break

        num_xfer = max(0, sum(1 for leg in legs if leg.mode != "transfer") - 1)
        journeys.append(Journey(
            legs=legs,
            departure_sec=actual_dep,
            arrival_sec=arr_sec,
            num_transfers=num_xfer,
        ))

    return journeys


def _trace_back(
    all_labels: list[dict[str, Label]],
    source: str,
    target: str,
    target_round: int,
    td: TransitData,
) -> list[Leg]:
    legs: list[Leg] = []
    current = target
    k = target_round

    # 💡 도보 환승 무한 루프 방지
    visited_transfers = set()
    MAX_DEPTH = 30

    while current != source and k >= 0 and len(legs) < MAX_DEPTH:
        # 💡 라운드 건너뜀 대응: 현재 라운드에 라벨이 없으면 과거 라운드를 거슬러 올라감
        lbl = None
        for temp_k in range(k, -1, -1):
            if all_labels[temp_k].get(current):
                lbl = all_labels[temp_k].get(current)
                k = temp_k  # 발견한 라운드로 시간선 동기화
                break
                
        if lbl is None or lbl.arrival_sec >= INFINITY:
            break

        # [1] 도보(Transfer) 구간 처리
        if lbl.trip_id is None or lbl.is_transfer:
            if not lbl.prev_stop_id:
                break
                
            prev = lbl.prev_stop_id
            
            # 💡 사이클 감지 (max_walk_m 증가 시 핑퐁 방지)
            if prev in visited_transfers:
                break
            visited_transfers.add(prev)

            prev_lbl = None
            for temp_k in range(k, -1, -1):
                if all_labels[temp_k].get(prev):
                    prev_lbl = all_labels[temp_k].get(prev)
                    break
                    
            dep_sec_xfer = prev_lbl.arrival_sec if prev_lbl else lbl.arrival_sec
            legs.append(Leg(
                mode="transfer",
                route_id=None, trip_id=None, line_uid=None, service_type=None,
                from_stop_id=prev,
                to_stop_id=current,
                departure_sec=dep_sec_xfer,
                arrival_sec=lbl.arrival_sec,
                intermediate_stops=[]
            ))
            current = prev
            continue

        # [2] 대중교통(Transit) 구간 처리
        visited_transfers.clear()  # 탈것을 탔으므로 방문 기록 초기화
        
        trip_id = lbl.trip_id
        board_at = lbl.board_stop_id if lbl.board_stop_id else source
        arr_sec = lbl.arrival_sec
        
        sts_all = td.stop_times.get(trip_id, [])
        is_freq = bool(td.frequencies.get(trip_id))
        
        board_idx = -1
        alight_idx = -1

        # 💡 [핵심] 순환선/왕복 노선 오류 방지를 위한 '최단 정방향 구간' 탐색
        min_stops = float('inf')
        for i, st_b in enumerate(sts_all):
            if st_b.stop_id == board_at:
                for j in range(i + 1, len(sts_all)):
                    if sts_all[j].stop_id == current:
                        # 가장 적은 정거장을 거치는 올바른 진행 방향 찾기
                        if (j - i) < min_stops:
                            min_stops = j - i
                            board_idx = i
                            alight_idx = j
                        break 

        if is_freq and board_idx != -1 and alight_idx != -1:
            delta = sts_all[alight_idx].arrival_sec - sts_all[board_idx].departure_sec
            dep_at_board = arr_sec - delta
        elif board_idx != -1:
            dep_at_board = sts_all[board_idx].departure_sec
        else:
            dep_at_board = arr_sec

        route_id = td.trip_route.get(trip_id, "")
        line_uid = td.trip_line_uid.get(trip_id, "")
        mode = _leg_mode(trip_id)
        service_type = td.trip_service_type.get(trip_id) or td.trip_desc.get(trip_id, "") or None

        inter = []
        if board_idx != -1 and alight_idx != -1:
            for i in range(board_idx + 1, alight_idx):
                st_id = sts_all[i].stop_id
                s = td.stops.get(st_id)
                inter.append({
                    "id": st_id,
                    "name": s.name if s else st_id,
                    "lat": s.lat if s else None,
                    "lon": s.lon if s else None,
                })

        legs.append(Leg(
            mode=mode, route_id=route_id, trip_id=trip_id, line_uid=line_uid, service_type=service_type,
            from_stop_id=board_at, to_stop_id=current,
            departure_sec=dep_at_board, arrival_sec=arr_sec, intermediate_stops=inter
        ))

        current = board_at
        k -= 1

    legs.reverse()
    
    # 올바르게 Source까지 역추적을 완료했는지 검증
    if not legs or legs[0].from_stop_id != source:
        return []

    return legs
    

def _leg_mode(trip_id: str) -> str:
    if not trip_id or "__" not in trip_id:
        return "bus"
    src = trip_id.split("__")[0]
    if src in ("korail", "smrt", "신분당선", "gtx_a", "인천국제공항철도",
               "용인경전철", "대전교통공사", "대구교통공사",
               "부산교통공사", "부산김해경전철"):
        return "rail"
    return "bus"


def _legs_to_fare_trips(
    legs: list[Leg],
    dep_datetime: datetime,
    td: TransitData,
    fd: FareData,
) -> list[FareTrip]:
    """Convert routing Legs to FareTrip objects for the fare engine."""
    fare_trips: list[FareTrip] = []
    base_date = dep_datetime.date()

    for leg in legs:
        if leg.mode == "transfer":
            continue
        # bus legs have line_uid="" — include them; rail legs without line_uid skip
        if not leg.line_uid and leg.mode != "bus":
            continue

        dep_dt = datetime.combine(base_date, datetime.min.time()) + timedelta(seconds=leg.departure_sec)

        # Estimate distance (km) from stop_times if available
        dist_km = leg.distance_km
        if dist_km == 0 and leg.trip_id:
            sts = td.stop_times.get(leg.trip_id, [])
            from_idx = next((i for i, s in enumerate(sts)
                             if s.stop_id == leg.from_stop_id), None)
            to_idx   = next((i for i, s in enumerate(sts)
                             if s.stop_id == leg.to_stop_id), None)
            if from_idx is not None and to_idx is not None:
                # Rough estimate: 1 min ≈ 0.7 km for metro, 0.4 km for local bus
                time_min = (sts[to_idx].arrival_sec - sts[from_idx].departure_sec) / 60
                fl = fd.fare_line.get(leg.line_uid, {})
                fs = fl.get("fare_system", "")
                if "고속" in fs:
                    speed = 1.5
                elif leg.mode == "bus":
                    speed = 0.4
                else:
                    speed = 0.7
                dist_km = max(0.5, time_min * speed)

        # Korail OD fare table uses station NAMES ("수원", "구포"), not stop IDs.
        fl = fd.fare_line.get(leg.line_uid, {})
        fare_sys = str(fl.get("fare_system", "")).strip()
        if fare_sys in ("고속열차", "일반열차"):
            s_from = td.stops.get(leg.from_stop_id)
            s_to   = td.stops.get(leg.to_stop_id)
            from_st = s_from.name if s_from else leg.from_stop_id
            to_st   = s_to.name   if s_to   else leg.to_stop_id
        else:
            from_st = leg.from_stop_id
            to_st   = leg.to_stop_id

        leg.distance_km = dist_km  # ← Leg에도 기록 (UI 표시용)

        arr_dt = datetime.combine(base_date, datetime.min.time()) + timedelta(seconds=leg.arrival_sec)
        fare_trips.append(FareTrip(
            line_uid=leg.line_uid,
            from_station=from_st,
            to_station=to_st,
            distance_km=dist_km,
            departure_time=dep_dt,
            arrival_time=arr_dt,
            service_type=leg.service_type,
            tags=set(),
        ))

    return fare_trips


def format_journey(j: Journey, td: TransitData) -> str:
    """Human-readable journey summary."""
    h, m = divmod(j.total_time_sec // 60, 60)
    time_str = f"{h}시간 {m}분" if h else f"{m}분"
    fare_str = f"{j.total_fare:,}원" if j.total_fare is not None else "요금 미계산"

    lines = [f"[{time_str} | {j.num_transfers}회 환승 | {fare_str}]"]
    for leg in j.legs:
        if leg.mode == "transfer":
            lines.append(f"  도보환승: {_stop_name(leg.from_stop_id, td)} → "
                         f"{_stop_name(leg.to_stop_id, td)}")
        else:
            dep_h, dep_m = divmod(leg.departure_sec // 60, 60)
            arr_h, arr_m = divmod(leg.arrival_sec // 60, 60)
            # Bus mode label: "광역 [서울]" → "광역버스", rail stays as "RAIL"
            if leg.mode == "bus" and leg.service_type:
                rtype = leg.service_type.split(" [")[0].strip()
                rtype = rtype.split("_")[0]  # 마을_고양 → 마을
                mode_label = f"{rtype}버스"
            else:
                mode_label = leg.mode.upper()
            lines.append(
                f"  {mode_label:<6} {leg.route_id or '':<20} "
                f"{_stop_name(leg.from_stop_id, td)!s:<12} {dep_h:02d}:{dep_m:02d} → "
                f"{_stop_name(leg.to_stop_id, td)!s:<12} {arr_h:02d}:{arr_m:02d}"
            )
    return "\n".join(lines)


def _stop_name(stop_id: str, td: TransitData) -> str:
    s = td.stops.get(stop_id)
    return s.name if s else stop_id


def _fill_transfer_distances(legs: list[Leg], td: TransitData) -> None:
    """Transfer leg의 직선거리(km)를 좌표 기반으로 채운다."""
    for leg in legs:
        if leg.mode != "transfer" or leg.distance_km > 0:
            continue
        s_from = td.stops.get(leg.from_stop_id)
        s_to   = td.stops.get(leg.to_stop_id)
        if s_from and s_to and s_from.lat and s_to.lat:
            d_m = math.sqrt(
                ((s_from.lat - s_to.lat) * 111000) ** 2 +
                ((s_from.lon - s_to.lon) * 89000) ** 2
            )
            leg.distance_km = round(d_m / 1000, 3)
