"""agency.txt builder — one row per transit operator."""
import pandas as pd
from pathlib import Path

# Maps source_file key → (agency_id, agency_name)
RAIL_AGENCIES: dict[str, tuple[str, str]] = {
    "korail":         ("korail",   "한국철도공사"),
    "smrt":           ("smrt",     "서울교통공사"),
    "gtx_a":          ("gtx_a",    "수도권고속철도"),
    "신분당선":         ("sindang",  "신분당선주식회사"),
    "인천국제공항철도": ("arex",     "공항철도주식회사"),
    "용인경전철":       ("yongin",   "용인경전철주식회사"),
    "대전교통공사":     ("daejeon",  "대전교통공사"),
    "대구교통공사":     ("daegu",    "대구교통공사"),
    "부산교통공사":     ("busan",    "부산교통공사"),
    "부산김해경전철":   ("bgl",      "부산김해경전철주식회사"),
}

BUS_AGENCY = ("bus", "버스운송사업자연합")

URL = "https://www.data.go.kr"
TIMEZONE = "Asia/Seoul"
LANG = "ko"


def build(out: Path) -> None:
    rows = []
    for agency_id, agency_name in RAIL_AGENCIES.values():
        rows.append({
            "agency_id": agency_id,
            "agency_name": agency_name,
            "agency_url": URL,
            "agency_timezone": TIMEZONE,
            "agency_lang": LANG,
        })
    # single bus agency
    rows.append({
        "agency_id": BUS_AGENCY[0],
        "agency_name": BUS_AGENCY[1],
        "agency_url": URL,
        "agency_timezone": TIMEZONE,
        "agency_lang": LANG,
    })
    df = pd.DataFrame(rows)
    df.to_csv(out / "agency.txt", index=False)
    print(f"  agency.txt: {len(df)} agencies")
