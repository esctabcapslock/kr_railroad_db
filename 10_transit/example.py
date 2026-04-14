#!/usr/bin/env python3
"""
10_transit/example.py — Example routing queries.

Shows the recommended usage pattern:
  1. search_stops(name) → list of candidates (to disambiguate same-name stops)
  2. pick a stop_id from candidates
  3. plan_journey(from_stop_id, to_stop_id, ...)

Usage:
    uv run python3 10_transit/example.py
"""
import sys
from pathlib import Path
from datetime import datetime

_HERE = Path(__file__).parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from router import Router, format_journey
from models import OptimizeMode, StopCandidate

ROOT = _HERE.parent


# ---------------------------------------------------------------------------
# Disambiguation helpers
# ---------------------------------------------------------------------------

def show_candidates(candidates: list[StopCandidate]) -> None:
    """Print numbered candidate list for user selection."""
    for i, c in enumerate(candidates):
        loc = "철도" if c.location_type == 1 else "버스"
        lines = ", ".join(c.lines[:4]) + ("…" if len(c.lines) > 4 else "")
        coord = f"({c.lat:.4f}, {c.lon:.4f})"
        group_tag = f"  [그룹:{c.station_group_uid}]" if c.station_group_uid else ""
        members_tag = f"  members={c.member_stop_ids}" if len(c.member_stop_ids) > 1 else ""
        print(f"  [{i}] {c.name}  [{loc}]  {lines}  {coord}  → {c.stop_id}{group_tag}{members_tag}")


def pick_stop(router: Router, query: str, prefer_rail: bool = True) -> StopCandidate | None:
    """
    Search stops by name and return the best match for automated demos.

    In a real UI:
      candidates = router.search_stops(query)
      show_candidates(candidates)
      idx = int(input("선택: "))
      chosen = candidates[idx]
    """
    candidates = router.search_stops(query)
    if not candidates:
        return None
    if prefer_rail:
        rail = [c for c in candidates if c.location_type == 1]
        if rail:
            return rail[0]
    return candidates[0]


# ---------------------------------------------------------------------------
# Demo: show disambiguation candidates
# ---------------------------------------------------------------------------

def demo_search(router: Router) -> None:
    print("\n" + "="*60)
    print("[동명이역 검색 데모]")
    for name in ["용산", "강남", "동대구"]:
        candidates = router.search_stops(name)
        print(f"\n  search_stops('{name}') → {len(candidates)}개 후보")
        show_candidates(candidates[:6])


# ---------------------------------------------------------------------------
# Demo: full routing with name → stop_id resolution
# ---------------------------------------------------------------------------

QUERIES = [
    # (from_name, to_name, departure, age, optimize, desc, prefer_rail_from, prefer_rail_to)
    ("춘천",  "용산",       datetime(2026, 4, 1, 8, 0),  "adult", OptimizeMode.FASTEST,  "춘천→용산 08:00 평일 최단시간",   True,  True),
    ("춘천",  "용산",       datetime(2026, 4, 1, 8, 0),  "adult", OptimizeMode.MIN_XFER, "춘천→용산 08:00 최소환승",         True,  True),
    ("강남",  "광교(경기대)", datetime(2026, 4, 1, 9, 0),  "adult", OptimizeMode.MIN_FARE, "강남→광교 최소비용 (신분당선)",    True,  True),
]


def demo_routing(router: Router) -> None:
    td = router.td
    for from_name, to_name, dep, age, mode, desc, pr_from, pr_to in QUERIES:
        print(f"\n{'='*60}")
        print(f"[{desc}]")

        from_c = pick_stop(router, from_name, prefer_rail=pr_from)
        to_c   = pick_stop(router, to_name,   prefer_rail=pr_to)

        if not from_c:
            print(f"  ✗ 정류장 미발견: {from_name}")
            continue
        if not to_c:
            print(f"  ✗ 정류장 미발견: {to_name}")
            continue

        print(f"  {from_c.name} ({from_c.stop_id}) → {to_c.name} ({to_c.stop_id})")

        journeys = router.plan_journey(
            from_stop_id=from_c.stop_id,
            to_stop_id=to_c.stop_id,
            departure_datetime=dep,
            age=age,
            optimize=mode,
        )

        if not journeys:
            print("  결과 없음")
        else:
            for i, j in enumerate(journeys[:3], 1):
                print(f"\n  [{i}] {format_journey(j, td)}")


def main() -> None:
    print("Loading transit data...")
    router = Router()

    demo_search(router)
    demo_routing(router)


if __name__ == "__main__":
    main()
