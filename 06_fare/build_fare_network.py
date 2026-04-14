"""
역간 거리 그래프 + 노선 속성 생성 스크립트
- fare_network_edge.csv : 역 간 거리 엣지 (환승 엣지 포함)
- fare_line.csv         : 노선별 요금 속성

입력:
  03_unique_id/data/stop_metro_unique.csv
  03_unique_id/data/stop_korail_unique.csv
  05_timetable/data/route.csv
  05_timetable/data/route_stop.csv
"""

import hashlib
import json
import os

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")

# 노선번호 앞자리 → 선로 종류
# KR1xx(10xxx) = 고속선, KR2xx(20xxx) = 준고속선, KR3xx(30xxx) = 일반선
RAIL_TYPE_MAP: dict[str, str] = {"1": "고속선", "2": "준고속선", "3": "일반선"}


def line_type_from_노선번호(num) -> str:
    """노선번호의 첫 자리로 선로 종류 반환."""
    try:
        return RAIL_TYPE_MAP.get(str(int(num))[0], "")
    except (ValueError, TypeError):
        return ""

# =============================================================================
# 노선 속성 (정책 상수)
# key: 05_timetable route.csv 의 호선 값
# =============================================================================
LINE_META: dict[str, dict] = {
    # ── 수도권 통합요금제 ────────────────────────────────────────────────────
    "1":          {"fare_system": "수도권통합", "base_fare_class": "수도권_일반",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "none", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": True,
                   "line_name": "수도권 전철 1호선"},
    "2":          {"fare_system": "수도권통합", "base_fare_class": "수도권_일반",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "none", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": True,
                   "line_name": "서울 도시철도 2호선"},
    "3":          {"fare_system": "수도권통합", "base_fare_class": "수도권_일반",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "none", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": True,
                   "line_name": "서울 도시철도 3호선"},
    "4":          {"fare_system": "수도권통합", "base_fare_class": "수도권_일반",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "none", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": True,
                   "line_name": "서울 도시철도 4호선"},
    "5":          {"fare_system": "수도권통합", "base_fare_class": "수도권_일반",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "none", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": True,
                   "line_name": "서울 도시철도 5호선"},
    "6":          {"fare_system": "수도권통합", "base_fare_class": "수도권_일반",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "none", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": True,
                   "line_name": "서울 도시철도 6호선"},
    "7":          {"fare_system": "수도권통합", "base_fare_class": "수도권_일반",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "none", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": True,
                   "line_name": "수도권 전철 7호선"},
    "8":          {"fare_system": "수도권통합", "base_fare_class": "수도권_일반",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "none", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": True,
                   "line_name": "수도권 전철 8호선"},
    "9":          {"fare_system": "수도권통합", "base_fare_class": "수도권_일반",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "none", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": True,
                   "line_name": "서울 도시철도 9호선"},
    "경의중앙선":  {"fare_system": "수도권통합", "base_fare_class": "수도권_일반",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "none", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": True,
                   "line_name": "경의·중앙선"},
    "경춘선":      {"fare_system": "수도권통합", "base_fare_class": "수도권_일반",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "none", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": True,
                   "line_name": "경춘선"},
    "경강선":      {"fare_system": "수도권통합", "base_fare_class": "수도권_일반",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "none", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": True,
                   "line_name": "경강선"},
    "수인분당선":  {"fare_system": "수도권통합", "base_fare_class": "수도권_일반",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "none", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": True,
                   "line_name": "수인·분당선"},
    "서해선":      {"fare_system": "수도권통합", "base_fare_class": "수도권_일반",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "none", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": True,
                   "line_name": "서해선"},
    "공항철도":    {"fare_system": "수도권통합", "base_fare_class": "수도권_공항철도_내륙",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "none", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": True,
                   "line_name": "인천국제공항철도"},
    "신분당선":    {"fare_system": "수도권통합", "base_fare_class": "수도권_신분당선",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "zone_table", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": False,
                   "line_name": "신분당선"},
    "GTX-A":      {"fare_system": "수도권통합", "base_fare_class": "수도권_GTX-A",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "zone_table", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": False,
                   "line_name": "수도권 광역급행철도 A선"},
    "의정부경전철": {"fare_system": "수도권통합", "base_fare_class": "수도권_의정부경전철",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 500,
                   "surcharge_type": "flat", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": True,
                   "line_name": "의정부 경전철"},
    "용인경전철":  {"fare_system": "수도권통합", "base_fare_class": "수도권_일반",
                   "distance_rate_class": "수도권_내", "flat_surcharge_adult": 0,
                   "surcharge_type": "none", "transfer_eligible": True,
                   "distance_method": "shortest_path", "elderly_free": True,
                   "line_name": "용인 에버라인"},

    # ── 부산권 ──────────────────────────────────────────────────────────────
    "부산 도시철도 1호선": {"fare_system": "부산권", "base_fare_class": "부산_도시철도",
                          "distance_rate_class": "none", "flat_surcharge_adult": 0,
                          "surcharge_type": "none", "transfer_eligible": True,
                          "distance_method": "none", "elderly_free": True,
                          "line_name": "부산 도시철도 1호선"},
    "부산 도시철도 2호선": {"fare_system": "부산권", "base_fare_class": "부산_도시철도",
                          "distance_rate_class": "none", "flat_surcharge_adult": 0,
                          "surcharge_type": "none", "transfer_eligible": True,
                          "distance_method": "none", "elderly_free": True,
                          "line_name": "부산 도시철도 2호선"},
    "부산 도시철도 3호선": {"fare_system": "부산권", "base_fare_class": "부산_도시철도",
                          "distance_rate_class": "none", "flat_surcharge_adult": 0,
                          "surcharge_type": "none", "transfer_eligible": True,
                          "distance_method": "none", "elderly_free": True,
                          "line_name": "부산 도시철도 3호선"},
    "부산 도시철도 4호선": {"fare_system": "부산권", "base_fare_class": "부산_도시철도",
                          "distance_rate_class": "none", "flat_surcharge_adult": 0,
                          "surcharge_type": "none", "transfer_eligible": True,
                          "distance_method": "none", "elderly_free": True,
                          "line_name": "부산 도시철도 4호선"},
    "부산김해경전철": {"fare_system": "부산권", "base_fare_class": "부산_도시철도",
                     "distance_rate_class": "none", "flat_surcharge_adult": 0,
                     "surcharge_type": "none", "transfer_eligible": True,
                     "distance_method": "none", "elderly_free": True,
                     "line_name": "부산김해경전철"},
    "동해선":       {"fare_system": "부산권", "base_fare_class": "부산_동해선",
                    "distance_rate_class": "부산_동해선", "flat_surcharge_adult": 0,
                    "surcharge_type": "none", "transfer_eligible": True,
                    "distance_method": "segment_actual", "elderly_free": True,
                    "line_name": "동해선 광역전철"},

    # ── 대구권 ──────────────────────────────────────────────────────────────
    "대구 도시철도 1호선": {"fare_system": "대구권", "base_fare_class": "대구_도시철도",
                          "distance_rate_class": "none", "flat_surcharge_adult": 0,
                          "surcharge_type": "none", "transfer_eligible": True,
                          "distance_method": "none", "elderly_free": True,
                          "line_name": "대구 도시철도 1호선"},
    "대구 도시철도 2호선": {"fare_system": "대구권", "base_fare_class": "대구_도시철도",
                          "distance_rate_class": "none", "flat_surcharge_adult": 0,
                          "surcharge_type": "none", "transfer_eligible": True,
                          "distance_method": "none", "elderly_free": True,
                          "line_name": "대구 도시철도 2호선"},
    "대구 도시철도 3호선": {"fare_system": "대구권", "base_fare_class": "대구_도시철도",
                          "distance_rate_class": "none", "flat_surcharge_adult": 0,
                          "surcharge_type": "none", "transfer_eligible": True,
                          "distance_method": "none", "elderly_free": True,
                          "line_name": "대구 도시철도 3호선"},
    "대경선":       {"fare_system": "대구권", "base_fare_class": "대구_대경선",
                    "distance_rate_class": "none", "flat_surcharge_adult": 0,
                    "surcharge_type": "none", "transfer_eligible": True,
                    "distance_method": "none", "elderly_free": True,
                    "line_name": "대경선"},

    # ── 광주권 ──────────────────────────────────────────────────────────────
    "광주 도시철도 1호선": {"fare_system": "광주권", "base_fare_class": "광주_도시철도",
                          "distance_rate_class": "none", "flat_surcharge_adult": 0,
                          "surcharge_type": "none", "transfer_eligible": True,
                          "distance_method": "none", "elderly_free": True,
                          "line_name": "광주 도시철도 1호선"},
    # ── 대전권 ──────────────────────────────────────────────────────────────
    "대전 도시철도 1호선": {"fare_system": "대전권", "base_fare_class": "대전_도시철도",
                          "distance_rate_class": "none", "flat_surcharge_adult": 0,
                          "surcharge_type": "none", "transfer_eligible": True,
                          "distance_method": "none", "elderly_free": True,
                          "line_name": "대전 도시철도 1호선"},

    # ── 여객열차 (환승할인 비적용) ──────────────────────────────────────────
    # km_rate_uid: 단일 선로 종류 노선은 직접 지정.
    #              혼합(고속선+일반선 구간 혼재) 노선은 빈 값 → 구간별 ktx_line_type 참조.
    "KTX-경부선":   {"fare_system": "고속열차", "base_fare_class": "고속열차",
                    "distance_rate_class": "none", "flat_surcharge_adult": 0,
                    "surcharge_type": "none", "transfer_eligible": False,
                    "distance_method": "rate_table", "elderly_free": False,
                    "km_rate_uid": "TR_KTX_고속선",
                    "line_name": "KTX 경부선"},
    "KTX-호남선":   {"fare_system": "고속열차", "base_fare_class": "고속열차",
                    "distance_rate_class": "none", "flat_surcharge_adult": 0,
                    "surcharge_type": "none", "transfer_eligible": False,
                    "distance_method": "rate_table", "elderly_free": False,
                    "km_rate_uid": "TR_KTX_고속선",
                    "line_name": "KTX 호남선"},
    "KTX-전라선":   {"fare_system": "고속열차", "base_fare_class": "고속열차",
                    "distance_rate_class": "none", "flat_surcharge_adult": 0,
                    "surcharge_type": "none", "transfer_eligible": False,
                    "distance_method": "rate_table", "elderly_free": False,
                    "km_rate_uid": "",              # 혼합: 호남고속선(고속) + 전라선(일반)
                    "line_name": "KTX 전라선"},
    "KTX-강릉선":   {"fare_system": "고속열차", "base_fare_class": "고속열차",
                    "distance_rate_class": "none", "flat_surcharge_adult": 0,
                    "surcharge_type": "none", "transfer_eligible": False,
                    "distance_method": "rate_table", "elderly_free": False,
                    "km_rate_uid": "TR_KTX_준고속선",
                    "line_name": "KTX 강릉선"},
    "KTX-중앙선":   {"fare_system": "고속열차", "base_fare_class": "고속열차",
                    "distance_rate_class": "none", "flat_surcharge_adult": 0,
                    "surcharge_type": "none", "transfer_eligible": False,
                    "distance_method": "rate_table", "elderly_free": False,
                    "km_rate_uid": "TR_KTX_준고속선",
                    "line_name": "KTX 중앙선"},
    "KTX-동해선(포항)": {"fare_system": "고속열차", "base_fare_class": "고속열차",
                        "distance_rate_class": "none", "flat_surcharge_adult": 0,
                        "surcharge_type": "none", "transfer_eligible": False,
                        "distance_method": "rate_table", "elderly_free": False,
                        "km_rate_uid": "",          # 혼합: 중앙선(준고속) + 동해선(일반)
                        "line_name": "KTX 동해선(포항)"},
    "KTX-동해선(강릉)": {"fare_system": "고속열차", "base_fare_class": "고속열차",
                        "distance_rate_class": "none", "flat_surcharge_adult": 0,
                        "surcharge_type": "none", "transfer_eligible": False,
                        "distance_method": "rate_table", "elderly_free": False,
                        "km_rate_uid": "TR_KTX_준고속선",
                        "line_name": "KTX 동해선(강릉)"},
    "KTX-경전선":   {"fare_system": "고속열차", "base_fare_class": "고속열차",
                    "distance_rate_class": "none", "flat_surcharge_adult": 0,
                    "surcharge_type": "none", "transfer_eligible": False,
                    "distance_method": "rate_table", "elderly_free": False,
                    "km_rate_uid": "",              # 혼합: 경부고속선(고속) + 경전선(일반)
                    "line_name": "KTX 경전선"},
    "KTX-중부내륙선": {"fare_system": "고속열차", "base_fare_class": "고속열차",
                      "distance_rate_class": "none", "flat_surcharge_adult": 0,
                      "surcharge_type": "none", "transfer_eligible": False,
                      "distance_method": "rate_table", "elderly_free": False,
                      "km_rate_uid": "TR_KTX_준고속선",
                      "line_name": "KTX 중부내륙선"},
}

# 일반열차 노선 별 km_rate_uid 매핑
# 단일 서비스 노선: TR_무궁화 직접 지정
# 복수 서비스 노선: 빈 문자열 → trip.service_type 으로 런타임 결정
#   - 일반-경부선: 무궁화 / ITX-새마을 / 새마을 혼재
#   - 일반-중앙선: 무궁화 / ITX-청춘 혼재
_GENERAL_TRAIN_CONFIG: dict[str, str] = {
    "일반-경부선":     "",              # 복수: 무궁화/ITX-새마을/새마을
    "일반-경북선":     "TR_무궁화",
    "일반-경전선":     "TR_무궁화",
    "일반-교외선":     "TR_무궁화",
    "일반-대구선":     "TR_무궁화",
    "일반-동해선":     "TR_무궁화",     # 태화강~삼척: 무궁화
    "일반-목포보성선": "TR_무궁화",
    "일반-서해선":     "TR_무궁화",
    "일반-영동선":     "TR_무궁화",
    "일반-장항선":     "TR_무궁화",
    "일반-전라선":     "TR_무궁화",
    "일반-중앙선":     "",              # 복수: 무궁화/ITX-청춘
    "일반-충북선":     "TR_무궁화",
    "일반-태백선":     "TR_무궁화",
    "일반-호남선":     "TR_무궁화",
}
for _l, _km_uid in _GENERAL_TRAIN_CONFIG.items():
    LINE_META[_l] = {
        "fare_system": "일반열차", "base_fare_class": "일반열차",
        "distance_rate_class": "none", "flat_surcharge_adult": 0,
        "surcharge_type": "none", "transfer_eligible": False,
        "distance_method": "rate_table", "elderly_free": False,
        "km_rate_uid": _km_uid,
        "line_name": _l.replace("일반-", "") + " (일반열차)",
    }

# =============================================================================
# 수도권 외 구간 역 목록 (이 역들 사이 엣지는 fare_zone_segment=수도권_외)
# format: 노선명(stop_metro/korail 기준) → 역명 list (이 구간부터 수도권_외)
# 1호선: 평택 이후 ~ 신창
# 경춘선: 가평 이후 ~ 춘천
# =============================================================================
OUTER_ZONE_STATIONS: dict[str, set[str]] = {
    "수도권 전철 1호선": {
        "서정리", "지제", "평택", "성환", "직산", "두정", "천안",
        "봉명", "쌍용(나사렛대)", "아산", "탕정", "배방", "온양온천", "신창",
    },
    "경춘선": {
        "가평", "굴봉산", "백양리", "강촌", "김유정", "남춘천", "춘천",
    },
}

# stop_metro_unique.csv 의 노선명 → LINE_META 키 매핑
# (노선명이 다를 경우 대응)
METRO_LINE_TO_ROUTE_KEY: dict[str, str] = {
    "서울 도시철도 1호선":      "1",
    "수도권 전철 1호선":        "1",
    "서울 도시철도 2호선":      "2",
    "성수지선":                 "2",
    "신정지선":                 "2",
    "서울 도시철도 3호선":      "3",
    "서울 도시철도 4호선":      "4",
    "서울 도시철도 5호선":      "5",
    "마천지선":                 "5",
    "서울 도시철도 6호선":      "6",
    "수도권 전철 7호선":        "7",
    "수도권 전철 8호선":        "8",
    "서울 도시철도 9호선":      "9",
    "GTX-A":                    "GTX-A",
    "경강선":                   "경강선",
    "경의중앙선":               "경의중앙선",
    "경춘선":                   "경춘선",
    "공항철도":                 "공항철도",
    "인천국제공항철도":         "공항철도",
    "대경선":                   "대경선",
    "대구 도시철도 1호선":      "대구 도시철도 1호선",
    "대구 도시철도 2호선":      "대구 도시철도 2호선",
    "대구 도시철도 3호선":      "대구 도시철도 3호선",
    "대전 도시철도 1호선":      "대전 도시철도 1호선",
    "동해선":                   "동해선",
    "부산 도시철도 1호선":      "부산 도시철도 1호선",
    "부산 도시철도 2호선":      "부산 도시철도 2호선",
    "부산 도시철도 3호선":      "부산 도시철도 3호선",
    "부산 도시철도 4호선":      "부산 도시철도 4호선",
    "부산김해경전철":           "부산김해경전철",
    "서해선":                   "서해선",
    "수인분당선":               "수인분당선",
    "신분당선":                 "신분당선",
    "용인 에버라인":            "용인경전철",
    "의정부 경전철":            "의정부경전철",
    "인천 도시철도 1호선":      "1",    # 인천1호선은 수도권 통합요금
    "인천 도시철도 2호선":      "1",    # 인천2호선도 수도권 통합요금
    "김포 골드라인":            "1",    # 김포골드라인도 수도권 통합요금
    "신림선":                   "1",    # 신림선도 수도권 통합요금
    "우이신설선":               "1",    # 우이신설선도 수도권 통합요금
    "광주 도시철도 1호선":      "광주 도시철도 1호선",
}
KORAIL_LINE_TO_ROUTE_KEY: dict[str, str] = {
    "경부고속선":   "KTX-경부선",
    "호남고속선":   "KTX-호남선",
    "수서평택고속선": "KTX-경부선",
    "경부선":       "일반-경부선",
    "경인선":       "1",          # 경인선은 1호선으로 취급
    "경의선":       "경의중앙선",
    "경원선":       "1",
    "경춘선":       "경춘선",
    "중앙선":       "일반-중앙선",
    "경강선 (원주~강릉)": "KTX-강릉선",
    "서해선 (홍성~송산)": "서해선",
    "동해선 (태화강~삼척)": "일반-동해선",
    "장항선":       "일반-장항선",
    "호남선":       "일반-호남선",
    "전라선":       "일반-전라선",
    "경전선":       "일반-경전선",
    "충북선":       "일반-충북선",
    "태백선":       "일반-태백선",
    "영동선":       "일반-영동선",
    "대구선":       "일반-대구선",
    "경북선":       "일반-경북선",
    "중부내륙선":   "일반-중앙선",
}


def make_edge_uid(uid_a: str, uid_b: str, line_key: str) -> str:
    a, b = sorted([uid_a, uid_b])
    raw = f"{a}_{b}_{line_key}"
    return "ED_" + hashlib.md5(raw.encode()).hexdigest()[:10]


def determine_zone_segment(line_name: str, station_name: str,
                            route_key: str) -> str:
    """역 이름과 노선명 기반으로 fare_zone_segment 결정"""
    if route_key in ("부산 도시철도 1호선", "부산 도시철도 2호선",
                     "부산 도시철도 3호선", "부산 도시철도 4호선",
                     "부산김해경전철"):
        return "부산_일반"
    if route_key == "동해선":
        return "부산_동해선"
    if route_key in ("대구 도시철도 1호선", "대구 도시철도 2호선",
                     "대구 도시철도 3호선", "대경선"):
        return "대구_일반"
    if route_key == "대전 도시철도 1호선":
        return "대전_일반"
    # 수도권 내/외 판별
    outer_stations = OUTER_ZONE_STATIONS.get(line_name, set())
    if station_name in outer_stations:
        return "수도권_외"
    return "수도권_내"


def build_edges_from_metro(metro_df: pd.DataFrame) -> list[dict]:
    """stop_metro_unique.csv → 역간 엣지 생성"""
    edges = []
    seen = set()
    for line_name, grp in metro_df.groupby("노선명"):
        grp = grp.dropna(subset=["누적거리"]).sort_values("누적거리")
        route_key = METRO_LINE_TO_ROUTE_KEY.get(line_name, "")
        if not route_key:
            print(f"  [warn] 노선명 매핑 없음: {line_name}")
            continue
        line_uid = "FL_" + route_key
        stations = grp.to_dict("records")
        for i in range(len(stations) - 1):
            a = stations[i]
            b = stations[i + 1]
            uid_a = a["station_uid"]
            uid_b = b["station_uid"]
            dist = abs(float(b["누적거리"]) - float(a["누적거리"]))
            edge_key = tuple(sorted([uid_a, uid_b]) + [line_uid])
            if edge_key in seen:
                continue
            seen.add(edge_key)
            # 구간의 두 역 모두 수도권_외여야 수도권_외 엣지
            zone_a = determine_zone_segment(line_name, a["역명"], route_key)
            zone_b = determine_zone_segment(line_name, b["역명"], route_key)
            zone = "수도권_외" if (zone_a == "수도권_외" or zone_b == "수도권_외") else zone_a
            edges.append({
                "edge_uid": make_edge_uid(uid_a, uid_b, line_uid),
                "line_uid": line_uid,
                "station_uid_a": min(uid_a, uid_b),
                "station_uid_b": max(uid_a, uid_b),
                "distance_km": round(dist, 3),
                "fare_zone_segment": zone,
                "ktx_line_type": "",  # 도시철도는 해당 없음
                "is_transfer_edge": False,
            })
    return edges


def build_edges_from_korail(korail_df: pd.DataFrame) -> list[dict]:
    """stop_korail_unique.csv → 역간 엣지 생성 (누계 컬럼 사용)
    노선명_sub 별로 분리해서 처리 - 지선/삼각선 등 분기가 있는 노선의
    잘못된 크로스 엣지 방지.
    """
    # 여객 서비스 없는 역 (연결선, 분기점 등) 제외
    passenger_mask = korail_df["서비스_종류"].fillna("").str.contains("여객")
    # 역명에 "연결선", "분기점", "(기점)", "-", "삼각선" 포함된 가상역 제외
    virtual_mask = korail_df["역명"].str.contains(
        r"연결선|분기점|\(기점\)|^\-$|삼각선", regex=True, na=False
    )
    korail_df = korail_df[passenger_mask & ~virtual_mask].copy()

    edges = []
    seen = set()

    # 노선명 + 노선명_sub 조합으로 그룹화
    group_cols = ["노선명", "노선명_sub"]
    korail_df["노선명_sub"] = korail_df["노선명_sub"].fillna("본선")

    for (line_name, sub_name), grp in korail_df.groupby(group_cols):
        grp = grp.dropna(subset=["누계"]).sort_values("누계")
        if len(grp) < 2:
            continue
        route_key = KORAIL_LINE_TO_ROUTE_KEY.get(line_name, "")
        if not route_key:
            continue
        line_uid = "FL_" + route_key
        # 노선번호 첫 자리로 선로 종류 결정
        노선번호 = grp.iloc[0].get("노선번호", None)
        ktx_line_type = line_type_from_노선번호(노선번호) if pd.notna(노선번호) else ""
        stations = grp.to_dict("records")
        for i in range(len(stations) - 1):
            a = stations[i]
            b = stations[i + 1]
            uid_a = a["station_uid"]
            uid_b = b["station_uid"]
            dist = abs(float(b["누계"]) - float(a["누계"]))
            if dist == 0.0:
                continue  # 중복 누계 → 엣지 불필요
            edge_key = tuple(sorted([uid_a, uid_b]) + [line_uid])
            if edge_key in seen:
                continue
            seen.add(edge_key)
            zone = determine_zone_segment(line_name, a["역명"], route_key)
            edges.append({
                "edge_uid": make_edge_uid(uid_a, uid_b, line_uid),
                "line_uid": line_uid,
                "station_uid_a": min(uid_a, uid_b),
                "station_uid_b": max(uid_a, uid_b),
                "distance_km": round(dist, 3),
                "fare_zone_segment": zone,
                "ktx_line_type": ktx_line_type,
                "is_transfer_edge": False,
            })
    return edges


def build_transfer_edges(route_stop_df: pd.DataFrame,
                         all_station_line: dict[str, set[str]]) -> list[dict]:
    """같은 역에 여러 노선이 있으면 환승 엣지(distance_km=0) 생성"""
    # station_uid → set of line_uid
    station_lines: dict[str, set[str]] = {}
    for _, row in route_stop_df.iterrows():
        uid = row["station_uid"]
        # route_uid로 line_uid 추정 불가 → all_station_line 활용
        pass

    edges = []
    seen_pairs = set()
    for uid, lines in all_station_line.items():
        lines_list = sorted(lines)
        for i in range(len(lines_list)):
            for j in range(i + 1, len(lines_list)):
                la, lb = lines_list[i], lines_list[j]
                pair = (uid, la, lb)
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                edges.append({
                    "edge_uid": make_edge_uid(uid + la, uid + lb, "transfer"),
                    "line_uid": f"{la}↔{lb}",
                    "station_uid_a": uid,
                    "station_uid_b": uid,
                    "distance_km": 0.0,
                    "fare_zone_segment": "환승",
                    "ktx_line_type": "",
                    "is_transfer_edge": True,
                })
    return edges


def build_station_line_map(metro_df: pd.DataFrame,
                           korail_df: pd.DataFrame) -> dict[str, set[str]]:
    """station_uid → 해당 역이 속하는 line_uid 집합"""
    result: dict[str, set[str]] = {}

    for line_name, grp in metro_df.groupby("노선명"):
        route_key = METRO_LINE_TO_ROUTE_KEY.get(line_name, "")
        if not route_key:
            continue
        line_uid = "FL_" + route_key
        for uid in grp["station_uid"]:
            result.setdefault(uid, set()).add(line_uid)

    for line_name, grp in korail_df.groupby("노선명"):
        route_key = KORAIL_LINE_TO_ROUTE_KEY.get(line_name, "")
        if not route_key:
            continue
        line_uid = "FL_" + route_key
        for uid in grp["station_uid"]:
            result.setdefault(uid, set()).add(line_uid)

    return result


def write_fare_line(route_df: pd.DataFrame, korail_df: pd.DataFrame):
    import csv

    # 자동 파생이 안 되는 KTX 노선에 대한 명시적 선로 종류
    # (해당 노선이 주로 이용하는 선로 기준)
    KTX_EXPLICIT_TYPE: dict[str, str] = {
        "KTX-전라선":       "혼합",       # 호남고속선(고속) + 전라선(일반)
        "KTX-경전선":       "혼합",       # 경부고속선(고속) + 경전선(일반)
        "KTX-동해선(강릉)": "준고속선",   # 경강선(원주~강릉)
        "KTX-동해선(포항)": "혼합",       # 중앙선(준고속) + 동해선(일반)
        "KTX-중앙선":       "준고속선",   # 중앙선
        "KTX-중부내륙선":   "준고속선",   # 중부내륙선
        # 일반열차 미매핑
        "일반-교외선":      "일반선",
        "일반-대구선":      "일반선",
        "일반-목포보성선":  "일반선",
        "일반-서해선":      "혼합",       # 홍성~송산(준고속) + 대곡~원시(일반)
    }

    # 노선명 → 선로 종류: stop_korail_unique.csv의 노선번호 앞자리 기반
    # 여러 선로를 혼합하는 노선은 "혼합"으로 표시
    korail_key_type: dict[str, str] = {}
    for _, row in korail_df[["노선명", "노선번호"]].dropna().drop_duplicates().iterrows():
        rkey = KORAIL_LINE_TO_ROUTE_KEY.get(row["노선명"], "")
        if not rkey:
            continue
        t = line_type_from_노선번호(row["노선번호"])
        if rkey not in korail_key_type:
            korail_key_type[rkey] = t
        elif korail_key_type[rkey] != t:
            korail_key_type[rkey] = "혼합"

    rows = []
    used_keys = set()
    for 호선 in route_df["호선"].unique():
        key = 호선
        if key not in LINE_META:
            print(f"  [warn] LINE_META 미등록 호선: {key}")
            continue
        if key in used_keys:
            continue
        used_keys.add(key)
        meta = LINE_META[key]
        rows.append({
            "line_uid": "FL_" + key,
            "line_name": meta["line_name"],
            "fare_system": meta["fare_system"],
            "base_fare_class": meta["base_fare_class"],
            "distance_rate_class": meta["distance_rate_class"],
            "flat_surcharge_adult": meta["flat_surcharge_adult"],
            "surcharge_type": meta["surcharge_type"],
            "transfer_eligible": meta["transfer_eligible"],
            "distance_method": meta["distance_method"],
            "elderly_free": meta["elderly_free"],
            "ktx_line_type": korail_key_type.get(key) or KTX_EXPLICIT_TYPE.get(key, ""),
            "km_rate_uid": meta.get("km_rate_uid", ""),
            "source_route_호선": key,
        })
    rows.sort(key=lambda r: r["line_uid"])

    path = os.path.join(OUT, "fare_line.csv")
    fields = ["line_uid", "line_name", "fare_system", "base_fare_class",
              "distance_rate_class", "flat_surcharge_adult", "surcharge_type",
              "transfer_eligible", "distance_method", "elderly_free",
              "ktx_line_type", "km_rate_uid", "source_route_호선"]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(f"  wrote {len(rows):4d} rows → fare_line.csv")


def write_edges(edges: list[dict]):
    import csv
    path = os.path.join(OUT, "fare_network_edge.csv")
    fields = ["edge_uid", "line_uid", "station_uid_a", "station_uid_b",
              "distance_km", "fare_zone_segment", "ktx_line_type", "is_transfer_edge"]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(edges)
    print(f"  wrote {len(edges):5d} rows → fare_network_edge.csv")


def main():
    print("=== build_fare_network ===")
    metro = pd.read_csv(os.path.join(ROOT, "03_unique_id/data/stop_metro_unique.csv"))
    korail = pd.read_csv(os.path.join(ROOT, "03_unique_id/data/stop_korail_unique.csv"))
    route = pd.read_csv(os.path.join(ROOT, "05_timetable/data/route.csv"))
    route_stop = pd.read_csv(os.path.join(ROOT, "05_timetable/data/route_stop.csv"))

    print("  역간 엣지 생성 중...")
    metro_edges = build_edges_from_metro(metro)
    print(f"    metro edges: {len(metro_edges)}")
    korail_edges = build_edges_from_korail(korail)
    print(f"    korail edges: {len(korail_edges)}")

    station_line_map = build_station_line_map(metro, korail)
    transfer_edges = build_transfer_edges(route_stop, station_line_map)
    print(f"    transfer edges: {len(transfer_edges)}")

    all_edges = metro_edges + korail_edges + transfer_edges
    write_edges(all_edges)

    print("  노선 속성 생성 중...")
    write_fare_line(route, korail)

    print("done.")


if __name__ == "__main__":
    main()
