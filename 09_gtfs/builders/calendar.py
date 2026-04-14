"""calendar.txt builder — three service periods: DAY, SAT, HOL."""
import pandas as pd
from pathlib import Path

START_DATE = "20260101"
END_DATE   = "20261231"


def build(out: Path) -> None:
    rows = [
        # service_id, mon tue wed thu fri sat sun, start_date, end_date
        {"service_id": "DAY", "monday": 1, "tuesday": 1, "wednesday": 1,
         "thursday": 1, "friday": 1, "saturday": 0, "sunday": 0,
         "start_date": START_DATE, "end_date": END_DATE},
        {"service_id": "SAT", "monday": 0, "tuesday": 0, "wednesday": 0,
         "thursday": 0, "friday": 0, "saturday": 1, "sunday": 0,
         "start_date": START_DATE, "end_date": END_DATE},
        {"service_id": "HOL", "monday": 0, "tuesday": 0, "wednesday": 0,
         "thursday": 0, "friday": 0, "saturday": 0, "sunday": 1,
         "start_date": START_DATE, "end_date": END_DATE},
    ]
    df = pd.DataFrame(rows)
    df.to_csv(out / "calendar.txt", index=False)
    print("  calendar.txt: DAY / SAT / HOL")
