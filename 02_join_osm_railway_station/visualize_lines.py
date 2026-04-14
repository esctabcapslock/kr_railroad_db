#!/usr/bin/env python3
"""
검산용 지도 시각화
각 노선별로 역을 순서대로 직선 연결 → HTML 지도 출력
"""

import os
import json
import math
import random
import pandas as pd

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
RAW_DIR = os.path.join(BASE, "..", "00_raw_data", "data")
OUTPUT = os.path.join(BASE, "lines_map.html")

# ── 데이터 로드 ──────────────────────────────────────────────────────────────

stop_korail = pd.read_csv(os.path.join(DATA_DIR, "stop_korail_osm.csv"))
stop_metro = pd.read_csv(os.path.join(DATA_DIR, "stop_metro_osm.csv"))

# line.csv: 'color' 컬럼이 두 개 → pandas가 color / color.1 으로 구분
line_korail = pd.read_csv(os.path.join(RAW_DIR, "line.csv"))
line_metro = pd.read_csv(os.path.join(RAW_DIR, "line_metro.csv"))

# ── 색상 헬퍼 ────────────────────────────────────────────────────────────────

def hex_color(raw):
    """6자리 hex 문자열 → #RRGGBB. 없으면 랜덤 색."""
    if pd.isna(raw) or str(raw).strip() == "":
        r, g, b = random.randint(30, 200), random.randint(30, 200), random.randint(30, 200)
        return f"#{r:02X}{g:02X}{b:02X}"
    s = str(raw).strip().lstrip("#")
    if len(s) == 6:
        return f"#{s.upper()}"
    return f"#{s.upper():0>6}"

# korail line 색상 맵: id → color
korail_color_map = {}
for _, row in line_korail.iterrows():
    # color 컬럼이 2개일 때 두 번째(color.1)를 우선 사용
    c = row.get("color.1", "") or row.get("color", "")
    if pd.isna(c) or str(c).strip() == "":
        c = row.get("color", "")
    korail_color_map[str(row["id"])] = hex_color(c)

# metro line 색상 맵: name → color
metro_color_map = {
    str(row["name"]): hex_color(row.get("color", ""))
    for _, row in line_metro.iterrows()
}

# ── 노선별 역 목록 구성 ──────────────────────────────────────────────────────

lines_data = []  # [{name, color, stops: [{name, lat, lon}]}]

# ── 코레일 ──
# 컬럼: 노선번호(0) 노선명(1) 노선명.1(2) 역명(3) ... 누계(7) ... lat(12) lon(13)
korail_col = stop_korail.columns.tolist()

# 노선번호별 main line 이름 조회
def korail_line_name(line_no):
    lid = f"KR{int(line_no)}"
    row = line_korail[line_korail["id"] == lid]
    if not row.empty:
        return row.iloc[0]["name"]
    return str(int(line_no))

def korail_line_color(line_no):
    lid = f"KR{int(line_no)}"
    return korail_color_map.get(lid, hex_color(""))

# 노선번호 + 서브노선명(col index 2) 단위로 그룹핑
subline_col = korail_col[2]   # 두 번째 '노선명' (중복 컬럼)
lineno_col = korail_col[0]    # 노선번호

for (line_no, subline), grp in stop_korail.groupby([lineno_col, subline_col], sort=False):
    main_name = korail_line_name(line_no)
    display_name = main_name if subline == main_name or pd.isna(subline) else f"{main_name} ({subline})"
    color = korail_line_color(line_no)

    grp_sorted = grp.sort_values("누계")
    stops = []
    for _, r in grp_sorted.iterrows():
        try:
            lat, lon = float(r["osm_lat"]), float(r["osm_lon"])
            if math.isnan(lat) or math.isnan(lon):
                continue
        except (ValueError, TypeError):
            continue
        stops.append({"name": str(r["역명"]), "lat": lat, "lon": lon})

    if len(stops) >= 2:
        lines_data.append({"name": display_name, "color": color, "stops": stops})

# ── 도시철도 ──
for line_name, grp in stop_metro.groupby("노선명", sort=False):
    color = metro_color_map.get(str(line_name), hex_color(""))
    grp_sorted = grp.sort_values("누적거리")
    stops = []
    for _, r in grp_sorted.iterrows():
        try:
            lat, lon = float(r["osm_lat"]), float(r["osm_lon"])
            if math.isnan(lat) or math.isnan(lon):
                continue
        except (ValueError, TypeError):
            continue
        stops.append({"name": str(r["역명"]), "lat": lat, "lon": lon})

    if len(stops) >= 2:
        lines_data.append({"name": str(line_name), "color": color, "stops": stops})

print(f"총 노선 수: {len(lines_data)}")

# ── HTML 생성 ────────────────────────────────────────────────────────────────

lines_json = json.dumps(lines_data, ensure_ascii=False)

HTML = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8"/>
  <title>한국 철도 노선 검산 지도</title>
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
  <style>
    html, body {{ margin: 0; padding: 0; height: 100%; }}
    #map {{ height: 100vh; }}
    .legend {{
      background: white; padding: 8px 12px; border-radius: 4px;
      box-shadow: 0 1px 5px rgba(0,0,0,.4); max-height: 80vh;
      overflow-y: auto; font-size: 12px; line-height: 1.8;
    }}
    .legend-item {{ display: flex; align-items: center; gap: 6px; cursor: pointer; padding: 1px 0; }}
    .legend-item:hover {{ background: #f0f0f0; }}
    .legend-dot {{ width: 14px; height: 4px; border-radius: 2px; flex-shrink: 0; }}
    .legend-item.hidden-line {{ opacity: 0.35; }}
  </style>
</head>
<body>
<div id="map"></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
const linesData = {lines_json};

const map = L.map('map').setView([36.5, 127.8], 7);
L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
  attribution: '© OpenStreetMap contributors',
  maxZoom: 18
}}).addTo(map);

const layerGroups = [];

linesData.forEach(line => {{
  const group = L.layerGroup().addTo(map);

  // 폴리라인
  const latlngs = line.stops.map(s => [s.lat, s.lon]);
  L.polyline(latlngs, {{ color: line.color, weight: 3, opacity: 0.85 }}).addTo(group);

  // 역 마커
  line.stops.forEach(s => {{
    L.circleMarker([s.lat, s.lon], {{
      radius: 4, color: line.color, fillColor: '#fff',
      fillOpacity: 1, weight: 2
    }}).bindPopup(`<b>${{s.name}}</b><br>${{line.name}}<br>(${{s.lat.toFixed(5)}}, ${{s.lon.toFixed(5)}})`)
      .addTo(group);
  }});

  layerGroups.push({{ name: line.name, color: line.color, group, visible: true }});
}});

// 범례 + 토글
const legend = L.control({{ position: 'topright' }});
legend.onAdd = function() {{
  const div = L.DomUtil.create('div', 'legend');
  div.innerHTML = '<b>노선 목록 (클릭하여 토글)</b><hr style="margin:4px 0"/>';
  layerGroups.forEach((item, i) => {{
    const el = document.createElement('div');
    el.className = 'legend-item';
    el.innerHTML = `<span class="legend-dot" style="background:${{item.color}}"></span>${{item.name}}`;
    el.addEventListener('click', () => {{
      if (item.visible) {{
        map.removeLayer(item.group);
        el.classList.add('hidden-line');
      }} else {{
        map.addLayer(item.group);
        el.classList.remove('hidden-line');
      }}
      item.visible = !item.visible;
    }});
    div.appendChild(el);
  }});
  L.DomEvent.disableScrollPropagation(div);
  return div;
}};
legend.addTo(map);
</script>
</body>
</html>
"""

with open(OUTPUT, "w", encoding="utf-8") as f:
    f.write(HTML)

print(f"출력: {OUTPUT}")
