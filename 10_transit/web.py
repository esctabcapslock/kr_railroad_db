#!/usr/bin/env python3
"""
10_transit/web.py — 길찾기 & 노선 탐색 디버그 웹 서버
"""
from __future__ import annotations
import sys
import json
import threading
import mimetypes
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

_HERE = Path(__file__).parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from router import Router
from models import OptimizeMode

PORT = 8765

# 정적 파일 MIME 타입 보장
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/javascript", ".js")

_router: Router | None = None
_load_lock = threading.Lock()

def get_router() -> Router:
    global _router
    with _load_lock:
        if _router is None:
            print("Loading transit data…", flush=True)
            _router = Router()
            print("Ready.", flush=True)
    return _router

def current_sec_since_midnight() -> int:
    now = datetime.now()
    return now.hour * 3600 + now.minute * 60 + now.second

# Helper: Journey to Dict
def _journey_to_dict(j, td) -> dict:
    legs = []
    for leg in j.legs:
        s_from = td.stops.get(leg.from_stop_id)
        s_to   = td.stops.get(leg.to_stop_id)
        legs.append({
            "mode":        leg.mode,
            "route_id":    leg.route_id,
            "route_name":  td.route_name.get(leg.route_id or "", ""),
            "headsign":    td.trip_headsign.get(leg.trip_id or "", ""),
            "trip_id":     leg.trip_id,
            "line_uid":    leg.line_uid,
            "service_type": leg.service_type,
            "route_color": td.route_color.get(leg.route_id or "", ""),
            "from_id":     leg.from_stop_id,
            "from_name":   s_from.name if s_from else leg.from_stop_id,
            "from_lat":    s_from.lat  if s_from else None,
            "from_lon":    s_from.lon  if s_from else None,
            "to_id":       leg.to_stop_id,
            "to_name":     s_to.name   if s_to   else leg.to_stop_id,
            "to_lat":      s_to.lat    if s_to   else None,
            "to_lon":      s_to.lon    if s_to   else None,
            "dep_sec":     leg.departure_sec,
            "arr_sec":     leg.arrival_sec,
            "distance_km": leg.distance_km,
            "intermediate_stops": leg.intermediate_stops,
        })
    fare_bd = None
    if j.fare_breakdown:
        fb = j.fare_breakdown
        fare_bd = {
            "payment_method": fb.payment_method,
            "age": fb.age,
            "breakdowns": [
                {
                    "segment_label": b.segment_label,
                    "base_fare": b.base_fare,
                    "distance_surcharge": b.distance_surcharge,
                    "special_surcharge": b.special_surcharge,
                    "discount_applied": b.discount_applied,
                    "subtotal": b.subtotal,
                } for b in fb.breakdowns
            ],
        }
    return {
        "dep_sec": j.departure_sec,
        "arr_sec": j.arrival_sec,
        "total_sec": j.total_time_sec,
        "num_transfers": j.num_transfers,
        "fare": j.total_fare,
        "fare_breakdown": fare_bd,
        "legs": legs,
    }

class Handler(BaseHTTPRequestHandler):
    def _send_json(self, data, status: int = 200):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", len(body))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        path   = parsed.path

        # 1. API 엔드포인트 처리
        if path.startswith("/api/"):
            qs = parse_qs(parsed.query)
            try:
                if path == "/api/search":
                    q = qs.get("q", [""])[0].strip()
                    if not q:
                        return self._send_json([])
                    candidates = get_router().search_stops(q, limit=12)
                    self._send_json([
                        {
                            "stop_id": c.stop_id, "name": c.name, "lat": c.lat, "lon": c.lon,
                            "location_type": c.location_type, "lines": c.lines
                        } for c in candidates
                    ])
                    return

                

                elif path == "/api/stops_in_bounds":
                    min_lat = float(qs.get("min_lat", [0])[0])
                    max_lat = float(qs.get("max_lat", [0])[0])
                    min_lon = float(qs.get("min_lon", [0])[0])
                    max_lon = float(qs.get("max_lon", [0])[0])
                    
                    td = get_router().td
                    res = []
                    for sid, stop in td.stops.items():
                        if min_lat <= stop.lat <= max_lat and min_lon <= stop.lon <= max_lon:
                            res.append({"stop_id": sid, "name": stop.name, "lat": stop.lat, "lon": stop.lon, "type": stop.location_type})
                            if len(res) >= 1000:  # 브라우저 렌더링 부하 방지
                                break
                    self._send_json(res)
                    return

                elif path == "/api/stop_info":
                    stop_id = qs.get("stop_id", [""])[0]
                    td = get_router().td
                    if stop_id not in td.stops:
                        return self._send_json({"error": "Stop not found"}, 404)
                    
                    rids = td.routes_by_stop.get(stop_id, [])
                    routes_data = [{
                        "route_id": r, 
                        "route_name": td.route_name.get(r, ""),
                        "route_color": td.route_color.get(r, "")
                    } for r in rids]
                    
                    # 도착 예정 정보 (간단한 스캔)
                    arrivals = []
                    now_sec = current_sec_since_midnight()
                    
                    # 노선별로 트립 수집 (최대 5개씩만 스캔하여 속도 최적화)
                    route_trips = {rid: [] for rid in rids}
                    for tid, rid in td.trip_route.items():
                        if rid in route_trips:# and len(route_trips[rid]) < 10:
                            route_trips[rid].append(tid)

                    for rid, tids in route_trips.items():
                        for tid in tids:
                            sts = td.stop_times.get(tid, [])
                            for st in sts:
                                if st.stop_id == stop_id:
                                    arrivals.append({
                                        "route_id": rid, "route_name": td.route_name.get(rid, ""),
                                        "trip_id": tid, "arrival_sec": st.arrival_sec,
                                        "headsign": td.trip_headsign.get(tid, "")
                                    })
                                    break
                    
                    # 시간순 정렬 후 현재 시점 이후만 필터링 (과거 데이터면 전체 반환)
                    arrivals.sort(key=lambda x: x["arrival_sec"])
                    # upcoming = [a for a in arrivals if a["arrival_sec"] >= now_sec - 1800][:20]
                    # if not upcoming: upcoming = arrivals[:20]
                    upcoming = arrivals

                    self._send_json({
                        "stop_id": stop_id, "name": td.stops[stop_id].name,
                        "routes": routes_data, "arrivals": upcoming
                    })
                    return

                elif path == "/api/route_info":
                    route_id = qs.get("route_id", [""])[0]
                    trip_id = qs.get("trip_id", [""])[0]
                    td = get_router().td

                    if not trip_id:
                        for tid, rid in td.trip_route.items():
                            if rid == route_id:
                                trip_id = tid; break
                                
                    if not trip_id:
                        return self._send_json({"error": "No trips found"}, 404)

                    sts = td.stop_times.get(trip_id, [])
                    stops_data = []
                    for st in sts:
                        s = td.stops.get(st.stop_id)
                        if s:
                            stops_data.append({
                                "stop_id": st.stop_id, "name": s.name, "lat": s.lat, "lon": s.lon,
                                "arr_sec": st.arrival_sec, "dep_sec": st.departure_sec
                            })
                    self._send_json({
                        "route_id": route_id, 
                        "route_name": td.route_name.get(route_id, ""),
                        "route_color": td.route_color.get(route_id, ""),
                        "trip_id": trip_id, 
                        "stops": stops_data
                    })
                    return

            except Exception as e:
                import traceback; traceback.print_exc()
                return self._send_json({"error": str(e)}, 500)

        # 2. 정적 파일 호스팅 (index.html, style.css, app.js)
        if path == "/":
            path = "/index.html"
            
        static_path = _HERE / "static" / path.lstrip("/")
        if static_path.exists() and static_path.is_file():
            mime, _ = mimetypes.guess_type(static_path)
            self.send_response(200)
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.end_headers()
            self.wfile.write(static_path.read_bytes())
        else:
            self.send_error(404)

    def do_POST(self):
        if urlparse(self.path).path != "/api/plan":
            return self.send_error(404)

        length = int(self.headers.get("Content-Length", 0))
        body   = json.loads(self.rfile.read(length))

        try:
            r = get_router()
            dep_dt = datetime.strptime(f"{body['date']} {body['time']}", "%Y-%m-%d %H:%M")
            max_walk_km = float(body.get("max_walk_km", 0))
            max_walk_m  = max_walk_km * 1000 if max_walk_km > 0 else float("inf")
            walk_speed_kmh = float(body.get("walk_speed_kmh", 4.0))
            walk_speed_mps = walk_speed_kmh / 3.6

            exclude = set(body.get("exclude", []))

            journeys = r.plan_journey(
                from_stop_id=body["from_id"],
                to_stop_id=body["to_id"],
                departure_datetime=dep_dt,
                age=body.get("age", "adult"),
                optimize=OptimizeMode(body.get("optimize", "fastest")),
                max_walk_m=max_walk_m,
                walk_speed_mps=walk_speed_mps,
                exclude=exclude,
            )
            self._send_json({"journeys": [_journey_to_dict(j, r.td) for j in journeys]})
        except Exception as e:
            self._send_json({"error": str(e)}, 500)

def main():
    print(f"Starting server on http://localhost:{PORT}", flush=True)
    threading.Thread(target=get_router, daemon=True).start()
    server = HTTPServer(("localhost", PORT), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n서버 종료.")

if __name__ == "__main__":
    main()