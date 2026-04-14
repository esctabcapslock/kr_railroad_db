"""
join_osm.py — stop_korail.csv / stop_metro.csv 각 역에 OSM railway=station 노드 매칭

Disambiguation 전략:
  metro  : ① 노드 ref 태그 == 역코드
           ② stop_area name에 노선 alias/노선명 포함
           ③ stop_area 멤버 stop의 route relation 이름으로 노선 확인
           ④ stop_area name이 다른 노선 용어 포함 → 제외 (negative)
  korail : ① 노드 ref:KROIS == 역명코드
           ② stop_area positive 필터 (공유 역 오탈락 방지로 negative 생략)

실행: uv run python join_osm.py  (02_join_osm_railway_station/ 디렉토리 안에서)
출력: data/stop_korail_osm.csv, data/stop_metro_osm.csv
"""

import csv
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import osmium as o

# ── 경로 상수 ──────────────────────────────────────────────────────────────────
PBF_PATH        = Path("./01_get_pbf/data/kr_rail_filtered.osm.pbf")
KORAIL_CSV      = Path("./00_raw_data/data/stop_korail.csv")
METRO_CSV       = Path("./00_raw_data/data/stop_metro.csv")
LINE_METRO_CSV  = Path("./00_raw_data/data/line_metro.csv")
LINE_CSV        = Path("./00_raw_data/data/line.csv")
OUT_DIR         = Path("./02_join_osm_railway_station/data")

# ── 지역 좌표 범위 (lat_min, lat_max, lon_min, lon_max) ────────────────────────
# 수도권: 1호선 신창(36.6)~소요산(37.9), 경강선 여주(37.3) 포함
REGION_BBOX: dict[str, tuple[float, float, float, float]] = {
    "수도권": (36.5, 38.3, 126.2, 128.1),
    "부산":   (34.9, 35.5, 128.7, 129.4),
    "대구":   (35.6, 36.1, 128.3, 128.9),
    "대전":   (36.1, 36.5, 127.2, 127.6),
    "광주":   (35.0, 35.4, 126.7, 127.1),
}

# ── metro 전용 operator (korail 매칭에서 제외) ────────────────────────────────
METRO_ONLY_OPERATORS: frozenset[str] = frozenset({
    # 서울·수도권 순수 도시철도
    "서울교통공사",
    "(주)서울시메트로9호선", "서울시메트로9호선",
    "(주)우진메트로", "우진메트로",
    "로템SRS", "김포골드라인SRS",
    "용인에버라인운영(주)",
    "남양주도시공사", "(주)스카이레일",
    # 인천 도시철도 (인천1호선·2호선 → stop_metro.csv)
    "인천교통공사",
    # 지방 도시철도
    "부산교통공사", "(주)부산김해경전철운영", "부산김해경전철",
    "대구교통공사", "대전교통공사", "광주도시철도공사",
    # ── 아래 항목은 stop_korail.csv에 등재된 노선의 operator이므로 제외 ──
    # 공항철도주식회사  → KR322 인천국제공항선
    # 서해철도주식회사  → KR321 서해선(대곡~원시)
    # 지티엑스에이운영주식회사 → KR327 GTX-A
    # 네오트랜스        → KR320 신분당선 (일부 구간)
})

# route relation 이름에 이 키워드가 포함되면 metro 노선으로 판단
METRO_ROUTE_KEYWORDS: tuple[str, ...] = ("수도권 전철", "도시철도", "경전철")

# ── 지역 → OSM operator 매핑 (최후 fallback) ───────────────────────────────────
REGION_OPERATORS: dict[str, set[str]] = {
    "수도권": {
        "서울교통공사", "한국철도공사", "공항철도주식회사",
        "(주)서울시메트로9호선", "서울시메트로9호선",
        "(주)우진메트로", "우진메트로",
        "네오트랜스", "네오트랜스주식회사", "(주)네오트랜스",
        "로템SRS", "서해철도주식회사", "김포골드라인SRS",
        "지티엑스에이운영주식회사", "용인에버라인운영(주)",
        "남양주도시공사", "(주)스카이레일",
        "",
    },
    "부산": {"부산교통공사", "(주)부산김해경전철운영", "부산김해경전철"},
    "대구": {"대구교통공사"},
    "대전": {"대전교통공사"},
    "광주": {"광주도시철도공사"},
}


# ── 데이터 클래스 ──────────────────────────────────────────────────────────────
@dataclass
class OSMNode:
    osm_id:       int
    lat:          float
    lon:          float
    osm_name:     str
    osm_name_ko:  str
    osm_operator: str
    osm_station:  str
    ref_krois:    str   # ref:KROIS 태그 (korail 역코드)
    ref:          str   # ref 태그 (metro 역코드, 골드라인 G109 등)
    railway_ref:  str   # railway:ref 태그 (korail 별명 disambiguation용)
    highspeed:    str   # highspeed 태그 ("yes" = 고속철도 전용 역)
    osm_type:     str   # "node" or "way"


@dataclass
class MatchResult:
    status: str                      # "matched" / "unmatched" / "ambiguous" / "skipped"
    node:   OSMNode | None = None
    nodes:  list[OSMNode] = field(default_factory=list)
    note:   str = ""


# ── 역 이름 정규화 ─────────────────────────────────────────────────────────────
def norm(name: str) -> str:
    """역 이름 정규화: 괄호·접두어·접미어·역 글자 제거 + 특수문자 통일"""
    name = name.strip()
    name = name.replace("·", ".")          # 가운뎃점(·) → 마침표 통일
    name = re.sub(r"\([^)]*\)", "", name)
    name = re.sub(r"^지하\s+", "", name)
    name = re.sub(r"\s+\d+호선\s*$", "", name)
    name = re.sub(r"\s+GTX[-A-Z]*\s*$", "", name, flags=re.I)
    name = re.sub(r"\s+기차역\s*$", "", name)
    name = name.strip().rstrip("역").strip()
    return name


# ── alias 로드 ─────────────────────────────────────────────────────────────────
def load_aliases(csv_path: Path) -> dict[str, list[str]]:
    """노선명 → alias 목록 (line_metro.csv / line.csv 공용)"""
    result: dict[str, list[str]] = {}
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            name  = (row.get("name") or "").strip()
            alias = (row.get("alias") or "").strip()
            if not name:
                continue
            result[name] = [a.strip() for a in alias.split(",") if a.strip()] if alias else []
    return result


# ── OSM 파서 ──────────────────────────────────────────────────────────────────
class OSMStationHandler(o.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.by_raw:   dict[str, list[OSMNode]] = defaultdict(list)
        self.by_norm:  dict[str, list[OSMNode]] = defaultdict(list)
        self.by_id:    dict[int, OSMNode]        = {}
        # # railway=stop (stop_position) 노드를 ref → [(name, node)] 로 별도 보관.
        # # 환승역에서 노선별 플랫폼을 구분할 때만 참조하며, 일반 후보 풀에는 포함하지 않음.
        # self.stop_pos_by_ref: dict[str, list[OSMNode]] = defaultdict(list)
        # stop_area / stop_area_group relations
        self.stop_areas: dict[int, dict] = {}   # rel_id → {tags, members}
        # route relations (type=route)
        self.routes: dict[int, dict] = {}       # rel_id → {tags, members}
        # 아래는 build_area_maps() 에서 채워짐
        self.node_to_areas:    dict[int, list[int]]  = defaultdict(list)
        self.node_area_refs:   dict[int, set[str]]   = defaultdict(set)
        self.node_area_names:  dict[int, list[str]]  = defaultdict(list)
        self.area_route_names: dict[int, set[str]]   = defaultdict(set)

    def node(self, n):
        rw = n.tags.get("railway", "")
        # # railway=stop (stop_position) 노드는 name + ref 태그가 모두 있을 때만 수집.
        # # 이는 환승역에서 노선별로 다른 ref를 가진 플랫폼 노드를 구분하기 위함.
        # # (예: 고속터미널 3호선 ref=339 / 7호선 ref=734 / 9호선 ref=923)
        # if rw == "stop":
        #     ref = n.tags.get("ref", "")
        #     name = n.tags.get("name", "")
        #     if ref and name and n.location.valid():
        #         entry = OSMNode(
        #             osm_id       = n.id,
        #             lat          = n.location.lat,
        #             lon          = n.location.lon,
        #             osm_name     = name,
        #             osm_name_ko  = n.tags.get("name:ko", ""),
        #             osm_operator = n.tags.get("operator", ""),
        #             osm_station  = n.tags.get("station", ""),
        #             ref_krois    = n.tags.get("ref:KROIS", ""),
        #             ref          = ref,
        #             railway_ref  = n.tags.get("railway:ref", ""),
        #             highspeed    = n.tags.get("highspeed", ""),
        #             osm_type     = "node",
        #         )
        #         self.stop_pos_by_ref[ref].append(entry)
        #         self.by_id[n.id] = entry
        #     return
        # # station / subway / halt / service_station / yard 노드 수집
        if rw not in {"station", "subway", "halt", "service_station", "yard"}:
            return
        name = n.tags.get("name", "")
        if not name or not n.location.valid():
            return
        entry = OSMNode(
            osm_id       = n.id,
            lat          = n.location.lat,
            lon          = n.location.lon,
            osm_name     = name,
            osm_name_ko  = n.tags.get("name:ko", ""),
            osm_operator = n.tags.get("operator", ""),
            osm_station  = n.tags.get("station", ""),
            ref_krois    = n.tags.get("ref:KROIS", ""),
            ref          = n.tags.get("ref", ""),
            railway_ref  = n.tags.get("railway:ref", ""),
            highspeed    = n.tags.get("highspeed", ""),
            osm_type     = "node",
        )
        self.by_raw[name].append(entry)
        self.by_norm[norm(name)].append(entry)
        self.by_id[n.id] = entry

    def way(self, w):
        rw = w.tags.get("railway", "")
        if rw not in {"station", "subway", "halt", "service_station"}:
            return
        name = w.tags.get("name", "")
        if not name:
            return
        # 무게중심 계산 (member 노드 좌표가 PBF에 없으면 NaN 처리)
        coords = [(nd.location.lon, nd.location.lat)
                  for nd in w.nodes if nd.location.valid()]
        lon = sum(c[0] for c in coords) / len(coords) if coords else float("nan")
        lat = sum(c[1] for c in coords) / len(coords) if coords else float("nan")
        entry = OSMNode(
            osm_id       = w.id,
            lat          = lat,
            lon          = lon,
            osm_name     = name,
            osm_name_ko  = w.tags.get("name:ko", ""),
            osm_operator = w.tags.get("operator", ""),
            osm_station  = w.tags.get("station", ""),
            ref_krois    = w.tags.get("ref:KROIS", ""),
            ref          = w.tags.get("ref", ""),
            railway_ref  = w.tags.get("railway:ref", ""),
            highspeed    = w.tags.get("highspeed", ""),
            osm_type     = "way",
        )
        self.by_raw[name].append(entry)
        self.by_norm[norm(name)].append(entry)
        self.by_id[w.id] = entry

    def relation(self, r):
        tags = dict(r.tags)
        typ  = tags.get("type", "")
        if typ == "public_transport":
            pt = tags.get("public_transport", "")
            if pt in {"stop_area", "stop_area_group"}:
                # node + way 멤버 모두 포함 (way 기반 역 건물도 추적)
                mbrs = [(m.ref, m.role, m.type) for m in r.members
                        if m.type in ("n", "w")]
                self.stop_areas[r.id] = {"tags": tags, "members": mbrs}
        elif typ == "route":
            rt = tags.get("route", "")
            if rt in {"subway", "light_rail", "train", "tram", "monorail"}:
                mbrs = [(m.ref, m.role, m.type) for m in r.members
                        if m.type in ("n", "w")]
                self.routes[r.id] = {"tags": tags, "members": mbrs}

    def build_area_maps(self) -> None:
        """apply_file() 완료 후 호출: node/way → stop_area 보조 맵 구축"""
        # osm_id → route relation의 식별 이름(name/name:ko/ref) 집합
        # node + way 멤버 모두 포함 → way 기반 역도 route_names 추적 가능
        node_route_names: dict[int, set[str]] = defaultdict(set)
        for route in self.routes.values():
            tags  = route["tags"]
            names = {v for k, v in tags.items()
                     if k in ("name", "name:ko", "ref") and v}
            for mid, _, _ in route["members"]:
                node_route_names[mid].update(names)
        self.node_route_names: dict[int, set[str]] = node_route_names

        for rel_id, area in self.stop_areas.items():
            tags = area["tags"]
            ref  = tags.get("ref", "")
            name = tags.get("name:ko") or tags.get("name", "")
            area_rnames: set[str] = set()
            for mid, _, _ in area["members"]:
                self.node_to_areas[mid].append(rel_id)
                area_rnames.update(node_route_names.get(mid, set()))
                if ref:
                    self.node_area_refs[mid].add(ref)
                if name:
                    self.node_area_names[mid].append(name)
            if area_rnames:
                self.area_route_names[rel_id] = area_rnames


# ── 매칭 헬퍼 ─────────────────────────────────────────────────────────────────
def _filter_by_region(candidates: list[OSMNode], region: str) -> list[OSMNode]:
    """지역 bbox 필터. bbox 밖 후보 제거. bbox 정의 없으면 원본 반환.
    결과가 0이어도 fallback 없이 빈 리스트 반환 — 다른 지역 노드로 잘못 매칭 방지.
    NaN 좌표(way 멤버 노드 미포함 PBF) 항목은 bbox 판정 불가 → 통과."""
    bbox = REGION_BBOX.get(region)
    if not bbox:
        return candidates
    lat_min, lat_max, lon_min, lon_max = bbox
    return [
        c for c in candidates
        if math.isnan(c.lat) or math.isnan(c.lon)          # 좌표 없음 → 판정 불가, 통과
        or (lat_min <= c.lat <= lat_max and lon_min <= c.lon <= lon_max)
    ]


def _narrow(candidates: list[OSMNode], station_type: str, operator: str) -> list[OSMNode]:
    # operator 필터 먼저: 동일 이름 역에서 KORAIL vs SRT 같은 운영사 구분이 우선
    # (station_type 먼저 적용하면 KORAIL subway 노드가 non-KORAIL train 노드에 밀림)
    if operator:
        f = [c for c in candidates if c.osm_operator == operator]
        if f:
            candidates = f
    if station_type:
        f = [c for c in candidates if c.osm_station == station_type]
        if f:
            candidates = f
    return candidates


def _to_result(candidates: list[OSMNode]) -> MatchResult:
    if not candidates:
        return MatchResult(status="unmatched")
    if len(candidates) == 1:
        return MatchResult(status="matched", node=candidates[0])
    note = ";".join(f"{c.osm_id}:{c.osm_operator}" for c in candidates)
    return MatchResult(status="ambiguous", nodes=candidates, note=note)


def _filter_by_area(
    candidates: list[OSMNode],
    handler: OSMStationHandler,
    ref: str,
    aliases: list[str],
    line_name: str = "",
    all_line_terms: frozenset[str] = frozenset(),
) -> list[OSMNode]:
    """route/stop_area 정보로 후보 축소.

    1) ref(역코드) 매칭
    2) stop_area name에 타깃 노선 용어 포함 — positive
    3) 노드가 직접 속한 route relation 이름으로 타깃 노선 확인 — 환승역 핵심
    4) stop_area를 경유한 route relation 이름으로 타깃 노선 확인
    5) stop_area name이 다른 노선 용어만 포함 → 제외 — negative
    """
    target_terms = set(aliases)
    if line_name:
        target_terms.add(line_name)

    # 1) stop_area ref == 역코드
    if ref:
        ref_matched = [c for c in candidates if ref in handler.node_area_refs.get(c.osm_id, set())]
        if ref_matched:
            return ref_matched

    # 2) positive: stop_area name에 타깃 노선 용어 포함
    if target_terms:
        pos = [
            c for c in candidates
            if any(
                term in aname
                for aname in handler.node_area_names.get(c.osm_id, [])
                for term in target_terms
            )
        ]
        if pos:
            return pos

    # 3) 노드가 직접 속한 route relation 이름으로 타깃 노선 확인
    #    (환승역에서 stop_area 경유 없이 route 멤버십으로 직접 구분 — 가장 신뢰도 높음)
    if target_terms:
        direct_route = [
            c for c in candidates
            if any(
                term in rname
                for rname in handler.node_route_names.get(c.osm_id, set())
                for term in target_terms
            )
        ]
        if direct_route:
            return direct_route

    # 4) stop_area를 경유하는 route relation 이름으로 타깃 노선 확인
    #    양방향 포함: term ⊆ rname (일반) 또는 rname ⊆ term (rname이 축약어일 때)
    #    예) '공항철도'(OSM route) ⊆ '인천공항철도'(alias) → 공항철도 서울역 정확 매칭
    #    rname 최소 3자: 'A' 같은 단일 문자 오매칭 방지
    if target_terms:
        route_matched = [
            c for c in candidates
            if any(
                term in rname or (len(rname) >= 3 and rname in term)
                for area_id in handler.node_to_areas.get(c.osm_id, [])
                for rname in handler.area_route_names.get(area_id, set())
                for term in target_terms
            )
        ]
        if route_matched:
            return route_matched

    # 5) negative: stop_area name이 다른 노선 용어를 포함하는 후보 제외
    if all_line_terms and target_terms:
        other_terms = all_line_terms - target_terms
        not_tagged_other = [
            c for c in candidates
            if not any(
                term in aname
                for aname in handler.node_area_names.get(c.osm_id, [])
                for term in other_terms
            )
        ]
        if not_tagged_other:
            return not_tagged_other

    return candidates


# ── korail 매칭 ───────────────────────────────────────────────────────────────
def match_korail(
    name: str,
    역명코드: str,
    노선명: str,
    handler: OSMStationHandler,
    korail_aliases: dict[str, list[str]],
    all_line_terms: frozenset[str],
    별명: str = "",
    est_lat: float | None = None,
    est_lon: float | None = None,
    max_radius_km: float = float("inf"),
) -> MatchResult:
    aliases    = korail_aliases.get(노선명, []) or korail_aliases.get(노선명.replace(" ", ""), [])
    norm_name  = norm(name)
    # 별명은 콤마 구분 다중값 허용: "판교(경기),신판교" → ['판교(경기)', '신판교']
    별명_list: list[str] = [b.strip() for b in 별명.split(",") if b.strip()]

    def _pos_filter(candidates: list[OSMNode]) -> list[OSMNode]:
        """위치 힌트가 있을 때 최대 역간거리 이내 후보만 통과.
        NaN 좌표(way 등 좌표 미확정)는 거리 계산 불가 → 통과."""
        if est_lat is None or est_lon is None:
            return candidates
        return [c for c in candidates
                if math.isnan(c.lat) or math.isnan(c.lon)   # 좌표 없음 → 판정 불가, 통과
                or haversine_km(est_lat, est_lon, c.lat, c.lon) <= max_radius_km]

    def _prefilter(candidates: list[OSMNode]) -> list[OSMNode]:
        """metro 노드 3단계 필터 — korail 일반열차 매칭에서 metro 노드 제거."""
        result = candidates

        # 1) metro 전용 operator 제거
        f = [c for c in result if c.osm_operator not in METRO_ONLY_OPERATORS]
        result = f if f else result

        # 2) station=subway/light_rail 이면서 metro 전용 operator인 노드 제거
        #    (경부선/1호선 공유역 station=subway + operator=한국철도공사 → 유지)
        #    (서해선/공항철도/GTX-A 노드 station=subway + operator≠한국철도공사이지만
        #     METRO_ONLY_OPERATORS에 없으므로 유지됨)
        f = [c for c in result
             if c.osm_station not in {"subway", "light_rail"}
             or c.osm_operator not in METRO_ONLY_OPERATORS]
        result = f if f else result

        # 3) "수도권 전철" 등 metro route에만 속한 노드 제거
        #    단, 현재 매칭 중인 노선명·별칭이 route 이름에 포함되면 제거 안 함.
        #    예) 수인선 매칭 중 → '수도권 전철 수인분당선' route는 정답 → 유지
        #        경부선 매칭 중 → '수도권 전철 1호선' route는 alias '1호선' 포함 → 유지
        #        서해선 매칭 중 → '수도권 전철 서해선' route → '서해선' 포함 → 유지
        line_terms_for_metro = {노선명} | set(aliases)

        def _is_metro_route(c: OSMNode) -> bool:
            routes: set[str] = set(handler.node_route_names.get(c.osm_id, set()))
            for area_id in handler.node_to_areas.get(c.osm_id, []):
                routes |= handler.area_route_names.get(area_id, set())
            if not any(kw in rn for kw in METRO_ROUTE_KEYWORDS for rn in routes):
                return False  # metro route 아님
            # metro route이지만 현재 노선과 일치하는 route가 있으면 정답 노드 → 유지
            if any(term in rn for term in line_terms_for_metro for rn in routes):
                return False
            # alias 미매칭이어도 한국철도공사 노드는 유지 (_filter_by_area가 최종 결정)
            if c.osm_operator not in METRO_ONLY_OPERATORS:
                return False
            return True

        f = [c for c in result if not _is_metro_route(c)]
        result = f if f else result

        return result

    def _resolve(candidates: list[OSMNode]) -> MatchResult:
        # ① 고속선 노선명이면 highspeed=yes 노드 우선
        #    (수서평택고속선 등 SRT/KTX 전용 역 vs 일반열차 공유역 구분)
        if "고속선" in 노선명:
            hs = [c for c in candidates if c.highspeed == "yes"]
            if hs:
                candidates = hs
                if len(candidates) == 1:
                    return MatchResult(status="matched", node=candidates[0])
        # ② stop_area positive/negative 필터 (negative 활성화 — 다른 노선 용어 제외)
        filtered = _filter_by_area(candidates, handler, ref="", aliases=aliases,
                                   line_name=노선명, all_line_terms=all_line_terms)
        if filtered:
            candidates = filtered
        if len(candidates) == 1:
            return MatchResult(status="matched", node=candidates[0])
        # ③ ref:KROIS 매칭
        if 역명코드:
            krois = [c for c in candidates if c.ref_krois == 역명코드]
            if len(krois) == 1:
                return MatchResult(status="matched", node=krois[0])
            if krois:
                candidates = krois
        return _to_result(_narrow(candidates, "train", "한국철도공사"))

    def _try_별명(candidates: list[OSMNode] | None = None) -> MatchResult | None:
        """별명(다중 콤마 구분) 으로 매칭 시도. 실패 시 None 반환.
        별명 후보에도 _pos_filter 적용 — 위치 범위 밖 동명 역 오매칭 방지."""
        if not 별명_list:
            return None
        if candidates:
            ref_matched = _pos_filter(
                [c for c in candidates if c.railway_ref in 별명_list]
            )
            if len(ref_matched) == 1:
                return MatchResult(status="matched", node=ref_matched[0])
        # 별명 각각으로 후보 수집 후 위치 필터 적용
        alias_cands: list[OSMNode] = []
        seen_ids: set[int] = set()
        for alias in 별명_list:
            norm_alias = norm(alias)
            for c in (handler.by_raw.get(alias, [])
                      or handler.by_raw.get(norm_alias, [])
                      or handler.by_norm.get(norm_alias, [])):
                if c.osm_id not in seen_ids:
                    alias_cands.append(c)
                    seen_ids.add(c.osm_id)
        alias_cands = _pos_filter(alias_cands)
        if len(alias_cands) == 1:
            return MatchResult(status="matched", node=alias_cands[0])
        return None

    # 후보 수집: raw 이름 우선 + '역' 접미사 변형만 norm 확장 (중복 제거)
    #   '서울'(경부선) vs '서울역'(공항철도/GTX-A) → norm 동일 → 확장 포함
    #   '김천' vs '김천(구미)' → norm 동일하지만 다른 역 → 제외
    #   규칙: by_norm 확장 후보는 osm_name.rstrip('역') == name 인 경우만 포함
    _seen_ids: set[int] = set()
    candidates: list[OSMNode] = []
    for _c in handler.by_raw.get(name, []):
        if _c.osm_id not in _seen_ids:
            candidates.append(_c)
            _seen_ids.add(_c.osm_id)
    if norm_name != name:
        for _c in handler.by_raw.get(norm_name, []):
            if _c.osm_id not in _seen_ids:
                candidates.append(_c)
                _seen_ids.add(_c.osm_id)
    for _c in handler.by_norm.get(norm_name, []):
        if _c.osm_id not in _seen_ids and _c.osm_name.rstrip("역").strip() == name:
            candidates.append(_c)
            _seen_ids.add(_c.osm_id)

    if not candidates:
        if alias_r := _try_별명():
            return alias_r
        return MatchResult(status="unmatched")

    # ▶ 위치 필터: 최대 역간거리 이내 후보만 사용
    candidates = _pos_filter(candidates)
    if not candidates:
        if alias_r := _try_별명():
            return alias_r
        return MatchResult(status="unmatched")

    # ▶ railway:ref == 별명 우선 매칭 — name 중복 역 오매칭 방지
    #   (경강선 판교/장항선 판교 등 동명 역에서 railway:ref로 즉시 확정)
    if 별명_list:
        ref_priority = _pos_filter(
            [c for c in candidates if c.railway_ref in 별명_list]
        )
        if len(ref_priority) == 1:
            return MatchResult(status="matched", node=ref_priority[0])

    # pre-filter: metro 노드 제거 (단일 후보도 검증)
    candidates = _prefilter(candidates)
    if not candidates:
        if alias_r := _try_별명():
            return alias_r
        return MatchResult(status="unmatched")

    if len(candidates) == 1:
        return MatchResult(status="matched", node=candidates[0])

    r = _resolve(candidates)
    if r.status == "matched":
        return r
    if alias_r := _try_별명(r.nodes if r.nodes else candidates):
        return alias_r
    return r


# ── metro 매칭 ────────────────────────────────────────────────────────────────
def match_metro(
    name: str,
    region: str,
    역코드: str,
    노선명: str,
    handler: OSMStationHandler,
    metro_aliases: dict[str, list[str]],
    all_line_terms: frozenset[str],
    est_lat: float | None = None,
    est_lon: float | None = None,
    max_radius_km: float = float("inf"),
) -> MatchResult:
    allowed_ops = REGION_OPERATORS.get(region, set())
    aliases     = metro_aliases.get(노선명, [])
    norm_name   = norm(name)

    def _pos_filter(candidates: list[OSMNode]) -> list[OSMNode]:
        """위치 힌트가 있을 때 최대 역간거리 이내 후보만 통과.
        NaN 좌표(way 요소 등) 후보는 거리 계산 불가 → 통과."""
        if est_lat is None or est_lon is None:
            return candidates
        return [c for c in candidates
                if math.isnan(c.lat) or math.isnan(c.lon)
                or haversine_km(est_lat, est_lon, c.lat, c.lon) <= max_radius_km]

    def _prefilter(candidates: list[OSMNode]) -> list[OSMNode]:
        # 1) 지역 bbox 필터 (다른 도시 동명 노드 제거)
        region_ok = _filter_by_region(candidates, region)
        # 2) korail train 노드 제거 (metro 매칭에서 불필요)
        no_train = [c for c in region_ok if c.osm_station != "train"]
        return no_train if no_train else region_ok

    def _resolve(candidates: list[OSMNode]) -> MatchResult:
        # ① station 노드의 ref 태그 == 역코드 직접 매칭
        if 역코드:
            ref_matched = [c for c in candidates if c.ref == 역코드]
            if len(ref_matched) == 1:
                return MatchResult(status="matched", node=ref_matched[0])
            if ref_matched:
                candidates = ref_matched
        # ②③④ stop_area 기반 필터 후 region/operator fallback
        candidates = _filter_by_area(candidates, handler, ref=역코드, aliases=aliases,
                                     line_name=노선명, all_line_terms=all_line_terms)
        if len(candidates) == 1:
            return MatchResult(status="matched", node=candidates[0])
        regional = [c for c in candidates if c.osm_operator in allowed_ops]
        return _to_result(regional if regional else candidates)

    # 후보 수집 (raw → raw(norm) → norm 순)
    candidates = handler.by_raw.get(name, [])
    if not candidates and norm_name != name:
        candidates = handler.by_raw.get(norm_name, [])
    if not candidates:
        candidates = handler.by_norm.get(norm_name, [])

    if not candidates:
        return MatchResult(status="unmatched")

    # ▶ 위치 필터: 최대 역간거리 이내 후보만 사용
    candidates = _pos_filter(candidates)
    if not candidates:
        return MatchResult(status="unmatched")

    # pre-filter (지역 bbox + train 제거) — 단일 후보도 검증
    candidates = _prefilter(candidates)
    if not candidates:
        return MatchResult(status="unmatched")

    # # ▶ stop_position 우선 매칭 — 환승역에서 노선별 플랫폼 노드 구분.
    # #   station 후보와 별개로 stop_pos_by_ref 에서 역코드 + 역명으로 검색.
    # #   (예: 고속터미널 3호선 ref=339 → 3호선 전용 플랫폼 노드 반환)
    # if 역코드:
    #     sp_nodes = [
    #         c for c in handler.stop_pos_by_ref.get(역코드, [])
    #         if norm(c.osm_name) == norm_name or c.osm_name == name
    #     ]
    #     if sp_nodes:
    #         if est_lat is not None and len(sp_nodes) > 1:
    #             sp_nodes = sorted(
    #                 sp_nodes,
    #                 key=lambda c: haversine_km(est_lat, est_lon, c.lat, c.lon),
    #             )
    #         return MatchResult(status="matched", node=sp_nodes[0])

    if len(candidates) == 1:
        return MatchResult(status="matched", node=candidates[0])
    return _resolve(candidates)


# ── OSM 컬럼 직렬화 ───────────────────────────────────────────────────────────
OSM_COLS = [
    "osm_id", "osm_type", "osm_lat", "osm_lon", "osm_name",
    "osm_operator", "osm_station", "osm_match", "osm_note",
]


def result_to_cols(r: MatchResult) -> dict:
    if r.status == "matched" and r.node:
        n = r.node
        return {
            "osm_id": n.osm_id, "osm_type": n.osm_type,
            "osm_lat": n.lat, "osm_lon": n.lon,
            "osm_name": n.osm_name, "osm_operator": n.osm_operator,
            "osm_station": n.osm_station, "osm_match": "matched", "osm_note": r.note,
        }
    empty = {
        "osm_id": "", "osm_type": "", "osm_lat": "", "osm_lon": "",
        "osm_name": "", "osm_operator": "", "osm_station": "",
    }
    return {**empty, "osm_match": r.status, "osm_note": r.note}


# ── Two-pass 공통 헬퍼 ────────────────────────────────────────────────────────

def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """두 좌표 간 haversine 거리 (km)."""
    R = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 2 * R * math.asin(math.sqrt(max(0.0, min(1.0, a))))



def _estimate_position(
    matched: list[tuple[float, float, float]],  # [(cumulative, lat, lon), ...]
    target_cum: float,
) -> tuple[float, float] | None:
    """매칭된 역들의 누적거리-좌표를 선형 보간하여 target_cum 위치 추정."""
    if not matched:
        return None
    sorted_m = sorted(matched, key=lambda x: x[0])
    prev = next_ = None
    for c, lat, lon in sorted_m:
        if c <= target_cum:
            prev = (c, lat, lon)
        elif next_ is None:
            next_ = (c, lat, lon)
    if prev and next_:
        c0, lat0, lon0 = prev
        c1, lat1, lon1 = next_
        t = (target_cum - c0) / (c1 - c0) if c1 != c0 else 0.5
        t = max(0.0, min(1.0, t))
        return lat0 + t * (lat1 - lat0), lon0 + t * (lon1 - lon0)
    elif prev:
        return prev[1], prev[2]
    else:
        assert next_ is not None
        return next_[1], next_[2]


def _run_line_matching(
    stations: list[dict],
    match_fn,
    radius_factor: float = 5.0,
    min_radius_km: float = 5.0,
    max_radius_km: float = float("inf"),
) -> None:
    """노선 순서대로 sequential 매칭 — 앵커를 누적하며 모든 역에 위치 제한 적용.

    stations 각 항목: { idx, cum, interval, result: MatchResult }
    match_fn(st, est_lat=None, est_lon=None, radius_km=inf) → MatchResult

    Forward pass: 앞 역의 매칭 좌표를 앵커로 누적 → 다음 역 위치 추정
    Backward pass: 미매칭 역을 뒤에서 재시도 (선 끝부분 커버)
    """
    intervals = [st["interval"] for st in stations if st.get("interval", 0) > 0]
    max_interval = max(intervals) if intervals else 50.0
    radius_km = min(max(max_interval * radius_factor, min_radius_km), max_radius_km)

    anchors: list[tuple[float, float, float]] = []  # (cumulative, lat, lon)

    def _step(st: dict) -> None:
        if st["result"].status == "skipped":
            return
        est = _estimate_position(anchors, st["cum"])
        # 앵커 2개 이상이어야 위치 제한 적용 — 앵커 1개는 외삽(extrapolation)으로
        # 신뢰도 낮고, 첫 역 오매칭 시 연쇄 오류 방지
        if est and len(anchors) >= 2:
            r = match_fn(st, est_lat=est[0], est_lon=est[1], radius_km=radius_km)
        else:
            r = match_fn(st)  # 앵커 부족 → 위치 제한 없이 매칭
        st["result"] = r
        if r.status == "matched" and r.node and not math.isnan(r.node.lat):
            anchors.append((st["cum"], r.node.lat, r.node.lon))

    # Forward pass
    for st in stations:
        _step(st)

    # Backward pass: 미매칭 역 재시도 (충분한 앵커가 생긴 후)
    for st in reversed(stations):
        if st["result"].status in ("matched", "skipped"):
            continue
        _step(st)


# ── korail 처리 ───────────────────────────────────────────────────────────────
KORAIL_OUT_COLS = [
    "노선번호", "노선명", "노선명_sub", "역명", "역명_한자", "역명_로마자",
    "역간", "누계", "서비스_종류", "역명코드", "별명",
] + OSM_COLS


def process_korail(
    handler: OSMStationHandler,
    korail_aliases: dict[str, list[str]],
    all_line_terms: frozenset[str],
) -> None:
    counts: dict[str, int] = defaultdict(int)
    out_path = OUT_DIR / "stop_korail_osm.csv"

    # 전체 행 읽기
    with KORAIL_CSV.open(encoding="utf-8-sig", newline="") as fin:
        reader = csv.reader(fin)
        next(reader)
        all_rows = list(reader)
    all_rows = [r + [""] * max(0, 11 - len(r)) for r in all_rows]

    # (노선번호, 노선명_sub) 단위로 행 인덱스 그룹화 (삽입 순서 유지)
    line_groups: dict[tuple, list[int]] = {}
    for i, row in enumerate(all_rows):
        key = (row[0], row[2])
        line_groups.setdefault(key, []).append(i)

    # 행 인덱스 → MatchResult
    results: dict[int, MatchResult] = {}

    for (line_no, subline), row_indices in line_groups.items():
        stations: list[dict] = []
        for i in row_indices:
            row      = all_rows[i]
            name     = row[3].strip()
            별명     = row[10].strip()
            노선명_eff = row[2].strip() or row[1].strip()
            try:    cum      = float(row[7]) if row[7].strip() else 0.0
            except: cum      = 0.0
            try:    interval = float(row[6]) if row[6].strip() else 0.0
            except: interval = 0.0

            if not name or name == "-" or name.startswith("("):
                stations.append({"idx": i, "cum": cum, "interval": interval,
                                 "result": MatchResult(status="skipped", note="역 아님"),
                                 "candidates": []})
                continue

            stations.append({"idx": i, "cum": cum, "interval": interval,
                             "result": MatchResult(status="unmatched")})

        def _match_korail(st, est_lat=None, est_lon=None, radius_km=float("inf")):
            row     = all_rows[st["idx"]]
            name_   = row[3].strip()
            별명_   = row[10].strip()
            # sub 노선명이 실제 노선(line.csv에 등재된 이름)일 때만 사용;
            # '본선' 같은 일반 구분자는 OSM 매칭에 무의미 → 주 노선명으로 폴백
            sub_    = row[2].strip()
            노선명_ = sub_ if sub_ and sub_ in korail_aliases else row[1].strip()
            if not name_ or name_ == "-" or name_.startswith("("):
                return MatchResult(status="skipped", note="역 아님")
            return match_korail(name_, row[9].strip(), 노선명_,
                                handler, korail_aliases, all_line_terms, 별명_,
                                est_lat=est_lat, est_lon=est_lon,
                                max_radius_km=radius_km)

        _run_line_matching(stations, _match_korail, max_radius_km=100.0)

        for st in stations:
            results[st["idx"]] = st["result"]

    with out_path.open("w", encoding="utf-8", newline="") as fout:
        writer = csv.DictWriter(fout, fieldnames=KORAIL_OUT_COLS)
        writer.writeheader()
        for i, row in enumerate(all_rows):
            base = {
                "노선번호": row[0], "노선명": row[1], "노선명_sub": row[2],
                "역명":     row[3], "역명_한자": row[4], "역명_로마자": row[5],
                "역간":     row[6], "누계":  row[7], "서비스_종류":  row[8],
                "역명코드": row[9], "별명":  row[10],
            }
            r = results.get(i, MatchResult(status="skipped", note="no result"))
            counts[r.status] += 1
            writer.writerow({**base, **result_to_cols(r)})

    print(f"  stop_korail_osm.csv: {dict(counts)}")


# ── metro 처리 ────────────────────────────────────────────────────────────────
METRO_OUT_COLS = [
    "지역", "노선명", "역코드", "누적거리", "역명", "역명_한자",
    "승강장_구조", "승강장_위치", "반대편_횡단",
] + OSM_COLS


def process_metro(
    handler: OSMStationHandler,
    metro_aliases: dict[str, list[str]],
    all_line_terms: frozenset[str],
) -> None:
    counts: dict[str, int] = defaultdict(int)
    out_path = OUT_DIR / "stop_metro_osm.csv"

    with METRO_CSV.open(encoding="utf-8-sig", newline="") as fin:
        reader = csv.reader(fin)
        next(reader)
        all_rows = list(reader)
    all_rows = [r + [""] * max(0, 9 - len(r)) for r in all_rows]

    # 노선명 단위로 행 인덱스 그룹화
    line_groups: dict[str, list[int]] = {}
    for i, row in enumerate(all_rows):
        key = row[1].strip()
        line_groups.setdefault(key, []).append(i)

    results: dict[int, MatchResult] = {}

    for 노선명, row_indices in line_groups.items():
        # 누적거리 파싱
        cums: list[float] = []
        for i in row_indices:
            try:    cums.append(float(all_rows[i][3]) if all_rows[i][3].strip() else 0.0)
            except: cums.append(0.0)

        # 역간 거리 = 누적거리 차이로 계산
        if len(cums) > 1:
            diffs = [abs(cums[k] - cums[k - 1]) for k in range(1, len(cums))]
            max_interval = max(diffs) if diffs else 5.0
        else:
            max_interval = 5.0

        stations: list[dict] = []
        for k, i in enumerate(row_indices):
            row  = all_rows[i]
            name = row[4].strip()

            if not name:
                stations.append({"idx": i, "cum": cums[k], "interval": max_interval,
                                 "result": MatchResult(status="skipped", note="역명 없음"),
                                 "candidates": []})
                continue

            stations.append({"idx": i, "cum": cums[k], "interval": max_interval,
                             "result": MatchResult(status="unmatched")})

        def _match_metro(st, est_lat=None, est_lon=None, radius_km=float("inf")):
            row   = all_rows[st["idx"]]
            name_ = row[4].strip()
            if not name_:
                return MatchResult(status="skipped", note="역명 없음")
            return match_metro(name_, row[0].strip(), row[2].strip(), row[1].strip(),
                               handler, metro_aliases, all_line_terms,
                               est_lat=est_lat, est_lon=est_lon,
                               max_radius_km=radius_km)

        _run_line_matching(stations, _match_metro, max_radius_km=50.0)

        for st in stations:
            results[st["idx"]] = st["result"]

    with out_path.open("w", encoding="utf-8", newline="") as fout:
        writer = csv.DictWriter(fout, fieldnames=METRO_OUT_COLS)
        writer.writeheader()
        for i, row in enumerate(all_rows):
            base = {
                "지역":      row[0], "노선명":    row[1], "역코드":    row[2],
                "누적거리":  row[3], "역명":      row[4], "역명_한자": row[5],
                "승강장_구조": row[6], "승강장_위치": row[7], "반대편_횡단": row[8],
            }
            r = results.get(i, MatchResult(status="skipped", note="no result"))
            counts[r.status] += 1
            writer.writerow({**base, **result_to_cols(r)})

    print(f"  stop_metro_osm.csv:  {dict(counts)}")


# ── main ──────────────────────────────────────────────────────────────────────
def build_all_line_terms(
    metro_aliases: dict[str, list[str]],
    korail_aliases: dict[str, list[str]],
) -> frozenset[str]:
    """모든 노선 식별 용어 집합 (negative filtering에 사용)."""
    terms: set[str] = set()
    for name, aliases in {**metro_aliases, **korail_aliases}.items():
        terms.add(name)
        for a in aliases:
            if len(a) >= 2:
                terms.add(a)
    return frozenset(terms)


def main() -> None:
    OUT_DIR.mkdir(exist_ok=True)

    print("노선 alias 로드 중...")
    metro_aliases  = load_aliases(LINE_METRO_CSV)
    korail_aliases = load_aliases(LINE_CSV)
    all_line_terms = build_all_line_terms(metro_aliases, korail_aliases)
    print(f"  metro {len(metro_aliases)}개 노선, korail {len(korail_aliases)}개 노선, "
          f"식별 용어 {len(all_line_terms)}개")

    print("OSM PBF 파싱 중...")
    handler = OSMStationHandler()
    handler.apply_file(str(PBF_PATH), locations=True)
    handler.build_area_maps()
    total = sum(len(v) for v in handler.by_raw.values())
    print(
        f"  railway=station 노드: {total}개, 고유 이름: {len(handler.by_raw)}개\n"
        f"  stop_area 관계: {len(handler.stop_areas)}개, route 관계: {len(handler.routes)}개"
    )

    print("stop_korail.csv 처리 중...")
    process_korail(handler, korail_aliases, all_line_terms)

    print("stop_metro.csv 처리 중...")
    process_metro(handler, metro_aliases, all_line_terms)

    print("완료.")


if __name__ == "__main__":
    main()
