"""
버스 정류장 및 노선 지도 시각화
out/bus_map.html 로 저장 (브라우저에서 열기)

- 정류장: 노선 유형 색상 점 (ref/bus_type_color.csv 기준)
- 노선: 노선 유형 색상 선으로 표시
- 레이어: 지역별 on/off
- 클릭 시 정보 팝업
"""

import os
import sys

import folium
import pandas as pd
from folium.plugins import MarkerCluster

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.join(ROOT, "07_busraw")
OUT_DIR = os.path.join(BASE, "out")
REF_DIR = os.path.join(BASE, "ref")

STOP_FILE = os.path.join(OUT_DIR, "bus_stop.csv")
ROUTE_FILE = os.path.join(OUT_DIR, "bus_route.csv")
RS_FILE = os.path.join(OUT_DIR, "bus_route_stop.csv")
COLOR_FILE = os.path.join(REF_DIR, "bus_type_color.csv")

ROUTE_SAMPLE = int(sys.argv[1]) if len(sys.argv) > 1 else 2000

# 미분류 기본색
FALLBACK_COLOR = "#888888"


def load_color_map() -> dict[tuple[str, str], dict]:
    """(region, route_type) → {color_hex, text_color, description}
    마을_용인, 마을_성남 등 마을_X 형태는 마을 항목으로 폴백."""
    df = pd.read_csv(COLOR_FILE, dtype=str)
    result = {}
    for _, r in df.iterrows():
        key = (str(r["region"]).strip(), str(r["route_type"]).strip())
        result[key] = {
            "color": "#" + str(r["color_hex"]).strip().lstrip("#"),
            "text_color": "#" + str(r["text_color"]).strip().lstrip("#"),
            "description": str(r["description"]).strip(),
        }
    return result


def lookup_color(color_map: dict, region: str, route_type: str) -> str:
    """색상 조회. 마을_X → 마을 폴백, 없으면 FALLBACK_COLOR."""
    info = color_map.get((region, route_type))
    if info:
        return info["color"]
    # 마을_용인 → 마을 폴백
    base = route_type.split("_")[0]
    info = color_map.get((region, base))
    if info:
        return info["color"]
    return FALLBACK_COLOR


def load_data():
    stops = pd.read_csv(STOP_FILE, dtype={"stop_id_local": str})
    stops = stops.dropna(subset=["lat", "lon"])
    stops = stops[(stops["lat"].between(33, 39)) & (stops["lon"].between(124, 132))]

    routes = pd.read_csv(ROUTE_FILE, dtype={"route_id_local": str})
    rs = pd.read_csv(RS_FILE, dtype={"route_uid": str, "stop_uid": str},
                     low_memory=False)
    return stops, routes, rs


def sample_routes(routes: pd.DataFrame, n: int) -> list[str]:
    """지역×유형별로 고르게 샘플 (지역당 최대 n개)"""
    sampled = []
    for region, grp in routes.groupby("region"):
        k = min(n, len(grp))
        sampled.extend(grp.sample(k, random_state=42)["route_uid"].tolist())
    return sampled


def build_route_coords(route_uids: set, rs: pd.DataFrame,
                       stop_coord: dict) -> dict[str, list]:
    sub = rs[rs["route_uid"].isin(route_uids)].copy()
    sub = sub.sort_values(["route_uid", "stop_order"])
    result: dict[str, list] = {}
    for uid, grp in sub.groupby("route_uid"):
        coords = [stop_coord[s] for s in grp["stop_uid"] if s in stop_coord]
        if len(coords) >= 2:
            result[uid] = coords
    return result


def build_legend(color_map: dict) -> str:
    """지역×유형 색상 범례 HTML"""
    rows_by_region: dict[str, list] = {}
    for (region, rt), info in sorted(color_map.items()):
        rows_by_region.setdefault(region, []).append((rt, info))

    html = """
    <div style="position:fixed; bottom:20px; left:20px; z-index:1000;
                background:white; padding:10px 14px; border-radius:8px;
                box-shadow:0 2px 8px rgba(0,0,0,0.3); font-size:12px;
                max-height:80vh; overflow-y:auto; min-width:160px;">
      <b style="font-size:13px;">버스 유형 색상</b>
    """
    for region in ["서울", "경기", "인천"]:
        if region not in rows_by_region:
            continue
        html += f'<div style="margin-top:7px; font-weight:bold; color:#444;">{region}</div>'
        for rt, info in rows_by_region[region]:
            c = info["color"]
            tc = info["text_color"]
            html += (
                f'<div style="display:flex; align-items:center; margin:2px 0;">'
                f'<span style="background:{c}; color:{tc}; padding:1px 6px; '
                f'border-radius:3px; font-size:11px; min-width:42px; '
                f'text-align:center;">{rt}</span>'
                f'</div>'
            )
    html += f'<div style="margin-top:6px; color:#888; font-size:11px;">샘플: 지역별 {ROUTE_SAMPLE}개</div>'
    html += "</div>"
    return html


def main():
    print("색상 테이블 로드...")
    color_map = load_color_map()

    print("데이터 로드 중...")
    stops, routes, rs = load_data()
    print(f"  정류장 {len(stops):,}  노선 {len(routes):,}  노선-정류장 {len(rs):,}")

    stop_coord = {r["stop_uid"]: (r["lat"], r["lon"]) for _, r in stops.iterrows()}

    # 노선에 색상 컬럼 미리 계산
    def get_color(region, route_type):
        return lookup_color(color_map, region, route_type)

    routes["_color"] = routes.apply(
        lambda r: get_color(str(r["region"]), str(r["route_type"])), axis=1
    )

    # 정류장에도 색상: stop_uid → route_type별 색 (노선-정류장 join)
    # 정류장은 지역 기반으로 대표색 사용 (정류장 자체에 유형 없음)
    # → 지역별 '일반' 색으로 fallback
    region_stop_color = {
        region: get_color(region, "일반")
        for region in ["서울", "경기", "인천"]
    }

    # 지도 초기화
    m = folium.Map(location=[37.5, 127.0], zoom_start=10, tiles="CartoDB positron")

    # ── 정류장 클러스터 ────────────────────────────────────────────────────
    print("정류장 클러스터 생성 중...")
    clusters = {
        r: MarkerCluster(
            name=f"{r} 정류장",
            options={"maxClusterRadius": 30, "disableClusteringAtZoom": 13},
        ).add_to(m)
        for r in ["서울", "경기", "인천"]
    }
    for _, row in stops.iterrows():
        region = str(row.get("region", "기타"))
        color = region_stop_color.get(region, FALLBACK_COLOR)
        popup_html = (
            f"<b>{row['stop_name']}</b><br>"
            f"ID: {row['stop_id_local']}<br>"
            f"지역: {region}<br>"
            f"위치: {row['lat']:.5f}, {row['lon']:.5f}"
        )
        folium.CircleMarker(
            location=[row["lat"], row["lon"]],
            radius=1,
            color=color, fill=True, fill_color=color, fill_opacity=0.75,
            popup=folium.Popup(popup_html, max_width=200),
            tooltip=row["stop_name"],
        ).add_to(clusters.get(region, m))

    # ── 노선 샘플 ──────────────────────────────────────────────────────────
    print(f"노선 샘플 ({ROUTE_SAMPLE}개/지역) 그리는 중...")
    sampled_uids = sample_routes(routes, ROUTE_SAMPLE)
    route_coords = build_route_coords(set(sampled_uids), rs, stop_coord)

    route_meta = routes.set_index("route_uid")

    # 유형별 FeatureGroup (지역×유형)
    fg_map: dict[tuple[str, str], folium.FeatureGroup] = {}
    for (region, rt), info in sorted(color_map.items()):
        key = (region, rt)
        fg = folium.FeatureGroup(name=f"{region} {rt}", show=True)
        fg.add_to(m)
        fg_map[key] = fg

    fg_fallback = folium.FeatureGroup(name="기타", show=True).add_to(m)

    drawn = 0
    for uid, coords in route_coords.items():
        if uid not in route_meta.index:
            continue
        meta = route_meta.loc[uid]
        if isinstance(meta, pd.DataFrame):
            meta = meta.iloc[0]
        region = str(meta["region"])
        rt = str(meta["route_type"])
        color = meta["_color"]
        rno = meta["route_no"]

        popup_html = (
            f'<b style="color:{color}">{rno}번</b><br>'
            f"유형: {rt} | 지역: {region}<br>"
            f"기점: {meta.get('origin', '')} → {meta.get('destination', '')}<br>"
            f"배차: {meta.get('weekday_headway_min', '')}분"
        )
        folium.PolyLine(
            locations=coords,
            color=color,
            weight=2.5,
            opacity=0.75,
            popup=folium.Popup(popup_html, max_width=260),
            tooltip=f"{rno} [{rt}] ({region})",
        ).add_to(fg_map.get((region, rt), fg_fallback))
        drawn += 1

    print(f"  노선 {drawn}개 표시")

    # ── 범례 + 레이어 컨트롤 ──────────────────────────────────────────────
    m.get_root().html.add_child(folium.Element(build_legend(color_map)))
    folium.LayerControl(collapsed=True).add_to(m)

    out_path = os.path.join(OUT_DIR, "bus_map.html")
    m.save(out_path)
    print(f"\n저장 완료 → {out_path}")
    print("브라우저에서 열기: open 07_busraw/out/bus_map.html")


if __name__ == "__main__":
    main()
