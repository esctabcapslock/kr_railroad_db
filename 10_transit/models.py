"""Shared data models for routing and fare engines."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional


# ---------------------------------------------------------------------------
# Routing models
# ---------------------------------------------------------------------------

class OptimizeMode(Enum):
    FASTEST  = "fastest"   # Minimize total travel time
    MIN_FARE = "min_fare"  # Minimize total fare (post-hoc on RAPTOR Pareto front)
    MIN_XFER = "min_xfer"  # Minimize number of transfers


@dataclass
class Stop:
    stop_id: str
    name: str
    lat: float
    lon: float
    location_type: int = 0       # 0=stop, 1=station
    parent_station: str = ""


@dataclass
class StopCandidate:
    """
    A stop (or station group) matching a name search query.

    If this candidate represents a station_group (e.g. 서울역 as a complex),
    stop_id is the group's representative stop_id (any member is valid for routing),
    and member_stop_ids lists all individual stop_ids in the group.

    For disambiguation UI:
      - show name + lines + (lat, lon)
      - pass stop_id to plan_journey()
    """
    stop_id: str                 # primary stop_id for routing
    name: str                    # display name
    lat: float
    lon: float
    location_type: int           # 0=bus, 1=rail
    lines: list[str]             # route_short_names serving this stop/group
    station_group_uid: str = ""  # SG_xxx if part of a multi-line station group
    member_stop_ids: list[str] = None  # all stop_ids in this group (rail only)

    def __post_init__(self) -> None:
        if self.member_stop_ids is None:
            self.member_stop_ids = [self.stop_id]


@dataclass
class StopTime:
    trip_id: str
    stop_id: str
    arrival_sec: int     # seconds since midnight (may exceed 86400)
    departure_sec: int


@dataclass
class FrequencySpec:
    trip_id: str
    start_sec: int
    end_sec: int
    headway_sec: int


@dataclass
class Transfer:
    from_stop_id: str
    to_stop_id: str
    transfer_type: int           # 0=recommended, 2=timed, 3=impossible, 4=in-seat
    min_transfer_time: int       # seconds
    from_trip_id: str = ""
    to_trip_id: str = ""
    distance_m: float = 0.0      # walking distance (0 = same-station / no walk)


@dataclass
class Leg:
    mode: str                    # 'rail' | 'bus' | 'transfer'
    route_id: Optional[str]
    trip_id: Optional[str]
    line_uid: Optional[str]      # fare_line.csv reference
    service_type: Optional[str]  # 'KTX' / '무궁화' / '급행전철' / etc.
    from_stop_id: str
    to_stop_id: str
    departure_sec: int
    arrival_sec: int
    distance_km: float = 0.0
    intermediate_stops: list = field(default_factory=list)  # [{id, name, lat, lon}]


@dataclass
class Journey:
    legs: list[Leg]
    departure_sec: int
    arrival_sec: int
    num_transfers: int
    total_fare: Optional[int] = None
    fare_breakdown: Optional["FareResult"] = None

    @property
    def total_time_sec(self) -> int:
        return self.arrival_sec - self.departure_sec


# ---------------------------------------------------------------------------
# Fare models (also used by routing engine)
# ---------------------------------------------------------------------------

AgeCategory = str   # 'child' | 'teen' | 'adult' | 'elderly'
DiscountModifier = str   # '조조할인' | '장애인' | '국가유공자'


@dataclass
class FareTrip:
    """A single transit leg for fare calculation purposes."""
    line_uid: str
    from_station: str       # station_uid
    to_station: str         # station_uid
    distance_km: float
    departure_time: datetime
    service_type: Optional[str]   # KTX / 무궁화 / 직행우등 / etc.
    tags: set[str] = field(default_factory=set)
    arrival_time: Optional[datetime] = None  # 하차 시각 (환승 유효시간 판정용)


@dataclass
class FareBreakdown:
    segment_label: str
    base_fare: int
    distance_surcharge: int
    special_surcharge: int
    discount_applied: int
    subtotal: int


@dataclass
class FareResult:
    total_fare: int
    payment_method: str      # 'card' | 'cash'
    age: AgeCategory
    breakdowns: list[FareBreakdown]
    warnings: list[str] = field(default_factory=list)
