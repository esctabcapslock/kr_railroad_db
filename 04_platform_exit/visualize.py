"""
04_platform_exit/visualize.py

전철 노선 + 플랫폼 + 출구를 한 지도에 표시합니다.

출력: 04_platform_exit/data/platform_exit_map.html
"""

import os
import json
import math
import random
import pandas as pd

BASE    = os.path.dirname(os.path.abspath(__file__))
ROOT    = os.path.dirname(BASE)
OUT_HTML = os.path.join(BASE, "data", "platform_exit_map.html")

# =============================================================================
# 데이터 로드
# =============================================================================

# --- 노선 색상 ---
RAW_DIR = os.path.join(ROOT, "00_raw_data", "data")
line_korail = pd.read_csv(os.path.join(RAW_DIR, "line.csv"))
line_metro  = pd.read_csv(os.path.join(RAW_DIR, "line_metro.csv"))

def hex_color(raw):
    if pd.isna(raw) or str(raw).strip() == "":
        r, g, b = random.randint(40, 200), random.randint(40, 200), random.randint(40, 200)
        return f"#{r:02X}{g:02X}{b:02X}"
    s = str(raw).strip().lstrip("#")
    return f"#{s.upper():0>6}"

korail_color_map = {}
for _, row in line_korail.iterrows():
    c = row.get("color.1", "") or row.get("color", "")
    if pd.isna(c) or str(c).strip() == "":
        c = row.get("color", "")
    korail_color_map[str(row["id"])] = hex_color(c)

metro_color_map = {
    str(row["name"]): hex_color(row.get("color", ""))
    for _, row in line_metro.iterrows()
}

# --- 역 목록 (노선별) ---
OSM_DIR = os.path.join(ROOT, "02_join_osm_railway_station", "data")
stop_korail = pd.read_csv(os.path.join(OSM_DIR, "stop_korail_osm.csv"))
stop_metro  = pd.read_csv(os.path.join(OSM_DIR, "stop_metro_osm.csv"))

korail_col  = stop_korail.columns.tolist()
subline_col = korail_col[2]
lineno_col  = korail_col[0]

def korail_line_name(line_no):
    lid = f"KR{int(line_no)}"
    row = line_korail[line_korail["id"] == lid]
    return row.iloc[0]["name"] if not row.empty else str(int(line_no))

lines_data = []

for (line_no, subline), grp in stop_korail.groupby([lineno_col, subline_col], sort=False):
    main_name = korail_line_name(line_no)
    display   = main_name if (subline == main_name or pd.isna(subline)) else f"{main_name} ({subline})"
    color     = korail_color_map.get(f"KR{int(line_no)}", hex_color(""))
    stops = []
    for _, r in grp.sort_values("누계").iterrows():
        try:
            lat, lon = float(r["osm_lat"]), float(r["osm_lon"])
            if math.isnan(lat) or math.isnan(lon):
                continue
        except (ValueError, TypeError):
            continue
        stops.append({"name": str(r["역명"]), "lat": lat, "lon": lon})
    if len(stops) >= 2:
        lines_data.append({"name": display, "color": color, "stops": stops})

for line_name, grp in stop_metro.groupby("노선명", sort=False):
    color = metro_color_map.get(str(line_name), hex_color(""))
    stops = []
    for _, r in grp.sort_values("누적거리").iterrows():
        try:
            lat, lon = float(r["osm_lat"]), float(r["osm_lon"])
            if math.isnan(lat) or math.isnan(lon):
                continue
        except (ValueError, TypeError):
            continue
        stops.append({"name": str(r["역명"]), "lat": lat, "lon": lon})
    if len(stops) >= 2:
        lines_data.append({"name": str(line_name), "color": color, "stops": stops})

print(f"노선 수: {len(lines_data)}")

# --- 플랫폼 / 출구 ---
pf_df = pd.read_csv(os.path.join(BASE, "data", "platform.csv"))
ex_df = pd.read_csv(os.path.join(BASE, "data", "exit.csv"))

def valid_coords(df):
    def ok(v):
        try:
            return math.isfinite(float(v))
        except (ValueError, TypeError):
            return False
    return df[df["lat"].apply(ok) & df["lon"].apply(ok)].copy()

pf_valid = valid_coords(pf_df)
ex_valid = valid_coords(ex_df)
pf_valid["lat"] = pf_valid["lat"].astype(float)
pf_valid["lon"] = pf_valid["lon"].astype(float)
ex_valid["lat"] = ex_valid["lat"].astype(float)
ex_valid["lon"] = ex_valid["lon"].astype(float)

# station_uid → 역명 매핑 (03_unique_id)
uid_dir = os.path.join(ROOT, "03_unique_id", "data")
dk = pd.read_csv(os.path.join(uid_dir, "stop_korail_unique.csv"))
dm = pd.read_csv(os.path.join(uid_dir, "stop_metro_unique.csv"))
uid_name = {
    **dict(zip(dk["station_uid"], dk["역명"])),
    **dict(zip(dm["station_uid"], dm["역명"])),
}

platforms_json = []
for _, r in pf_valid.iterrows():
    platforms_json.append({
        "uid":     r["platform_uid"],
        "suid":    r["station_uid"],
        "sname":   uid_name.get(r["station_uid"], ""),
        "no":      str(r.get("platform_no", "") or ""),
        "lat":     r["lat"],
        "lon":     r["lon"],
        "virtual": bool(r["is_virtual"]),
        "note":    str(r.get("note", "") or ""),
        "dirs":    str(r.get("direction_station_uids", "") or ""),
    })

exits_json = []
for _, r in ex_valid.iterrows():
    exits_json.append({
        "uid":     r["exit_uid"],
        "suid":    r["station_uid"],
        "sname":   uid_name.get(r["station_uid"], ""),
        "no":      str(r.get("exit_no", "") or ""),
        "lat":     r["lat"],
        "lon":     r["lon"],
        "virtual": bool(r["is_virtual"]),
        "note":    str(r.get("note", "") or ""),
    })

print(f"플랫폼: {len(platforms_json)}, 출구: {len(exits_json)}")

# =============================================================================
# HTML 생성
# =============================================================================
lines_js    = json.dumps(lines_data,    ensure_ascii=False)
platforms_js = json.dumps(platforms_json, ensure_ascii=False)
exits_js    = json.dumps(exits_json,    ensure_ascii=False)

HTML = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8"/>
  <title>한국 철도 — 노선 · 플랫폼 · 출구</title>
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
  <style>
    html, body {{ margin:0; padding:0; height:100%; font-family:sans-serif; }}
    #map {{ height:100vh; }}

    /* ── 범례 패널 ── */
    .panel {{
      background:white; border-radius:6px;
      box-shadow:0 1px 6px rgba(0,0,0,.35);
      font-size:12px; line-height:1.7; max-height:88vh;
      overflow-y:auto; padding:8px 10px; min-width:160px;
    }}
    .panel b {{ font-size:13px; }}
    .panel hr {{ margin:4px 0; border:none; border-top:1px solid #ddd; }}

    /* 노선 범례 항목 */
    .legend-item {{
      display:flex; align-items:center; gap:5px;
      cursor:pointer; padding:1px 2px; border-radius:3px;
    }}
    .legend-item:hover {{ background:#f4f4f4; }}
    .legend-dot {{ width:14px; height:4px; border-radius:2px; flex-shrink:0; }}
    .legend-item.hidden-line {{ opacity:.3; }}

    /* 레이어 토글 버튼 */
    .toggle-row {{
      display:flex; align-items:center; gap:6px;
      cursor:pointer; padding:2px 2px; border-radius:3px; margin:1px 0;
    }}
    .toggle-row:hover {{ background:#f4f4f4; }}
    .toggle-row.hidden-layer {{ opacity:.3; }}
    .toggle-swatch {{
      width:12px; height:12px; border-radius:50%; flex-shrink:0; border:1.5px solid #555;
    }}
  </style>
</head>
<body>
<div id="map"></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
// ── 데이터 ──────────────────────────────────────────────────────────────────
const linesData     = {lines_js};
const platformsData = {platforms_js};
const exitsData     = {exits_js};

// ── 지도 초기화 ─────────────────────────────────────────────────────────────
const map = L.map('map').setView([36.5, 127.8], 7);
L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
  attribution: '© OpenStreetMap contributors', maxZoom: 19
}}).addTo(map);

// ── 노선 레이어 ─────────────────────────────────────────────────────────────
const lineGroups = [];
linesData.forEach(line => {{
  const group = L.layerGroup().addTo(map);
  const latlngs = line.stops.map(s => [s.lat, s.lon]);
  L.polyline(latlngs, {{ color: line.color, weight: 2.5, opacity: 0.8 }}).addTo(group);
  line.stops.forEach(s => {{
    L.circleMarker([s.lat, s.lon], {{
      radius: 3.5, color: line.color, fillColor: '#fff', fillOpacity: 1, weight: 2
    }}).bindPopup(`<b>${{s.name}}</b><br>${{line.name}}`).addTo(group);
  }});
  lineGroups.push({{ name: line.name, color: line.color, group, visible: true }});
}});

// ── 플랫폼 레이어 ───────────────────────────────────────────────────────────
const pfLayer  = L.layerGroup().addTo(map);
const pfVLayer = L.layerGroup().addTo(map);

platformsData.forEach(p => {{
  const color = p.virtual ? '#94a3b8' : '#2563eb';
  const marker = L.circleMarker([p.lat, p.lon], {{
    radius: 5, color: color, fillColor: color,
    fillOpacity: 0.85, weight: 1.5
  }});
  const noStr  = p.no  ? `<br>승강장 번호: ${{p.no}}` : '';
  const dirStr = p.dirs ? `<br>방향: ${{p.dirs}}` : '';
  marker.bindPopup(
    `<b>${{p.uid}}</b><br>역명: ${{p.sname}} (${{p.suid}})` +
    noStr + dirStr +
    `<br>[${{p.note}}]`
  );
  marker.addTo(p.virtual ? pfVLayer : pfLayer);
}});

// ── 출구 레이어 ─────────────────────────────────────────────────────────────
const exLayer  = L.layerGroup().addTo(map);
const exVLayer = L.layerGroup().addTo(map);

// 삼각형 아이콘 (SVG DivIcon)
function triangleIcon(color) {{
  return L.divIcon({{
    className: '',
    html: `<svg width="12" height="11" viewBox="0 0 12 11" xmlns="http://www.w3.org/2000/svg">
             <polygon points="6,1 11,10 1,10" fill="${{color}}" stroke="#fff" stroke-width="1"/>
           </svg>`,
    iconSize: [12, 11],
    iconAnchor: [6, 11],
    popupAnchor: [0, -12],
  }});
}}

exitsData.forEach(e => {{
  const color  = e.virtual ? '#94a3b8' : '#16a34a';
  const marker = L.marker([e.lat, e.lon], {{ icon: triangleIcon(color) }});
  const noStr  = e.no ? `<br>출구 번호: ${{e.no}}` : '';
  marker.bindPopup(
    `<b>${{e.uid}}</b><br>역명: ${{e.sname}} (${{e.suid}})` +
    noStr + `<br>[${{e.note}}]`
  );
  marker.addTo(e.virtual ? exVLayer : exLayer);
}});

// ── 범례 / 토글 패널 ────────────────────────────────────────────────────────
const legend = L.control({{ position: 'topright' }});
legend.onAdd = function() {{
  const div = L.DomUtil.create('div', 'panel');

  // ① 플랫폼 / 출구 토글
  div.innerHTML = '<b>레이어 토글</b><hr/>';

  const overlayDefs = [
    {{ label: '플랫폼 (OSM)',  color: '#2563eb', layer: pfLayer  }},
    {{ label: '플랫폼 (가상)', color: '#94a3b8', layer: pfVLayer }},
    {{ label: '출구 (OSM)',    color: '#16a34a', layer: exLayer  }},
    {{ label: '출구 (가상)',   color: '#94a3b8', layer: exVLayer }},
  ];
  overlayDefs.forEach(def => {{
    const row = document.createElement('div');
    row.className = 'toggle-row';
    row.innerHTML =
      `<span class="toggle-swatch" style="background:${{def.color}}"></span>${{def.label}}`;
    let on = true;
    row.addEventListener('click', () => {{
      if (on) {{ map.removeLayer(def.layer); row.classList.add('hidden-layer'); }}
      else    {{ map.addLayer(def.layer);    row.classList.remove('hidden-layer'); }}
      on = !on;
    }});
    div.appendChild(row);
  }});

  // ② 노선 목록 (토글)
  div.innerHTML += '<hr/><b>노선 목록</b><hr/>';
  lineGroups.forEach(item => {{
    const el = document.createElement('div');
    el.className = 'legend-item';
    el.innerHTML =
      `<span class="legend-dot" style="background:${{item.color}}"></span>${{item.name}}`;
    el.addEventListener('click', () => {{
      if (item.visible) {{ map.removeLayer(item.group); el.classList.add('hidden-line'); }}
      else              {{ map.addLayer(item.group);    el.classList.remove('hidden-line'); }}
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

os.makedirs(os.path.join(BASE, "data"), exist_ok=True)
with open(OUT_HTML, "w", encoding="utf-8") as f:
    f.write(HTML)

print(f"저장: {OUT_HTML}")
