"""
요금 DB 정합성 검증 스크립트

smoke test:
  1. 출력 파일 7개 존재 확인
  2. fare_tariff.csv 기본 수치 확인
  3. fare_tariff.csv distance_band 구간 연속성 확인
  4. fare_zone_member.csv 구역 유효성 확인
  5. fare_network_edge.csv 확인
  6. fare_km_rate.csv 수치 확인
  7. fare_rule.csv rule_type 종류 확인
"""

import os
import pandas as pd

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
ERRORS: list[str] = []
WARNINGS: list[str] = []


def check(condition: bool, msg: str, is_warning: bool = False):
    if not condition:
        if is_warning:
            WARNINGS.append(f"  WARN: {msg}")
        else:
            ERRORS.append(f"  ERROR: {msg}")


def load(name: str) -> pd.DataFrame:
    path = os.path.join(OUT, name)
    if not os.path.exists(path):
        ERRORS.append(f"  ERROR: 파일 없음 → {name}")
        return pd.DataFrame()
    return pd.read_csv(path)


def test_all_files_exist():
    print("[1] 파일 존재 여부 확인")
    required = [
        "fare_network_edge.csv",
        "fare_line.csv",
        "fare_tariff.csv",
        "fare_km_rate.csv",
        "fare_rule.csv",
        "fare_zone.csv",
        "fare_zone_member.csv",
    ]
    for f in required:
        path = os.path.join(OUT, f)
        check(os.path.exists(path), f"파일 없음: {f}")


def test_fare_tariff():
    print("[2] fare_tariff.csv 기본요금 수치 확인")
    df = load("fare_tariff.csv")
    if df.empty:
        return

    base = df[df["tariff_type"] == "base"]

    def get_base(fare_class, ptype, pmethod):
        row = base[(base["tariff_class"] == fare_class) &
                   (base["passenger_type"] == ptype) &
                   (base["payment_method"] == pmethod)]
        return int(row.iloc[0]["base_fare"]) if not row.empty else None

    check(get_base("수도권_일반", "adult", "card") == 1550,
          f"수도권_일반 adult card != 1550")
    check(get_base("수도권_일반", "teen", "card") == 900,
          f"수도권_일반 teen card != 900")
    check(get_base("수도권_일반", "child", "card") == 550,
          f"수도권_일반 child card != 550")
    check(get_base("수도권_일반", "elderly", "card") == 0,
          f"수도권_일반 elderly != 0 (무임)")

    # 신분당선 경로 무임 확인
    check(get_base("수도권_신분당선", "elderly", "card") == 0,
          f"수도권_신분당선 elderly != 0 (경기철도 판결로 무임 확정)")

    # 공항철도 영종 독립운임 구간 기본요금 1200원
    check(get_base("수도권_공항철도_영종", "adult", "card") == 1200,
          f"수도권_공항철도_영종 adult card != 1200 (독립운임구간 기본요금)")

    # 공항철도 영종 청소년/어린이는 환승운임구간 기본요금 적용
    check(get_base("수도권_공항철도_영종", "teen", "card") == 900,
          f"수도권_공항철도_영종 teen card != 900")
    check(get_base("수도권_공항철도_영종", "child", "card") == 550,
          f"수도권_공항철도_영종 child card != 550")

    print(f"    fare_tariff base rows: {len(base)}행")
    print(f"    fare_tariff distance_band rows: {len(df[df['tariff_type']=='distance_band'])}행")


def test_distance_bands():
    print("[3] fare_tariff.csv distance_band 구간 연속성 확인")
    df = load("fare_tariff.csv")
    if df.empty:
        return

    bands = df[df["tariff_type"] == "distance_band"].copy()

    for rate_class in bands["tariff_class"].unique():
        for ptype in bands[bands["tariff_class"] == rate_class]["passenger_type"].unique():
            sub = bands[(bands["tariff_class"] == rate_class) &
                        (bands["passenger_type"] == ptype)].sort_values("band_start_km")
            starts = sub["band_start_km"].tolist()
            ends = sub["band_end_km"].tolist()

            check(float(starts[0]) == 0,
                  f"{rate_class}/{ptype}: 첫 band_start_km != 0 ({starts[0]})")

            for i in range(len(ends) - 1):
                if pd.isna(ends[i]) or ends[i] == "":
                    check(False,
                          f"{rate_class}/{ptype}: 중간 band_end_km가 비어있음 (마지막 아님)")
                    break
                check(float(ends[i]) == float(starts[i + 1]),
                      f"{rate_class}/{ptype}: 구간 불연속 {ends[i]} → {starts[i+1]}")

    print(f"    distance_band 검사 완료 ({len(bands['tariff_class'].unique())}개 클래스)")


def test_zones():
    print("[4] fare_zone_member.csv 구역 유효성 확인")
    zone_df = load("fare_zone.csv")
    member_df = load("fare_zone_member.csv")
    if zone_df.empty or member_df.empty:
        return

    valid_zones = set(zone_df["transfer_zone_uid"])
    invalid = member_df[~member_df["transfer_zone_uid"].isin(valid_zones)]
    check(invalid.empty,
          f"fare_zone_member에 미등록 zone_uid: {invalid['transfer_zone_uid'].unique()}")

    su = member_df[member_df["transfer_zone_uid"] == "TZ_수도권"]
    check(len(su) > 200,
          f"수도권 구역 역 수 너무 적음: {len(su)}역", is_warning=True)
    print(f"    수도권 구역 역 수: {len(su)}")
    print(f"    fare_zone_member 총: {len(member_df)}행")


def test_network_edges():
    print("[5] fare_network_edge.csv 확인")
    edge_df = load("fare_network_edge.csv")
    line_df = load("fare_line.csv")
    if edge_df.empty or line_df.empty:
        return

    non_transfer = edge_df[edge_df["is_transfer_edge"] == False]
    print(f"    총 엣지: {len(edge_df)}")
    print(f"    노선 엣지: {len(non_transfer)}")
    print(f"    환승 엣지: {len(edge_df) - len(non_transfer)}")

    neg = edge_df[(edge_df["is_transfer_edge"] == False) &
                  (edge_df["distance_km"] <= 0)]
    check(neg.empty,
          f"노선 엣지 중 distance_km <= 0인 항목: {len(neg)}개", is_warning=True)

    check("ktx_line_type" in edge_df.columns,
          "fare_network_edge에 ktx_line_type 컬럼 없음")
    ktx_edges = edge_df[edge_df["ktx_line_type"].notna() &
                        (edge_df["ktx_line_type"] != "")]
    print(f"    KTX 선로 엣지: {len(ktx_edges)}")


def test_km_rates():
    print("[6] fare_km_rate.csv 수치 확인")
    df = load("fare_km_rate.csv")
    if df.empty:
        return

    trains = df[df["mode_type"] == "train"]
    buses = df[df["mode_type"] == "bus"]
    check(len(trains) == 7, f"열차 임률 행 수 != 7 ({len(trains)})")
    check(len(buses) == 6, f"버스 임률 행 수 != 6 ({len(buses)})")

    m = df[df["rate_uid"] == "TR_무궁화"]
    check(not m.empty and float(m.iloc[0]["base_fare_adult"]) == 2600,
          "무궁화 base_fare_adult != 2600")
    check(not m.empty and float(m.iloc[0]["rate_per_km_adult"]) == 64.78,
          "무궁화 rate_per_km_adult != 64.78")

    k = df[df["rate_uid"] == "TR_KTX_고속선"]
    check(not k.empty and float(k.iloc[0]["rate_per_km_adult"]) == 164.41,
          "KTX 고속선 rate_per_km != 164.41")

    for _, row in trains.iterrows():
        check(float(row["intermediate_stop_surcharge_pct"]) == 0.6,
              f"{row['rate_uid']} intermediate_stop_surcharge_pct != 0.6")

    print(f"    fare_km_rate: {len(df)}행 (열차 {len(trains)}, 버스 {len(buses)})")


def test_rules():
    print("[7] fare_rule.csv 확인")
    df = load("fare_rule.csv")
    if df.empty:
        return

    known_types = {
        "zone_surcharge", "partial_base_fare", "nth_use_waiver",
        "flat_surcharge", "independent_fare_seg", "same_line_restriction",
        "time_discount", "transfer_chain", "transfer_incompatible",
    }
    unknown = set(df["rule_type"].unique()) - known_types
    check(not unknown, f"알 수 없는 rule_type: {unknown}", is_warning=True)

    shin = df[(df["rule_type"] == "zone_surcharge") &
              (df["line_uid"] == "FL_신분당선") &
              (df["passenger_type"] == "adult")]
    check(not shin.empty, "신분당선 zone_surcharge adult 없음")
    if not shin.empty:
        check(int(shin["amount"].min()) == 700,
              f"신분당선 최소 추가요금 != 700")
        check(int(shin["amount"].max()) == 2200,
              f"신분당선 최대 추가요금 != 2200")

    by_type = df.groupby("rule_type").size()
    print(f"    fare_rule 총: {len(df)}행")
    for t, n in by_type.items():
        print(f"      {t}: {n}행")


def main():
    print("=" * 50)
    print("fare DB 정합성 검증")
    print("=" * 50)

    test_all_files_exist()
    test_fare_tariff()
    test_distance_bands()
    test_zones()
    test_network_edges()
    test_km_rates()
    test_rules()

    print("=" * 50)
    if ERRORS:
        print(f"FAIL: {len(ERRORS)}개 오류")
        for e in ERRORS:
            print(e)
    else:
        print("PASS: 오류 없음")
    if WARNINGS:
        print(f"경고: {len(WARNINGS)}개")
        for w in WARNINGS:
            print(w)
    print("=" * 50)
    return len(ERRORS) == 0


if __name__ == "__main__":
    ok = main()
    raise SystemExit(0 if ok else 1)
