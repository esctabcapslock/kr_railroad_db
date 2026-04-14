"""Load fare CSVs from 06_fare/out/ into memory for the fare engine."""
from __future__ import annotations
import csv
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class FareData:
    # line_uid → row dict
    fare_line: dict[str, dict]      = field(default_factory=dict)
    # line_name (source_route_호선) → line_uid
    line_name_to_uid: dict[str, str] = field(default_factory=dict)

    # tariff_class → list of row dicts
    fare_tariff: dict[str, list[dict]] = field(default_factory=dict)

    # transfer_zone_uid → row dict
    fare_zone: dict[str, dict]      = field(default_factory=dict)

    # station_uid → transfer_zone_uid
    zone_member: dict[str, str]     = field(default_factory=dict)

    # list of edge dicts for shortest-path graph
    network_edges: list[dict]       = field(default_factory=list)

    # (service_group, from_station, to_station, grade) → fare int
    od_korail: dict[tuple, int]     = field(default_factory=dict)
    # reverse direction (to, from) also indexed
    od_korail_rev: dict[tuple, int] = field(default_factory=dict)

    # rate_uid → row dict
    km_rate: dict[str, dict]        = field(default_factory=dict)

    # list of rule dicts
    fare_rules: list[dict]          = field(default_factory=list)


def load(fare_dir: Path) -> FareData:
    fd = FareData()

    # fare_line.csv
    with open(fare_dir / "fare_line.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            line_uid = r["line_uid"].strip()
            fd.fare_line[line_uid] = r
            src_line = r.get("source_route_호선", "").strip()
            if src_line:
                fd.line_name_to_uid[src_line] = line_uid

    # fare_tariff.csv
    with open(fare_dir / "fare_tariff.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            tc = r["tariff_class"].strip()
            fd.fare_tariff.setdefault(tc, []).append(r)

    # fare_zone.csv
    with open(fare_dir / "fare_zone.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            fd.fare_zone[r["transfer_zone_uid"].strip()] = r

    # fare_zone_member.csv
    with open(fare_dir / "fare_zone_member.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            sid  = r["station_uid"].strip()
            zone = r["transfer_zone_uid"].strip()
            fd.zone_member[sid] = zone

    # fare_network_edge.csv
    with open(fare_dir / "fare_network_edge.csv", encoding="utf-8-sig") as f:
        fd.network_edges = list(csv.DictReader(f))

    # fare_od_korail.csv
    with open(fare_dir / "fare_od_korail.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            sg    = r["service_group"].strip()
            frm   = r["from_station"].strip()
            to    = r["to_station"].strip()
            grade = r.get("grade", "일반실").strip() or "일반실"
            if grade == "일반":
                grade = "일반실"
            try:
                fare = int(float(r["fare"]))
            except (ValueError, KeyError):
                continue
            fd.od_korail[(sg, frm, to, grade)] = fare
            fd.od_korail_rev[(sg, to, frm, grade)] = fare

    # fare_km_rate.csv
    with open(fare_dir / "fare_km_rate.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            fd.km_rate[r["rate_uid"].strip()] = r

    # fare_rule.csv
    with open(fare_dir / "fare_rule.csv", encoding="utf-8-sig") as f:
        fd.fare_rules = list(csv.DictReader(f))

    return fd


def get_tariff_base_fare(
    fd: FareData,
    tariff_class: str,
    age: str,
    payment: str = "card",
) -> int:
    """Return base_fare for (tariff_class, age, payment_method)."""
    rows = fd.fare_tariff.get(tariff_class, [])
    for r in rows:
        if (r.get("passenger_type", "").strip() == age and
                r.get("payment_method", "").strip() == payment and
                r.get("tariff_type", "").strip() == "base"):
            try:
                return int(float(r["base_fare"]))
            except ValueError:
                pass
    # Fallback: adult
    if age != "adult":
        return get_tariff_base_fare(fd, tariff_class, "adult", payment)
    return 0
