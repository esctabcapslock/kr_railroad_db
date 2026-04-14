"""
코레일 OD 운임표 파서
입력: 06_fare/input/korail/*.xls(x)
출력: 06_fare/out/fare_od_korail.csv

컬럼: service_group, from_station, to_station, grade, fare

service_group:
  KTX       - KTX (일반실/우등실/특실)
  ITX-새마을  - ITX-마음, ITX-새마을, 새마을호 (동일 운임)
  무궁화      - 무궁화호, 누리로 (동일 운임)
  ITX-청춘   - ITX-청춘

grade:
  일반실 / 우등실 / 특실  (KTX)
  일반                   (나머지)
"""

import os
import csv
import re
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INPUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "input", "korail")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")

FIELDS = ["service_group", "from_station", "to_station", "grade", "fare"]


# =============================================================================
# 공통 유틸
# =============================================================================

def _clean(v) -> str:
    if v is None or (isinstance(v, float) and str(v) == "nan"):
        return ""
    return str(v).strip().replace("\u3000", " ").replace("  ", " ")


def _fare(v) -> int | None:
    try:
        return int(float(str(v).replace(",", "")))
    except (ValueError, TypeError):
        return None


def _find_header_row(df: pd.DataFrame, keywords: list[str]) -> int:
    """keywords 중 하나와 셀값이 정확히 일치하는 첫 행 번호 반환.
    단, 단일 키워드인 경우 row 전체 문자열에서 substring 검색도 허용.
    """
    for i in range(min(15, len(df))):
        cells = [_clean(x) for x in df.iloc[i]]
        # 셀 정확 매칭 우선
        if any(c in keywords for c in cells if c):
            return i
        # 단일 키워드면 셀 내 포함 여부도 확인 (현재운임 등 병합셀 대응)
        if len(keywords) == 1:
            if any(keywords[0] in c for c in cells if c):
                return i
    return -1


# =============================================================================
# 단순 OD 파서 (무궁화, ITX-마음/새마을, ITX-청춘)
# 형식: [from, to, fare]  or  [_, from, to, fare]
# =============================================================================

def _parse_simple_od(df: pd.DataFrame, service_group: str) -> list[dict]:
    """헤더: 출발역/도착역/운임 형태의 단순 OD 시트 파싱.
    홍성 순환처럼 같은 헤더가 가로로 반복되는 경우(2열 구조)도 처리.
    """
    rows = []
    header_row = _find_header_row(df, ["출발역", "발역명", "구간"])
    if header_row < 0:
        return rows

    data_start = header_row + 1
    h = [_clean(x) for x in df.iloc[header_row]]

    # 동일 헤더 그룹 모두 찾기 (반복 컬럼 지원)
    # 각 그룹: (from_col, to_col, fare_col)
    groups: list[tuple[int, int, int]] = []
    i = 0
    while i < len(h):
        if h[i] in ("출발역", "발역명"):
            from_c = i
            to_c = fare_c = None
            for j in range(i + 1, min(i + 4, len(h))):
                if h[j] in ("도착역", "착역명") and to_c is None:
                    to_c = j
                elif h[j] == "운임" and fare_c is None:
                    fare_c = j
            if to_c is not None and fare_c is not None:
                groups.append((from_c, to_c, fare_c))
                i = fare_c + 1
                continue
        i += 1

    # ITX-청춘: 헤더가 발역명/착역명/운임 순서
    if not groups:
        from_c = to_c = fare_c = None
        for ci, v in enumerate(h):
            if v in ("발역명",) and from_c is None:
                from_c = ci
            elif v in ("착역명",) and to_c is None:
                to_c = ci
            elif v == "운임" and fare_c is None:
                fare_c = ci
        if None not in (from_c, to_c, fare_c):
            groups.append((from_c, to_c, fare_c))

    if not groups:
        return rows

    for ri in range(data_start, len(df)):
        for (from_c, to_c, fare_c) in groups:
            from_s = _clean(df.iloc[ri, from_c])
            to_s = _clean(df.iloc[ri, to_c])
            fare = _fare(df.iloc[ri, fare_c])
            if not from_s or not to_s or fare is None:
                continue
            rows.append({
                "service_group": service_group,
                "from_station": from_s,
                "to_station": to_s,
                "grade": "일반",
                "fare": fare,
            })
    return rows


# =============================================================================
# KTX OD 파서
# 시트 패턴별로 처리
# =============================================================================

def _detect_ktx_pattern(df: pd.DataFrame) -> str:
    """KTX 시트 패턴 감지"""
    for i in range(min(10, len(df))):
        row_str = " ".join(_clean(x) for x in df.iloc[i])
        if "기준운임" in row_str and "적용운임" in row_str:
            return "수서발"       # 시트 10
        if "현재운임" in row_str and "운행속도 향상" in row_str:
            return "한시할인"      # 시트 11, 12
    return "일반"


def _parse_ktx_normal(df: pd.DataFrame) -> list[dict]:
    """일반 KTX 시트: 일반실 + (우등실) + 특실"""
    rows = []

    # 헤더는 2행으로 구성됨
    # row N:   구간 | 일반실 | 우등실 | 특실
    # row N+1:     | 운임  | 운임 요금 계 | 운임 요금 계
    h_row = _find_header_row(df, ["일반실", "구간", "구 간"])
    if h_row < 0:
        return rows

    h1 = [_clean(x) for x in df.iloc[h_row]]
    h2 = [_clean(x) for x in df.iloc[h_row + 1]] if h_row + 1 < len(df) else []

    # 컬럼 매핑 구성
    # from=col1, to=col2 (0-based, NaN col 있어서 offset 필요)
    # 유효 데이터 컬럼 찾기
    data_start = h_row + 2

    # h1에서 등급 위치 파악
    grade_cols: dict[str, int] = {}   # grade -> fare 컬럼 인덱스

    from_col = to_col = None
    current_grade = None
    for ci, v in enumerate(h1):
        if v in ("구간", "구 간"):
            from_col = ci
            to_col = ci + 1  # 다음 컬럼이 to
        elif "일반실" in v:
            current_grade = "일반실"
        elif "우등실" in v:
            current_grade = "우등실"
        elif re.search(r"특\s*실", v):
            current_grade = "특실"

        # h2의 "운임" 컬럼이 해당 등급의 요금
        # h2가 있으면 h2[ci]=="운임"인 경우 grade_cols에 등록
        if current_grade and h2 and ci < len(h2):
            if h2[ci] == "운임":
                grade_cols[current_grade] = ci

    # h2가 없는 단순 구조 (일반/특실 운임이 h1에 바로)
    if not grade_cols:
        # h1 자체에서 숫자가 있는 구간 탐색 방식 대신
        # 단순 패턴: from_col+2=일반실_운임, ...
        pass

    if from_col is None:
        return rows

    for i in range(data_start, len(df)):
        from_s = _clean(df.iloc[i, from_col])
        to_s = _clean(df.iloc[i, to_col]) if to_col is not None else ""
        if not from_s or not to_s:
            continue
        for grade, ci in grade_cols.items():
            fare = _fare(df.iloc[i, ci]) if ci < df.shape[1] else None
            if fare and fare > 0:
                rows.append({
                    "service_group": "KTX",
                    "from_station": from_s,
                    "to_station": to_s,
                    "grade": grade,
                    "fare": fare,
                })
    return rows


def _parse_ktx_suseo(df: pd.DataFrame) -> list[dict]:
    """수서발 KTX 시트 (적용운임 사용, 10% 할인)
    구조: [NaN, from, to, 기준_일반, 기준_특실, 적용_일반, 적용_특실]
    """
    rows = []
    h_row = _find_header_row(df, ["기준운임", "적용운임"])
    if h_row < 0:
        return rows
    data_start = h_row + 2

    # 실제 컬럼: col1=from, col2=to, col5=적용일반, col6=적용특실
    # h_row행: [NaN, 구간, NaN, 기준운임, NaN, 적용운임, NaN]
    # h_row+1: [NaN, NaN,  NaN, 일반실,  특실, 일반실,   특실]
    h1 = [_clean(x) for x in df.iloc[h_row]]
    h2 = [_clean(x) for x in df.iloc[h_row + 1]] if h_row + 1 < len(df) else []

    # 구간 컬럼 (첫 non-empty)
    from_col = next((ci for ci, v in enumerate(h1) if v in ("구간", "구 간")), None)
    if from_col is None:
        return rows
    to_col = from_col + 1

    # 적용운임 시작 컬럼
    applied_start = next((ci for ci, v in enumerate(h1) if "적용운임" in v), None)
    if applied_start is None:
        return rows

    # h2에서 일반실/특실 위치
    grade_cols: dict[str, int] = {}
    for ci in range(applied_start, min(applied_start + 4, len(h2))):
        v = h2[ci] if ci < len(h2) else ""
        if "일반실" in v and "일반실" not in grade_cols:
            grade_cols["일반실"] = ci
        elif re.search(r"특\s*실", v) and "특실" not in grade_cols:
            grade_cols["특실"] = ci

    for i in range(data_start, len(df)):
        from_s = _clean(df.iloc[i, from_col])
        to_s = _clean(df.iloc[i, to_col])
        if not from_s or not to_s:
            continue
        for grade, ci in grade_cols.items():
            fare = _fare(df.iloc[i, ci]) if ci < df.shape[1] else None
            if fare and fare > 0:
                rows.append({
                    "service_group": "KTX",
                    "from_station": from_s,
                    "to_station": to_s,
                    "grade": grade,
                    "fare": fare,
                })
    return rows


def _parse_ktx_hanjsi(df: pd.DataFrame) -> list[dict]:
    """한시 할인 시트 (현재운임 사용): 시트 11, 12"""
    rows = []
    # 현재운임(일반실(A)) 컬럼 사용
    # 실제 구조 (NaN col0 포함):
    # row3: [NaN, 구간, NaN, 현재운임, NaN, NaN, NaN, 운행속도향상시, ...]
    # row5: [NaN, NaN,  NaN, 일반실(A), 우등실, NaN, NaN, 일반실(B), ...]
    # row6: [NaN, NaN,  NaN, 운임,     운임,  요금, 계,  운임, ...]
    # data: [NaN, from, to,  일반실운임, 우등실운임, 요금, 우등실계, ...]
    h_row = _find_header_row(df, ["현재운임"])
    if h_row < 0:
        return rows

    h1 = [_clean(x) for x in df.iloc[h_row]]
    h2 = [_clean(x) for x in df.iloc[h_row + 2]] if h_row + 2 < len(df) else []  # 일반실(A)/우등실 행
    h3 = [_clean(x) for x in df.iloc[h_row + 3]] if h_row + 3 < len(df) else []  # 운임/요금/계 행
    data_start = h_row + 4

    # 구간 컬럼
    from_col = next((ci for ci, v in enumerate(h1) if v in ("구간", "구 간")), None)
    if from_col is None:
        return rows
    to_col = from_col + 1

    # 현재운임 종료 위치 (향상시 시작 전)
    current_end = next((ci for ci, v in enumerate(h1) if "운행속도 향상" in v), len(h1))

    # 현재운임 범위에서 일반실/우등실 컬럼
    grade_cols: dict[str, int] = {}
    for ci in range(from_col + 2, current_end):
        v2 = h2[ci] if ci < len(h2) else ""
        v3 = h3[ci] if ci < len(h3) else ""
        if "일반실" in v2 and v3 == "운임":
            grade_cols["일반실"] = ci
        elif "우등실" in v2 and v3 == "계":
            grade_cols["우등실"] = ci
        elif "우등실" in v2 and v3 == "운임" and "우등실" not in grade_cols:
            grade_cols["우등실"] = ci
    for i in range(data_start, len(df)):
        from_s = _clean(df.iloc[i, from_col])
        to_s = _clean(df.iloc[i, to_col])
        if not from_s or not to_s:
            continue
        for grade, ci in grade_cols.items():
            fare = _fare(df.iloc[i, ci]) if ci < df.shape[1] else None
            if fare and fare > 0:
                rows.append({
                    "service_group": "KTX",
                    "from_station": from_s,
                    "to_station": to_s,
                    "grade": grade,
                    "fare": fare,
                })
    return rows


def parse_ktx(filepath: str) -> list[dict]:
    xl = pd.ExcelFile(filepath)
    rows = []
    for sheet in xl.sheet_names:
        df = xl.parse(sheet, header=None)
        pattern = _detect_ktx_pattern(df)
        if pattern == "수서발":
            sheet_rows = _parse_ktx_suseo(df)
        elif pattern == "한시할인":
            sheet_rows = _parse_ktx_hanjsi(df)
        else:
            sheet_rows = _parse_ktx_normal(df)
        print(f"  [{sheet}] pattern={pattern} → {len(sheet_rows)}행")
        rows.extend(sheet_rows)
    return rows


# =============================================================================
# 단순 OD 파일 파서 (무궁화, ITX-마음/새마을, ITX-청춘)
# =============================================================================

def parse_simple_od_file(filepath: str, service_group: str) -> list[dict]:
    xl = pd.ExcelFile(filepath)
    rows = []
    for sheet in xl.sheet_names:
        df = xl.parse(sheet, header=None)
        sheet_rows = _parse_simple_od(df, service_group)
        print(f"  [{sheet}] → {len(sheet_rows)}행")
        rows.extend(sheet_rows)
    return rows


# =============================================================================
# main
# =============================================================================

def main():
    print("=== build_od_korail ===")
    all_rows: list[dict] = []

    # 1. KTX
    print("\n[KTX]")
    ktx_file = os.path.join(INPUT, "KTX 운임표(2026.02.25.부터).xls")
    all_rows.extend(parse_ktx(ktx_file))

    # 2. ITX-마음/새마을/새마을호 (동일 운임)
    print("\n[ITX-새마을]")
    itx_file = os.path.join(INPUT, "일반열차(ITX-마음, ITX-새마을, 새마을호) 운임표(2025.12.30.부터).xlsx")
    all_rows.extend(parse_simple_od_file(itx_file, "ITX-새마을"))

    # 3. 무궁화/누리로 (동일 운임)
    print("\n[무궁화]")
    mugu_file = os.path.join(INPUT, "일반열차(무궁화호, 누리로) 운임표(2025.9.27.부터).xls")
    all_rows.extend(parse_simple_od_file(mugu_file, "무궁화"))

    # 4. ITX-청춘
    print("\n[ITX-청춘]")
    itxc_file = os.path.join(INPUT, "ITX-청춘 운임표.xlsx")
    all_rows.extend(parse_simple_od_file(itxc_file, "ITX-청춘"))

    # 출력
    out_path = os.path.join(OUT, "fare_od_korail.csv")
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(all_rows)

    print(f"\n총 {len(all_rows)}행 → fare_od_korail.csv")

    # 간단한 통계
    from collections import Counter
    by_group = Counter(r["service_group"] for r in all_rows)
    for sg, cnt in sorted(by_group.items()):
        print(f"  {sg}: {cnt}쌍")


if __name__ == "__main__":
    main()
