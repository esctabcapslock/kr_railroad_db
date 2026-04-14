# GTFS Extensions Documentation

This GTFS feed contains one non-standard file and several documented limitations
in the standard fare files.

---

## Non-Standard File: `x_fast_transfers.txt`

**Purpose**: Car/door-level transfer hints for high-traffic transfer stations.

**Source**: `08_etcdata/fast_transfer.jsonl`

**Columns**:

| Column | Type | Description |
|--------|------|-------------|
| `stop_id` | string | GTFS stop_id (station_uid) |
| `station_name` | string | Human-readable station name |
| `from_line_hint` | string | Line + direction being alighted (e.g. "1호선 (연천 방면)") |
| `to_line_hint` | string | Line being boarded (e.g. "의정부 경전철") |
| `car_number` | integer | Optimal boarding car (1-indexed, 0 = not specified) |
| `door_number` | integer | Optimal door within the car (1-indexed, 0 = not specified) |

**Usage**: Applications can use this to guide passengers to the optimal door
when transferring, reducing platform walking time.

**Why non-standard**: GTFS has no concept of car/door-level guidance.
The closest standard concept is `pathways.txt`, which models physical
walkways, but does not encode train-boarding positions.

---

## Fare Files: Known Limitations

### `fare_attributes.txt` / `fare_rules.txt`

These files contain only **base single-ride fares** for adult passengers
paying by card. They are provided for interoperability with GTFS consumers
that require fare data, but they **do not accurately represent actual fares**
in many situations.

**What is missing** (not representable in GTFS Fares v1 or v2):

1. **수도권통합 cumulative-distance fares**: The Seoul metropolitan area uses
   a distance-based fare that accumulates across multiple transit legs within
   a transfer window (30 min daytime / 60 min nighttime). The fare is based
   on the total shortest-path distance, not per-line distance. GTFS has no
   mechanism for multi-leg cumulative distance fares.

2. **Transfer discounts**: Consecutive boarding within the transfer window
   only pays the difference in base fare (not the full fare again). This
   requires tracking time and previously paid amounts across legs.

3. **Age-based fares**: Children (50%), teens (~42%), elderly (free for
   many metro lines per court ruling). GTFS Fares v2 has `rider_categories`
   but no standard consumer support exists for the Korean specific rules.

4. **신분당선 zone surcharges**: An additional zone-based surcharge
   (700–2,200원 depending on zones traversed) is applied on top of the
   base fare. The amount depends on which zone boundary stations are passed.

5. **GTX-A surcharges**: A flat surcharge (1,000–1,650원) on top of
   metropolitan base fare, depending on the journey segment.

6. **조조할인 (early-bird discount)**: 20% discount on base fare for
   departures between approximately 05:00–06:30. Time-dependent discounts
   are not supported in GTFS Fares v1.

7. **Korail OD-based fares**: KTX, ITX-새마을, 무궁화, ITX-청춘 fares are
   based on discrete origin-destination pair lookup tables, not distance
   formulas. The actual fares vary significantly by exact OD pair.

### Recommended Approach

Use the **fare engine at `10_transit/fare/fare_engine.py`** for accurate
Korean fare calculations. It implements all of the above rules using the
data in `06_fare/out/`.

---

## `frequencies.txt`

Bus departure times are approximate. The `start_time` and `end_time` are
derived from first/last departure times reported by bus operators. Actual
dispatch times vary by day and are not represented. The `headway_secs`
field uses the minimum headway from the reported range (e.g., "9–17 min"
becomes 9 minutes × 60 = 540 seconds).

---

## `transfers.txt` — Block Transfers

`transfer_type=4` (in-seat transfer) rows are generated from
`05_timetable/data/block_transfer.csv` (연결운행 data). These represent
trains that continue under a different train code at a junction station;
passengers remain seated. Routing engines that support `block_id` in
`trips.txt` will handle this automatically, but the explicit `type=4`
rows are included for engines that do not.
