"""fare_attributes.txt + fare_rules.txt builders.

Only generates simplified GTFS Fares v1 entries for base single-ride fares
(adult, card payment). Complex transfer discounts, distance bands, surcharges,
and age categories are handled exclusively by 10_transit/fare/fare_engine.py.

See 09_gtfs/EXTENSIONS.md for limitations.
"""
import pandas as pd
from pathlib import Path


def build(
    fare_tariff: pd.DataFrame,   # 06_fare/out/fare_tariff.csv
    fare_line: pd.DataFrame,     # 06_fare/out/fare_line.csv
    route_df: pd.DataFrame,      # 05_timetable/data/route.csv
    out: Path,
) -> None:
    # Select adult + card + base fare rows (band_start_km == 0)
    mask = (
        (fare_tariff["passenger_type"].astype(str).str.strip() == "adult") &
        (fare_tariff["payment_method"].astype(str).str.strip() == "card") &
        (fare_tariff["tariff_type"].astype(str).str.strip() == "base")
    )
    base_rows = fare_tariff[mask].copy()

    attr_rows: list[dict] = []
    rule_rows: list[dict] = []

    for _, t in base_rows.iterrows():
        fare_id = str(t["tariff_class"]) + "__adult_card"
        price   = float(t["base_fare"])

        attr_rows.append({
            "fare_id":        fare_id,
            "price":          price,
            "currency_type":  "KRW",
            "payment_method": 0,   # 0 = paid on board, 1 = before boarding
            "transfers":      "",  # unlimited (blank)
            "transfer_duration": "",
        })

        # Map fare_id → routes via fare_line.base_fare_class
        tariff_class = str(t["tariff_class"])
        matching_lines = fare_line[
            fare_line["base_fare_class"].astype(str).str.strip() == tariff_class
        ]
        for _, fl in matching_lines.iterrows():
            line_name = str(fl.get("source_route_호선", "")).strip()
            if not line_name:
                continue
            matching_routes = route_df[route_df["호선"].astype(str) == line_name]
            for _, rr in matching_routes.iterrows():
                rule_rows.append({
                    "fare_id":    fare_id,
                    "route_id":   rr["route_uid"],
                    "origin_id":  "",
                    "destination_id": "",
                    "contains_id": "",
                })

    pd.DataFrame(attr_rows).to_csv(out / "fare_attributes.txt", index=False)
    pd.DataFrame(rule_rows).to_csv(out / "fare_rules.txt", index=False)
    print(f"  fare_attributes.txt: {len(attr_rows)} fare classes")
    print(f"  fare_rules.txt:      {len(rule_rows)} route mappings")
