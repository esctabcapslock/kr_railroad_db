// ==========================================
// 1. 초기 설정 및 유틸리티
// ==========================================
document.getElementById('dep-date').value = new Date().toISOString().slice(0, 10);

const map = L.map('map').setView([36.5, 127.8], 7);
L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
  attribution: '© OpenStreetMap contributors',
  maxZoom: 18,
}).addTo(map);

const JOURNEY_COLORS = ['#1a56db', '#e06c00', '#137333', '#8b00c9', '#b5000c'];
const ROUTE_COLORS = {
  '1': '#0052A4', '2': '#00A84D', '3': '#EF7C1C', '4': '#00A4E3',
  '5': '#996CAC', '6': '#CD7C2F', '7': '#747F00', '8': '#E6186C',
  '9': '#BDB092', '수인분당선': '#F5A200', '경의중앙선': '#77C4A3',
  '신분당선': '#D4003B', 'GTX-A': '#9D5EB5', '공항철도': '#4682B4',
  'KTX-경부선': '#C00000', '일반-경부선': '#0A66AE', 'BUS': '#137333',
};

function legRouteColor(leg) {
  if (leg.mode === 'transfer') return '#aaa';
  if (leg.route_color) return '#' + leg.route_color;
  if (leg.mode === 'bus') return '#137333';
  const rn = leg.route_name || '';
  if (ROUTE_COLORS[rn]) return ROUTE_COLORS[rn];
  const svc = (leg.service_type || '').toLowerCase();
  if (svc.includes('ktx')) return '#C00000';
  if (svc.includes('itx') || svc.includes('새마을') || svc.includes('무궁화')) return '#0A66AE';
  return '#1a56db';
}

function legLabel(leg) {
  if (leg.mode === 'transfer') return '도보';
  const svc = leg.service_type || '';
  const rn = leg.route_name || '';
  if (['KTX', 'ITX-새마을', 'ITX-마음', '무궁화', '누리로'].includes(svc)) return svc;
  if (svc.includes('급행')) return (rn ? rn + ' 급행' : '급행');
  return rn || svc || (leg.mode === 'rail' ? '전철' : '버스');
}

function secToHHMM(sec) {
  if (sec == null) return '--:--';
  const h = Math.floor(sec / 3600) % 100, m = Math.floor((sec % 3600) / 60);
  return String(h).padStart(2, '0') + ':' + String(m).padStart(2, '0');
}

function durStr(sec) {
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60);
  return h ? `${h}시간 ${m}분` : `${m}분`;
}


// ==========================================
// 2. 지도 레이어 관리 (길찾기)
// ==========================================
let mapLayers = [];
let currentJi = -1;

function clearMapLayers() {
  mapLayers.forEach(l => map.removeLayer(l.group));
  mapLayers = [];
}

function addJourneyToMap(journey, ji, visible) {
  const group = L.layerGroup();
  const allLatLngs = [];

  journey.legs.forEach((leg) => {
    if (!leg.from_lat || !leg.to_lat) return;
    const from = [leg.from_lat, leg.from_lon];
    const to = [leg.to_lat, leg.to_lon];
    allLatLngs.push(from, to);

    const pts = [[leg.from_lat, leg.from_lon]];
    (leg.intermediate_stops || []).forEach(s => { if (s.lat) pts.push([s.lat, s.lon]); });
    (leg.shape_pts || []).forEach(p => pts.push([p[0], p[1]]));
    pts.push([leg.to_lat, leg.to_lon]);

    const isXfer = leg.mode === 'transfer';
    const lineColor = isXfer ? '#aaa' : legRouteColor(leg);
    const line = L.polyline(pts, {
      color: lineColor, weight: isXfer ? 2 : 5, opacity: isXfer ? 0.6 : 0.9,
      dashArray: isXfer ? '4 4' : (leg.mode === 'bus' ? '8 5' : null),
    });
    group.addLayer(line);

    if (!isXfer) {
      (leg.intermediate_stops || []).forEach(s => {
        if (!s.lat) return;
        L.circleMarker([s.lat, s.lon], { radius: 3, color: lineColor, fillColor: lineColor, fillOpacity: 0.7, weight: 1 })
          .bindTooltip(s.name, { direction: 'top', offset: [0, -3] }).addTo(group);
        allLatLngs.push([s.lat, s.lon]);
      });
    }
  });

  if (visible) {
    group.addTo(map);
    if (allLatLngs.length > 1) map.fitBounds(L.latLngBounds(allLatLngs).pad(0.15));
  }
  mapLayers.push({ group, ji, latlngs: allLatLngs });
}

function showJourney(ji) {
  if (currentJi === ji) return;
  currentJi = ji;
  mapLayers.forEach(l => {
    map.removeLayer(l.group);
    if (l.ji === ji) {
      l.group.addTo(map);
      if (l.latlngs.length > 1) map.fitBounds(L.latLngBounds(l.latlngs).pad(0.15));
    }
  });
  document.querySelectorAll('.journey').forEach(el => el.classList.remove('selected'));
  const card = document.querySelector(`.journey[data-ji="${ji}"]`);
  if (card) { card.classList.add('selected'); card.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); }
}


// ==========================================
// 3. 폼 검색 및 길찾기 API 연동
// ==========================================
let debounceTimers = {};
function swapStops() {
  const fi = document.getElementById('from-input'), ti = document.getElementById('to-input');
  const fid = document.getElementById('from-stop-id'), tid = document.getElementById('to-stop-id');
  const tt = fi.value, td = fid.value;
  fi.value = ti.value; fid.value = tid.value;
  ti.value = tt; tid.value = td;
}

function setupAutocomplete(inputId, dropdownId, hiddenId) {
  const inp = document.getElementById(inputId), dd = document.getElementById(dropdownId), hid = document.getElementById(hiddenId);
  inp.addEventListener('input', () => {
    hid.value = ''; clearTimeout(debounceTimers[inputId]);
    const q = inp.value.trim();
    if (!q) { dd.style.display = 'none'; return; }
    debounceTimers[inputId] = setTimeout(async () => {
      try {
        const res = await fetch('/api/search?q=' + encodeURIComponent(q));
        const data = await res.json();
        dd.innerHTML = '';
        if (!data.length) { dd.style.display = 'none'; return; }
        data.forEach(s => {
          const el = document.createElement('div'); el.className = 'stop-item';
          const typeBadge = s.location_type === 1 ? '<span class="badge">철도</span>' : '<span class="badge bus">버스</span>';
          const lines = (s.lines || []).slice(0, 4).join(', ') + (s.lines?.length > 4 ? '…' : '');
          el.innerHTML = `<div class="name">${typeBadge}${s.name}</div><div class="meta">${lines || '노선 정보 없음'} · ${s.stop_id}</div>`;
          el.addEventListener('click', () => { inp.value = s.name; hid.value = s.stop_id; dd.style.display = 'none'; });
          dd.appendChild(el);
        });
        dd.style.display = 'block';
      } catch (e) {}
    }, 200);
  });
  document.addEventListener('click', e => { if (!inp.contains(e.target) && !dd.contains(e.target)) dd.style.display = 'none'; });
}
setupAutocomplete('from-input', 'from-dropdown', 'from-stop-id');
setupAutocomplete('to-input', 'to-dropdown', 'to-stop-id');

let showDebug = false;

async function doSearch() {
  const fromId = document.getElementById('from-stop-id').value;
  const toId = document.getElementById('to-stop-id').value;
  if (!fromId || !toId) { setStatus('출발지/도착지를 선택하세요.', true); return; }

  setStatus('⏳ 경로 탐색 중…');
  document.getElementById('search-btn').disabled = true;

  try {
    const exclude = ['ex-train','ex-metro','ex-bus','ex-surcharge']
      .filter(id => document.getElementById(id).checked)
      .map(id => document.getElementById(id).value);

    const res = await fetch('/api/plan', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        from_id: fromId, to_id: toId,
        date: document.getElementById('dep-date').value,
        time: document.getElementById('dep-time').value,
        age: document.getElementById('age').value,
        optimize: document.getElementById('optimize').value,
        max_walk_km: parseFloat(document.getElementById('max-walk').value) || 0,
        walk_speed_kmh: parseFloat(document.getElementById('walk-speed').value) || 4.0,
        exclude,
      }),
    });
    const data = await res.json();
    if (data.error) { setStatus('오류: ' + data.error, true); return; }
    if (!data.journeys || !data.journeys.length) {
      setStatus('경로를 찾을 수 없습니다.');
      document.getElementById('journey-results').innerHTML = '<div class="empty">경로 없음</div>';
      return;
    }
    setStatus(`${data.journeys.length}개 경로 완료`);
    renderAll(data.journeys);
  } catch (e) {
    setStatus('통신 오류: ' + e.message, true);
  } finally {
    document.getElementById('search-btn').disabled = false;
  }
}

function setStatus(msg, err = false) {
  const el = document.getElementById('status');
  el.textContent = msg; el.className = err ? 'error' : '';
}

function renderAll(journeys) {
  clearMapLayers(); currentJi = -1;
  journeys.forEach((j, ji) => addJourneyToMap(j, ji, false));

  const resultsContainer = document.getElementById('journey-results');
  resultsContainer.innerHTML = `<div style="font-size:11px;color:#999;text-align:right;margin-bottom:10px;"><span class="toggle-debug" onclick="toggleDebug()">디버그 정보 보기</span></div>`;

  journeys.forEach((j, ji) => {
    const color = JOURNEY_COLORS[ji % JOURNEY_COLORS.length];
    const fare = j.fare != null ? j.fare.toLocaleString() + '원' : '요금 미계산';
    const xfer = j.num_transfers ? `환승 ${j.num_transfers}회` : '직통';
    const totalKm = j.legs.reduce((s, l) => s + (l.distance_km || 0), 0);
    const kmStr = totalKm > 0.01 ? `${totalKm.toFixed(1)}km` : '';

    const strip = j.legs.map(leg => {
      if (leg.mode === 'transfer') return `<span class="leg-arrow">→</span>`;
      return `<span class="leg-chip" style="background:${legRouteColor(leg)}">${legLabel(leg)}</span>`;
    }).join('');

    const legsHtml = j.legs.map((leg, li) => {
      const isXfer = leg.mode === 'transfer';
      const hsign = (!isXfer && leg.headsign) ? `<span style="color:#888;font-size:11px"> → ${leg.headsign}행</span>` : '';
      const routeTag = (!isXfer && leg.route_name) ? `<span style="font-weight:600;color:#333">${leg.route_name}</span> ` : '';

      const fromClick = `<span class="stop-link" onclick="event.stopPropagation(); showStopInfo('${leg.from_id}', '${leg.from_name}')">${leg.from_name}</span>`;
      const toClick = `<span class="stop-link" onclick="event.stopPropagation(); showStopInfo('${leg.to_id}', '${leg.to_name}')">${leg.to_name}</span>`;

      let interHtml = '';
      if (!isXfer && (leg.intermediate_stops || []).length > 0) {
        const uid = `inter-${ji}-${li}`;
        const items = leg.intermediate_stops.map(s =>
          `<span class="inter-stop stop-link" onclick="event.stopPropagation(); showStopInfo('${s.stop_id || ''}', '${s.name}')">${s.name}</span>`
        ).join('');
        interHtml = `<div class="inter-toggle" onclick="event.stopPropagation(); document.getElementById('${uid}').classList.toggle('open')">▸ 중간 정류장 ${leg.intermediate_stops.length}개</div><div class="inter-list" id="${uid}">${items}</div>`;
      }

      return `<div class="leg-detail">
        <div class="leg-icon" style="background:${legRouteColor(leg)};color:#fff">${legLabel(leg)}</div>
        <div class="leg-body">
          <div class="stops">${routeTag}${fromClick} → ${toClick}${hsign}</div>
          <div class="times">${secToHHMM(leg.dep_sec)} → ${secToHHMM(leg.arr_sec)} (${Math.round((leg.arr_sec - leg.dep_sec) / 60)}분)${leg.distance_km > 0.01 ? ` · ${leg.distance_km.toFixed(1)}km` : ''}</div>
          ${interHtml}
          <div class="debug">trip=${leg.trip_id || '-'}<br>${leg.from_id} → ${leg.to_id}</div>
        </div>
      </div>`;
    }).join('');

    // 요금 breakdown 디버그 블록
    let fareDebugHtml = '';
    if (j.fare_breakdown && j.fare_breakdown.breakdowns.length > 0) {
      const rows = j.fare_breakdown.breakdowns.map(b => {
        const parts = [];
        if (b.base_fare)           parts.push(`기본 ${b.base_fare.toLocaleString()}원`);
        if (b.distance_surcharge)  parts.push(`거리할증 +${b.distance_surcharge.toLocaleString()}원`);
        if (b.special_surcharge)   parts.push(`특별할증 +${b.special_surcharge.toLocaleString()}원`);
        if (b.discount_applied)    parts.push(`할인 −${b.discount_applied.toLocaleString()}원`);
        return `<tr><td>${b.segment_label}</td><td>${parts.join(' / ')}</td><td><b>${b.subtotal.toLocaleString()}원</b></td></tr>`;
      }).join('');
      fareDebugHtml = `<div class="debug fare-debug">
        <table class="fare-table">
          <thead><tr><th>구간</th><th>내역</th><th>소계</th></tr></thead>
          <tbody>${rows}</tbody>
          <tfoot><tr><td colspan="2">합계</td><td><b>${j.fare.toLocaleString()}원</b></td></tr></tfoot>
        </table></div>`;
    }

    const card = document.createElement('div');
    card.className = 'journey'; card.dataset.ji = ji; card.style.setProperty('--jcolor', color);
    card.innerHTML = `<div class="journey-header"><div class="jh-dot" style="background:${color}"></div>
      <span class="jh-time">${durStr(j.total_sec)}</span><span class="jh-xfer">${xfer}</span>${kmStr ? `<span class="jh-km">${kmStr}</span>` : ''}
      <span class="jh-clock">${secToHHMM(j.dep_sec)} → ${secToHHMM(j.arr_sec)}</span><span class="jh-fare">${fare}</span></div>
      <div class="legs-strip">${strip}</div>${legsHtml}${fareDebugHtml}`;
    card.addEventListener('click', () => showJourney(ji));
    resultsContainer.appendChild(card);
  });
  showJourney(0);

  // 뷰 초기화 (검색 시 목록 뷰 복귀)
  document.getElementById('detail-view').style.display = 'none';
  document.getElementById('journey-results').style.display = 'block';
}

function toggleDebug() {
  showDebug = !showDebug;
  document.querySelectorAll('.debug').forEach(el => el.style.display = showDebug ? 'block' : 'none');
  document.querySelectorAll('.fare-debug').forEach(el => el.style.display = showDebug ? 'block' : 'none');
  document.querySelector('.toggle-debug').textContent = '디버그 정보 ' + (showDebug ? '숨기기' : '보기');
}
document.getElementById('dep-time').addEventListener('keydown', e => { if (e.key === 'Enter') doSearch(); });


// ==========================================
// 4. 지도 바운드 기반 정류장 로딩 (실제 연동)
// ==========================================
const MIN_ZOOM_FOR_STOPS = 14;
let mapStopsLayer = L.layerGroup().addTo(map);

map.on('moveend', () => {
  if (map.getZoom() >= MIN_ZOOM_FOR_STOPS) {
    fetchStopsInBounds();
  } else {
    mapStopsLayer.clearLayers();
  }
});

async function fetchStopsInBounds() {
  const bounds = map.getBounds();
  const max_lat = bounds.getNorth();
  const min_lat = bounds.getSouth();
  const max_lon = bounds.getEast();
  const min_lon = bounds.getWest();

  try {
    const res = await fetch(`/api/stops_in_bounds?min_lat=${min_lat}&max_lat=${max_lat}&min_lon=${min_lon}&max_lon=${max_lon}`);
    if (!res.ok) throw new Error('API 호출 실패');
    
    const stops = await res.json();
    mapStopsLayer.clearLayers();
    
    stops.forEach(stop => {
      const color = stop.type === 1 ? '#1a56db' : '#137333';
      const marker = L.circleMarker([stop.lat, stop.lon], {
        radius: 5, color: '#fff', weight: 2, fillColor: color, fillOpacity: 0.9
      });
      
      marker.on('click', () => showStopInfo(stop.stop_id, stop.name));
      marker.bindTooltip(stop.name, { direction: 'top', offset: [0, -5] });
      mapStopsLayer.addLayer(marker);
    });
  } catch (error) {
    console.error("정류장 목록 호출 오류:", error);
  }
}

// ==========================================
// 5. 사이드바 상세 패널 전환 및 상세 정보 API 연동
// ==========================================
function goBackToResults() {
  document.getElementById('detail-view').style.display = 'none';
  document.getElementById('journey-results').style.display = 'block';
  
  if (routeLayerGroup) {
    map.removeLayer(routeLayerGroup);
    routeLayerGroup = null;
  }
  if (currentJi !== -1) showJourney(currentJi);
}

// ── [정류장 상세: /api/stop_info] ──
async function showStopInfo(stopId, stopName) {
    document.getElementById('journey-results').style.display = 'none';
    const detailView = document.getElementById('detail-view');
    const detailContent = document.getElementById('detail-content');
    detailView.style.display = 'block';
  
    detailContent.innerHTML = `
      <div class="detail-header">
        <h2>${stopName}</h2>
        <p>정류장 ID: ${stopId || '정보 없음'}</p>
      </div>
      <div class="detail-content">
        <h3>도착 예정 / 시간표</h3>
        <ul id="sidebar-timetable-list" class="timetable-list">
          <li style="justify-content:center; color:#888;">데이터를 불러오는 중...</li>
        </ul>
      </div>
    `;
  
    try {
      const res = await fetch(`/api/stop_info?stop_id=${stopId}`);
      if (!res.ok) throw new Error('정류장 정보 호출 실패');
      const data = await res.json();
      
      // 정류장 이름 업데이트
      if (data.name) document.querySelector('.detail-header h2').textContent = data.name;
  
      // 💡 핵심 수정: 서버가 내려준 노선 정보에서 route_color 추출하여 딕셔너리(Map) 생성
      const dynamicRouteColors = {};
      if (data.routes) {
        data.routes.forEach(r => {
          if (r.route_color) {
            // GTFS 색상 규격에는 #이 없으므로 추가
            dynamicRouteColors[r.route_id] = '#' + r.route_color;
          }
        });
      }
  
      const listEl = document.getElementById('sidebar-timetable-list');
      listEl.innerHTML = '';
  
      if (!data.arrivals || data.arrivals.length === 0) {
        listEl.innerHTML = '<li style="justify-content:center; color:#888;">도착 예정 정보가 없습니다.</li>';
        return;
      }
  
      data.arrivals.forEach(arr => {
        const li = document.createElement('li');
        li.className = 'clickable-route';
        li.onclick = () => showRouteInfo(arr.route_id, arr.route_name, arr.trip_id);
        
        // 💡 우선순위: 1. 서버 API 색상 -> 2. 프론트엔드 하드코딩 색상 -> 3. 기본값(#333)
        const routeColor = dynamicRouteColors[arr.route_id] || ROUTE_COLORS[arr.route_name] || '#333';
        const headsignText = arr.headsign ? `${arr.headsign}행` : '종점행';
        
        li.innerHTML = `
          <div>
            <span class="route-badge" style="background-color: ${routeColor}">${arr.route_name || arr.route_id}</span> 
            <span>${headsignText}</span>
          </div>
          <div class="arr-time">${secToHHMM(arr.arrival_sec)}</div>
        `;
        listEl.appendChild(li);
      });
  
    } catch (error) {
      document.getElementById('sidebar-timetable-list').innerHTML = 
        `<li style="justify-content:center; color:#d32f2f;">오류가 발생했습니다.</li>`;
      console.error(error);
    }
  }

// ── [노선/트립 상세: /api/route_info] ──
let routeLayerGroup = null; 

async function showRouteInfo(routeId, routeName, tripId = '') {
  document.getElementById('journey-results').style.display = 'none';
  const detailView = document.getElementById('detail-view');
  const detailContent = document.getElementById('detail-content');
  detailView.style.display = 'block';

  detailContent.innerHTML = `
    <div class="detail-header">
      <h2>${routeName || routeId}</h2>
      <p>Route ID: ${routeId} ${tripId ? `| Trip ID: ${tripId}` : ''}</p>
    </div>
    <div class="detail-content">
      <h3>정차 구간 및 시간표</h3>
      <div id="sidebar-route-stops" style="padding-top:10px; color:#888;">노선 경로를 불러오는 중...</div>
    </div>
  `;

  if (routeLayerGroup) map.removeLayer(routeLayerGroup);
  routeLayerGroup = L.layerGroup().addTo(map);

  try {
    const res = await fetch(`/api/route_info?route_id=${routeId}&trip_id=${tripId}`);
    if (!res.ok) throw new Error('노선 정보 호출 실패');
    const data = await res.json();

    const routeColor = data.route_color ? '#' + data.route_color : (ROUTE_COLORS[data.route_name] || '#1a56db');
    const routeStops = data.stops || [];
    
    // 유효한 위경도가 있는 정류장들만 필터링
    const latlngs = routeStops.filter(s => s.lat && s.lon).map(s => [s.lat, s.lon]);
    
    if (latlngs.length > 0) {
      L.polyline(latlngs, { color: routeColor, weight: 5, opacity: 0.8 }).addTo(routeLayerGroup);
      map.fitBounds(L.latLngBounds(latlngs).pad(0.2));
    }

    const stopsListEl = document.getElementById('sidebar-route-stops');
    stopsListEl.innerHTML = '';
    
    if (routeStops.length === 0) {
      stopsListEl.innerHTML = '정차 구간 데이터가 없습니다.';
      return;
    }

    routeStops.forEach((stop) => {
      if (stop.lat && stop.lon) {
        L.circleMarker([stop.lat, stop.lon], {
          radius: 4, color: routeColor, fillColor: '#fff', weight: 2, fillOpacity: 1
        }).bindTooltip(stop.name).addTo(routeLayerGroup);
      }

      // 도착 시간이 없으면 출발 시간 표기
      const timeSec = stop.arr_sec != null ? stop.arr_sec : stop.dep_sec;
      
      const div = document.createElement('div');
      div.className = 'timeline-item';
      div.innerHTML = `
        <div class="timeline-dot" style="border-color: ${routeColor};"></div>
        <div class="timeline-time">${secToHHMM(timeSec)}</div>
        <div class="timeline-content stop-link" onclick="showStopInfo('${stop.stop_id}', '${stop.name}')">${stop.name}</div>
      `;
      stopsListEl.appendChild(div);
    });

  } catch (error) {
    document.getElementById('sidebar-route-stops').innerHTML = `<span style="color:#d32f2f;">오류가 발생했습니다.</span>`;
    console.error(error);
  }
}