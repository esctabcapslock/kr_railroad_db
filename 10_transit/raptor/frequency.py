"""Frequency-based departure calculator for bus routes."""
from __future__ import annotations
import math
from models import FrequencySpec


def next_departure_sec(spec: FrequencySpec, earliest_sec: int) -> int | None:
    """
    Return the first departure time >= earliest_sec within this frequency window.

    Returns None if no departure is possible (window closed).
    """
    if earliest_sec > spec.end_sec:
        return None
    if earliest_sec <= spec.start_sec:
        return spec.start_sec
    offset = earliest_sec - spec.start_sec
    n = math.ceil(offset / spec.headway_sec)
    dep = spec.start_sec + n * spec.headway_sec
    return dep if dep <= spec.end_sec else None


def trip_arrival_at_stop(
    specs: list[FrequencySpec],
    stop_cumulative_sec: int,    # cumulative travel time from trip start to this stop
    earliest_board_sec: int,
) -> int | None:
    """
    Given a list of FrequencySpecs for a trip, find the earliest arrival at a stop
    reachable if boarding >= earliest_board_sec.

    Returns arrival_sec at the stop or None.
    """
    best: int | None = None
    for spec in specs:
        dep = next_departure_sec(spec, earliest_board_sec)
        if dep is None:
            continue
        arr = dep + stop_cumulative_sec
        if best is None or arr < best:
            best = arr
    return best
