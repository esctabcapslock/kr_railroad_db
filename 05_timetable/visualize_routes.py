"""
05_timetable/visualize_routes.py

운행계통(route)을 지도에 표시합니다.
출력: 05_timetable/data/routes_map.html
"""

import os, json, math, random
import pandas as pd

BASE     = os.path.dirname(os.path.abspath(__file__))
ROOT     = os.path.dirname(BASE)
OUT_HTML = os.path.join(BASE, 'data', 'routes_map.html')

# ─────────────────────────────────────────────────────────────
# 1. 데이터 로드
# ─────────────────────────────────────────────────────────────

UID_DIR  = os.path.join(ROOT, '03_unique_id', 'data')
RAW_DIR  = os.path.join(ROOT, '00_raw_data', 'data')
DATA_DIR = os.path.join(BASE, 'data')

df_routes = pd.read_csv(os.path.join(DATA_DIR, 'route.csv'))
df_rs     = pd.read_csv(os.path.join(DATA_DIR, 'route_stop.csv'))
df_k      = pd.read_csv(os.path.join(UID_DIR, 'stop_korail_unique.csv'))
df_m      = pd.read_csv(os.path.join(UID_DIR, 'stop_metro_unique.csv'))
df_lk     = pd.read_csv(os.path.join(RAW_DIR, 'line.csv'))
df_lm     = pd.read_csv(os.path.join(RAW_DIR, 'line_metro.csv'))

# ─────────────────────────────────────────────────────────────
# 2. station_uid → 좌표 + 역명 매핑
# ─────────────────────────────────────────────────────────────

uid_info = {}   # uid → {name, lat, lon}

for _, r in df_k.iterrows():
    try:
        lat = float(r['osm_lat']); lon = float(r['osm_lon'])
        if math.isnan(lat) or math.isnan(lon):
            continue
    except (ValueError, TypeError):
        continue
    uid_info[r['station_uid']] = {'name': str(r['역명']), 'lat': lat, 'lon': lon}

for _, r in df_m.iterrows():
    try:
        lat = float(r['osm_lat']); lon = float(r['osm_lon'])
        if math.isnan(lat) or math.isnan(lon):
            continue
    except (ValueError, TypeError):
        continue
    if r['station_uid'] not in uid_info:
        uid_info[r['station_uid']] = {'name': str(r['역명']), 'lat': lat, 'lon': lon}

# ─────────────────────────────────────────────────────────────
# 3. 노선별 색상 매핑
# ─────────────────────────────────────────────────────────────

def hex_color(raw):
    if pd.isna(raw) or str(raw).strip() == '':
        r = random.randint(60, 180)
        g = random.randint(60, 180)
        b = random.randint(60, 180)
        return f'#{r:02X}{g:02X}{b:02X}'
    s = str(raw).strip().lstrip('#')
    return f'#{s.upper():0>6}'

# korail 노선 색상 (id=KR302 형태)
kr_color = {}
for _, r in df_lk.iterrows():
    c = r.get('color.1', '') or r.get('color', '')
    if pd.isna(c):
        c = r.get('color', '')
    kr_color[str(r['id'])] = hex_color(c)

# metro 노선 색상 (name 기반)
metro_color = {str(r['name']): hex_color(r.get('color', '')) for _, r in df_lm.iterrows()}

# 서비스종류별 기본 색상
SVC_COLOR = {
    '고속열차': '#E60012',
    '일반열차': '#FF8C00',
    '급행전철': '#6B21A8',
    '일반전철': '#1D4ED8',
}

def route_color(호선, svc):
    # metro 노선명 직접 매핑
    if 호선 in metro_color:
        c = metro_color[호선]
        if svc == '급행전철':
            # 급행은 동일 노선색을 어둡게 (darken 20%)
            h = c.lstrip('#')
            try:
                r_v = max(0, int(h[0:2], 16) - 50)
                g_v = max(0, int(h[2:4], 16) - 50)
                b_v = max(0, int(h[4:6], 16) - 50)
                return f'#{r_v:02X}{g_v:02X}{b_v:02X}'
            except Exception:
                pass
        return c
    return SVC_COLOR.get(svc, '#888888')

# ─────────────────────────────────────────────────────────────
# 4. 운행계통 → 지도 데이터 구성
# ─────────────────────────────────────────────────────────────

# route_stop 을 route_uid 별 정렬된 station_uid 리스트로 (이미 stop_uids JSON 있음)
routes_data = []

for _, route in df_routes.iterrows():
    ruid  = route['route_uid']
    호선   = str(route['호선'])
    방향   = str(route['방향'])
    svc   = str(route['서비스종류'])
    dep   = str(route['출발역'])
    arr   = str(route['도착역'])
    cnt   = int(route['stop_count'])

    stop_uids = json.loads(route['stop_uids'])

    stops = []
    for uid in stop_uids:
        info = uid_info.get(uid)
        if info:
            stops.append({'name': info['name'], 'lat': info['lat'], 'lon': info['lon']})

    if len(stops) < 2:
        continue

    color = route_color(호선, svc)
    label = f"{호선} [{svc}] {방향} {dep}→{arr}"

    routes_data.append({
        'route_uid':  ruid,
        'label':      label,
        '호선':        호선,
        'svc':        svc,
        'color':      color,
        'stops':      stops,
        'stop_count': cnt,
    })

print(f"시각화 대상 운행계통: {len(routes_data)}개")

# 서비스종류 → 그룹 (범례 분류용)
svc_groups = {}
for rd in routes_data:
    svc_groups.setdefault(rd['svc'], []).append(rd)

# ─────────────────────────────────────────────────────────────
# 5. HTML 생성
# ─────────────────────────────────────────────────────────────

routes_js = json.dumps(routes_data, ensure_ascii=False)

HTML = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8"/>
  <title>한국 철도 — 운행계통 시각화</title>
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
  <style>
    html, body {{ margin:0; padding:0; height:100%; font-family:sans-serif; }}
    #map {{ height:100vh; }}
    .panel {{
      background:white; border-radius:6px;
      box-shadow:0 1px 6px rgba(0,0,0,.35);
      font-size:12px; line-height:1.7; max-height:88vh;
      overflow-y:auto; padding:8px 10px; min-width:170px;
    }}
    .panel b {{ font-size:13px; }}
    .panel hr {{ margin:4px 0; border:none; border-top:1px solid #ddd; }}
    .legend-item {{
      display:flex; align-items:center; gap:5px;
      cursor:pointer; padding:1px 2px; border-radius:3px;
    }}
    .legend-item:hover {{ background:#f4f4f4; }}
    .legend-dot {{ width:16px; height:4px; border-radius:2px; flex-shrink:0; }}
    .legend-item.hidden-line {{ opacity:.3; }}
    .toggle-row {{
      display:flex; align-items:center; gap:6px;
      cursor:pointer; padding:2px 2px; border-radius:3px; margin:1px 0;
    }}
    .toggle-row:hover {{ background:#f4f4f4; }}
    .toggle-row.hidden-layer {{ opacity:.3; }}
    .toggle-swatch {{
      width:12px; height:12px; border-radius:50%;
      flex-shrink:0; border:1.5px solid #555;
    }}
  </style>
</head>
<body>
<div id="map"></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
const routesData = {routes_js};

// ── 지도 초기화
const map = L.map('map').setView([36.5, 127.8], 7);
L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
  attribution: '© OpenStreetMap contributors', maxZoom: 19
}}).addTo(map);

// ── 운행계통별 레이어 생성
const svcGroups = {{}};   // svc → {{ layer, items: [] }}
const routeItems = [];

routesData.forEach(rt => {{
  if (!svcGroups[rt.svc]) {{
    svcGroups[rt.svc] = {{ layer: L.layerGroup().addTo(map), items: [], visible: true }};
  }}
  const grp = svcGroups[rt.svc];

  const latlngs = rt.stops.map(s => [s.lat, s.lon]);
  const weight  = rt.svc === '고속열차' ? 3.5 :
                  rt.svc === '일반열차' ? 3.0 : 2.5;

  const line = L.polyline(latlngs, {{
    color: rt.color, weight, opacity: 0.8
  }}).bindPopup(
    `<b>${{rt.label}}</b><br>route_uid: ${{rt.route_uid}}<br>정차역 수: ${{rt.stop_count}}`
  );

  // 정차역 마커
  const stopsLayer = L.layerGroup();
  rt.stops.forEach(s => {{
    L.circleMarker([s.lat, s.lon], {{
      radius: 3, color: rt.color, fillColor: '#fff', fillOpacity: 1, weight: 1.5
    }}).bindPopup(`<b>${{s.name}}</b><br>${{rt.label}}`).addTo(stopsLayer);
  }});

  const routeLayer = L.layerGroup([line, stopsLayer]);
  routeLayer.addTo(grp.layer);

  routeItems.push({{ rt, routeLayer, visible: true }});
  grp.items.push({{ rt, routeLayer }});
}});

// ── 범례 패널
const legend = L.control({{ position: 'topright' }});
legend.onAdd = function() {{
  const div = L.DomUtil.create('div', 'panel');

  // 서비스종류 토글
  div.innerHTML = '<b>서비스종류 토글</b><hr/>';
  const SVC_LABELS = {{
    '고속열차': '고속열차 (KTX)',
    '일반열차': '일반열차 (무궁화·ITX)',
    '급행전철': '급행전철',
    '일반전철': '일반전철',
  }};
  const SVC_COLORS = {{
    '고속열차': '#E60012',
    '일반열차': '#FF8C00',
    '급행전철': '#6B21A8',
    '일반전철': '#1D4ED8',
  }};

  Object.entries(svcGroups).forEach(([svc, grp]) => {{
    const row = document.createElement('div');
    row.className = 'toggle-row';
    const cnt = grp.items.length;
    row.innerHTML =
      `<span class="toggle-swatch" style="background:${{SVC_COLORS[svc] || '#888'}}"></span>` +
      `${{SVC_LABELS[svc] || svc}} (${{cnt}}계통)`;
    row.addEventListener('click', () => {{
      if (grp.visible) {{ map.removeLayer(grp.layer); row.classList.add('hidden-layer'); }}
      else             {{ map.addLayer(grp.layer);    row.classList.remove('hidden-layer'); }}
      grp.visible = !grp.visible;
    }});
    div.appendChild(row);
  }});

  // 노선별 토글 (같은 호선 운행계통 묶기)
  div.innerHTML += '<hr/><b>노선별 토글</b><hr/>';

  // 호선별 그룹
  const byLine = {{}};
  routeItems.forEach(item => {{
    const key = item.rt.호선;
    if (!byLine[key]) byLine[key] = [];
    byLine[key].push(item);
  }});

  Object.entries(byLine).sort(([a],[b]) => a.localeCompare(b)).forEach(([line, items]) => {{
    const color = items[0].rt.color;
    const el = document.createElement('div');
    el.className = 'legend-item';
    el.innerHTML =
      `<span class="legend-dot" style="background:${{color}}"></span>` +
      `${{line}} (${{items.length}})`;
    let visible = true;
    el.addEventListener('click', () => {{
      items.forEach(item => {{
        if (visible) {{ item.routeLayer.remove(); }}
        else         {{ item.routeLayer.addTo(svcGroups[item.rt.svc].layer); }}
      }});
      visible = !visible;
      el.classList.toggle('hidden-line', !visible);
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

os.makedirs(DATA_DIR, exist_ok=True)
with open(OUT_HTML, 'w', encoding='utf-8') as f:
    f.write(HTML)

print(f"저장: {OUT_HTML}")
