"""수도권통합 fare engine.

Rules (from CLAUDE.md):
  - base_fare = max(trips' base_fare) - previously_paid
  - distance surcharge (수도권 내):
      0-10km: nothing
      10-50km: +100원 per 5km over 10km
      50km+:  +100원 per 8km over 50km
  - distance surcharge (수도권 외 — 평택이남/가평이북):
      4km마다 +100원 추가 (수도권 내 요금에 더해서 별도 부과)
  - bus-only group: flat fare only (거리추가요금 없음)
  - transfers within window: 주간 30분, 야간(21시-) 60분
"""
from __future__ import annotations
import csv
import math
from pathlib import Path
from typing import Optional

from models import FareTrip, FareBreakdown, AgeCategory
from fare.data_loader import FareData, get_tariff_base_fare

_graph_cache: Optional[object] = None  # networkx.Graph

# 09_gtfs/out/transfers.txt — 환승역 stop_id 연결 (weight=0)
_GTFS_TRANSFERS = (
    Path(__file__).parent.parent.parent.parent / "09_gtfs" / "out" / "transfers.txt"
)


def _build_graph(fd: FareData):
    global _graph_cache
    if _graph_cache is not None:
        return _graph_cache
    try:
        import networkx as nx
    except ImportError:
        raise ImportError("networkx is required for 수도권통합 fare calculation. "
                          "Install with: uv add networkx")
    G = nx.Graph()

    # 1. fare_network_edge.csv — 수도권통합 노선 역간 거리만 포함
    #    (일반열차/고속열차 엣지는 제외하여 잘못된 단축 경로 방지)
    for e in fd.network_edges:
        line_uid = e.get("line_uid", "")
        fl = fd.fare_line.get(line_uid, {})
        if str(fl.get("fare_system", "")).strip() != "수도권통합":
            continue
        try:
            dist = float(e["distance_km"])
        except (ValueError, KeyError):
            continue
        a = e.get("station_uid_a", "").strip()
        b = e.get("station_uid_b", "").strip()
        zone = str(e.get("fare_zone_segment", "수도권_내")).strip()
        if a and b:
            if G.has_edge(a, b):
                if G[a][b]["weight"] > dist:
                    G[a][b]["weight"] = dist
                    G[a][b]["zone"] = zone
            else:
                G.add_edge(a, b, weight=dist, zone=zone)

    # 2. transfers.txt — 환승역 간 weight=0 연결 (노선 간 그래프 연결)
    if _GTFS_TRANSFERS.exists():
        with open(_GTFS_TRANSFERS, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                a = r.get("from_stop_id", "").strip()
                b = r.get("to_stop_id", "").strip()
                if a and b and a != b and not G.has_edge(a, b):
                    G.add_edge(a, b, weight=0.0, zone="환승")

    _graph_cache = G
    return G


def _path_zone_km(fd: FareData, from_uid: str, to_uid: str) -> tuple[float, float]:
    """
    Returns (total_km, outside_km) via shortest path.
    outside_km: 수도권_외 구간 거리합 (평택이남/가평이북)
    """
    G = _build_graph(fd)
    try:
        import networkx as nx
        path = nx.shortest_path(G, from_uid, to_uid, weight="weight")
        total_km = 0.0
        outside_km = 0.0
        for i in range(len(path) - 1):
            a, b = path[i], path[i + 1]
            data = G[a][b]
            w = data.get("weight", 0.0)
            total_km += w
            if data.get("zone") == "수도권_외":
                outside_km += w
        return total_km, outside_km
    except Exception:
        return 0.0, 0.0


def _distance_surcharge_metro(km: float) -> int:
    """수도권 내 거리추가요금: 5km/100원(10-50km), 8km/100원(50km+)."""
    if km <= 10:
        return 0
    surcharge = 0
    if km > 50:
        over_50 = km - 50
        surcharge += math.ceil(over_50 / 8) * 100
        km = 50
    over_10 = km - 10
    surcharge += math.ceil(over_10 / 5) * 100
    return surcharge


def _distance_surcharge_outside(outside_km: float) -> int:
    """수도권 외 구간 추가 요금: 4km마다 100원."""
    if outside_km <= 0:
        return 0
    return math.ceil(outside_km / 4) * 100


def _base_fare_for_trip(trip: FareTrip, fd: FareData, age: AgeCategory, payment: str) -> int:
    if trip.line_uid:
        fl = fd.fare_line.get(trip.line_uid, {})
        tariff_class = fl.get("base_fare_class", "수도권_일반").strip()
    else:
        # bus trip: derive tariff_class from service_type via bus_km mapping
        from fare.engines.bus_km import _TARIFF_MAP, _DESC_RE
        svc = str(trip.service_type or "").strip()
        m = _DESC_RE.match(svc)
        rtype  = m.group(1).strip() if m else svc
        region = m.group(2).strip() if m else ""
        rtype  = rtype.split("_")[0] if "_" in rtype else rtype
        tariff_class = _TARIFF_MAP.get((region, rtype), "수도권_일반")
    return get_tariff_base_fare(fd, tariff_class, age, payment)


def calculate(
    trips: list[FareTrip],
    age: AgeCategory,
    payment: str,
    fd: FareData,
    already_paid: int = 0,
) -> FareBreakdown:
    """Calculate 수도권통합 fare for a group of consecutive trips."""
    if not trips:
        return FareBreakdown("수도권통합", 0, 0, 0, 0, 0)

    # Base fare = max among all trips' base fares, minus already_paid
    max_base = max(_base_fare_for_trip(t, fd, age, payment) for t in trips)
    base_fare = max(0, max_base - already_paid)

    # --- 버스 전용 그룹: 거리추가요금 없음 (평탄요금) ---
    # 버스는 수도권통합 환승할인 적용 대상이지만 거리 추가요금은 없음
    # (수도권 버스는 기본요금만 부과, 철도와 달리 km 기반 추가요금 없음)
    all_bus = all(not t.line_uid for t in trips)
    if all_bus:
        label = "수도권버스"
        if len(trips) > 1:
            label += f" {len(trips)}개 노선 환승"
        return FareBreakdown(
            segment_label=label,
            base_fare=base_fare,
            distance_surcharge=0,
            special_surcharge=0,
            discount_applied=0,
            subtotal=base_fare,
        )

    # --- 전철 포함 그룹: 거리 기반 추가요금 ---
    from_uid = trips[0].from_station
    to_uid   = trips[-1].to_station
    total_km, outside_km = _path_zone_km(fd, from_uid, to_uid)

    if total_km == 0:
        # fallback: leg별 합산 (graph 미연결 시)
        for t in trips:
            km, _ = _path_zone_km(fd, t.from_station, t.to_station)
            if km == 0:
                km = t.distance_km
            total_km += km

    dist_surcharge = _distance_surcharge_metro(total_km)
    outside_surcharge = _distance_surcharge_outside(outside_km)

    subtotal = base_fare + dist_surcharge + outside_surcharge
    label = f"수도권통합 ({total_km:.1f}km"
    if outside_km > 0:
        label += f", 수도권외 {outside_km:.1f}km"
    label += ")"
    if len(trips) > 1:
        label += f" {len(trips)}개 노선"

    return FareBreakdown(
        segment_label=label,
        base_fare=base_fare,
        distance_surcharge=dist_surcharge + outside_surcharge,
        special_surcharge=0,
        discount_applied=0,
        subtotal=subtotal,
    )
