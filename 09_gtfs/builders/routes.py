"""routes.txt builder — rail routes + bus routes."""
import csv
import pandas as pd
from pathlib import Path
from .agency import RAIL_AGENCIES

# Maps source_file → agency_id
SOURCE_TO_AGENCY: dict[str, str] = {k: v[0] for k, v in RAIL_AGENCIES.items()}

# Maps service type keywords → GTFS route_type
def _rail_route_type(service_type: str, 호선: str) -> int:
    s = str(service_type).lower() + str(호선).lower()
    
    # KTX, SRT 및 일반열차 등급은 모두 장거리 철도(2)로 분류
    if any(kw in s for kw in ["ktx", "srt", "itx", "새마을", "무궁화", "누리로", "마음", "통근"]):
        return 2   # Long-distance rail
        
    # 경전철/모노레일
    if any(kw in s for kw in ["경전철", "모노", "에버라인"]):
        return 12  # Monorail / LRT
        
    # 기본값은 일반 광역전철/지하철(1)
    return 1       # Subway/metro default


def _load_bus_colors(root: Path) -> dict[tuple[str, str], tuple[str, str]]:
    """Load (region, route_type) → (route_color, text_color) from 07_busraw/ref/bus_type_color.csv."""
    color_map: dict[tuple[str, str], tuple[str, str]] = {}
    color_file = root / "07_busraw" / "ref" / "bus_type_color.csv"
    if not color_file.exists():
        return color_map
    with open(color_file, encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            key = (row["region"].strip(), row["route_type"].strip())
            color_map[key] = (row["color_hex"].strip(), row["text_color"].strip())
    return color_map


def _load_subway_colors(root: Path) -> dict[str, str]:
    """Load subway/metro colors from 00_raw_data/data/line.csv and line_metro.csv."""
    color_map: dict[str, str] = {}
    raw_dir = root / "00_raw_data" / "data"

    # Korail lines
    line_file = raw_dir / "line.csv"
    if line_file.exists():
        df = pd.read_csv(line_file)
        for _, row in df.iterrows():
            c = row.get("color.1", "") or row.get("color", "")
            if pd.isna(c) or str(c).strip() == "":
                c = row.get("color", "")
            if not pd.isna(c) and str(c).strip() != "":
                c_hex = str(c).strip().lstrip("#").upper()
                color_map[str(row.get("id", ""))] = c_hex
                color_map[str(row.get("name", ""))] = c_hex

    # Metro lines
    metro_file = raw_dir / "line_metro.csv"
    if metro_file.exists():
        df = pd.read_csv(metro_file)
        for _, row in df.iterrows():
            c = row.get("color", "")
            if not pd.isna(c) and str(c).strip() != "":
                c_hex = str(c).strip().lstrip("#").upper()
                color_map[str(row.get("name", ""))] = c_hex

    return color_map


def _get_train_color(service_type: str) -> str:
    """Return GTFS hex color (without #) for long-distance rail services."""
    s = str(service_type).lower()
    
    # 등급별 브랜드 컬러 엄격 매핑
    if "srt" in s:
        return "4B2F48"  # SRT (자주색)
    if "ktx" in s:
        return "003DA5"  # KTX (코레일 블루)
    if "청춘" in s:
        return "37B366"  # ITX-청춘 (녹색)
    if "마음" in s or ("itx" in s and "새마을" in s):
        return "C30E2F"  # ITX-새마을, ITX-마음 (빨간색)
    if "새마을" in s:
        return "5288F5"  # 구형 일반 새마을호 (파란색 계열)
    if "누리로" in s:
        return "2082C5"  # 누리로 (하늘색/파란색 계열)
    if "무궁화" in s:
        return "F55839"  # 무궁화호 (주황/빨강 계열)
    if "통근" in s:
        return "009D43"  # 통근열차 (초록색 계열)
    if "공항철도 직통열차" in s:
        return "f97600"  
        
    return ""


def build(
    route_df: pd.DataFrame,        # 05_timetable/data/route.csv
    fare_line: pd.DataFrame,       # 06_fare/out/fare_line.csv
    bus_route: pd.DataFrame,       # 07_busraw/out/bus_route.csv
    out: Path,
) -> None:
    root = Path(__file__).parent.parent.parent
    
    # Load color configs
    bus_colors = _load_bus_colors(root)
    bus_color_default = ("", "")
    subway_colors = _load_subway_colors(root)

    rows = []

    # Build 호선 → fare_line row lookup (source_route_호선)
    fare_lookup: dict[str, pd.Series] = {}
    for _, fl in fare_line.iterrows():
        key = str(fl.get("source_route_호선", "")).strip()
        if key:
            fare_lookup[key] = fl

    # --- Rail routes (one per route_uid) ---
    seen_route_uid: set[str] = set()
    for _, r in route_df.iterrows():
        route_uid = r["route_uid"]
        if route_uid in seen_route_uid:
            continue
        seen_route_uid.add(route_uid)

        source = str(r["source_file"])
        호선 = str(r["호선"])
        서비스 = str(r.get("서비스종류", ""))
        agency_id = SOURCE_TO_AGENCY.get(source, "korail")

        # fare_lookup: 복합키(서비스종류-호선) 우선, fallback 호선
        s_lower = 서비스.lower()
        if "ktx" in s_lower:
            fare_keys = [f"KTX-{호선}", 호선]
        elif any(kw in s_lower for kw in ["무궁화", "누리로", "새마을", "itx", "통근"]):
            fare_keys = [f"일반-{호선}", 호선]
        else:
            fare_keys = [호선]
        fl = next((fare_lookup[k] for k in fare_keys if k in fare_lookup), {})
        line_uid = fl.get("line_uid", "") if isinstance(fl, pd.Series) else ""
        line_name = fl.get("line_name", 호선) if isinstance(fl, pd.Series) else 호선

        route_type = _rail_route_type(서비스, 호선)
        
        # Determine route_color (Train service brand color first, then Subway line color)
        route_color = _get_train_color(서비스)
        if not route_color:
            route_color = subway_colors.get(line_name) or subway_colors.get(호선) or ""
            
        # Ensure white text color for solid train colors to maintain contrast
        route_text_color = "FFFFFF" if route_color else ""

        rows.append({
            "route_id":          route_uid,
            "agency_id":         agency_id,
            "route_short_name":  호선,
            "route_long_name":   line_name,
            "route_type":        route_type,
            "route_desc":        서비스,  # KTX, 무궁화호, 급행전철 등의 상세 등급이 표출됨
            "line_uid":          line_uid,
            "route_color":       route_color,
            "route_text_color":  route_text_color,
        })

    # --- Bus routes ---
    BUS_TYPE_MAP = {
        "간선": 3, "지선": 3, "순환": 3, "광역": 702,
        "광역급행": 702, "직행좌석": 702, "경기순환": 702,
        "좌석": 3, "마을": 3, "공항": 700,
        "시외": 200, "고속": 200, "한강": 3, "일반": 3,
        "프리미엄": 702, "맞춤": 3, "심야": 3,
    }
    for _, r in bus_route.iterrows():
        rtype_str  = str(r.get("route_type", "간선"))
        region     = str(r.get("region", ""))
        # 경기 마을버스: '마을_고양', '마을_화성' 등 → 색상 조회 시 '마을'로 정규화
        rtype_color = rtype_str.split("_")[0] if "_" in rtype_str else rtype_str
        route_type = BUS_TYPE_MAP.get(rtype_color, 3)
        color, text_color = bus_colors.get((region, rtype_color), bus_color_default)
        rows.append({
            "route_id":          r["route_uid"],
            "agency_id":         "bus",
            "route_short_name":  str(r.get("route_no", "")),
            "route_long_name":   f"{r.get('origin','')}~{r.get('destination','')}",
            "route_type":        route_type,
            "route_desc":        f"{rtype_str} [{region}]",
            "line_uid":          "",
            "route_color":       color,
            "route_text_color":  text_color,
        })

    df = pd.DataFrame(rows)
    df.to_csv(out / "routes.txt", index=False)
    print(f"  routes.txt: {len(df)} routes ({len(seen_route_uid)} rail, {len(bus_route)} bus)")
