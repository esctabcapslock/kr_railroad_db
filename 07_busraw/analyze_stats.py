"""
서울 버스 정류장 운행 통계 분석 및 시각화
- 구간거리 vs 실제 통행시간 분포
- 거리 추정 정확도 (haversine × 1.1 vs 실제)
- 기존/개선 속도 공식 vs 실측 비교
"""

import math
import os
import sys

import matplotlib
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
import pandas as pd

matplotlib.rcParams["font.family"] = ["AppleGothic", "NanumGothic", "DejaVu Sans"]
matplotlib.rcParams["axes.unicode_minus"] = False

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INPUT_SEOUL = os.path.join(ROOT, "07_busraw", "input", "서울특별시")
OUT_DIR = os.path.join(ROOT, "07_busraw", "out")

STAT_FILE = os.path.join(INPUT_SEOUL, "정류장 운행 통계.csv")
STOP_FILE = [f for f in os.listdir(INPUT_SEOUL) if f.startswith("서울시버스정류소위치정보")][0]


# ─── 데이터 로드 ────────────────────────────────────────────────────────────

def load_stats() -> pd.DataFrame:
    df = pd.read_csv(STAT_FILE, encoding="utf-8-sig", dtype=str)
    df = df.apply(lambda c: c.str.replace("\ufeff", "", regex=False))
    for col in ["구간거리", "통과시간누계", "누계건수", "정차시간누계"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    # 유효 행만
    df = df[(df["누계건수"] > 0) & (df["통과시간누계"] > 0) & (df["구간거리"] > 0)].copy()
    df["transit_sec"] = df["통과시간누계"] / df["누계건수"]
    df["speed_kmh"] = df["구간거리"] / df["transit_sec"] * 3.6
    # 이상치 제거 (속도 > 120 km/h)
    df = df[df["speed_kmh"] < 120].copy()
    return df


def load_stop_coords() -> dict[str, tuple[float, float]]:
    df = pd.read_excel(os.path.join(INPUT_SEOUL, STOP_FILE))
    result = {}
    for _, r in df.iterrows():
        nid = str(int(r["NODE_ID"])) if pd.notna(r["NODE_ID"]) else None
        if nid and pd.notna(r["X좌표"]) and pd.notna(r["Y좌표"]):
            result[nid] = (float(r["Y좌표"]), float(r["X좌표"]))  # (lat, lon)
    return result


def haversine_m(lat1, lon1, lat2, lon2) -> float:
    R = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


# ─── 속도 추정 공식 ──────────────────────────────────────────────────────────

def formula_old(dist_m: float) -> float:
    """기존: 5km 미만 30km/h + 60s, 이상 70km/h"""
    if dist_m < 5_000:
        return dist_m / 30_000 * 3_600 + 60
    return dist_m / 70_000 * 3_600


def formula_new(dist_m: float) -> float:
    """개선: 실측 기반 경험식 (bus_common.estimate_travel_time_sec 동일 로직)"""
    if dist_m <= 0:
        return 0
    speed_kmh = max(8.0, min(12.0 + 0.018 * dist_m, 70.0))
    return max(45, dist_m / (speed_kmh / 3.6))


# ─── 구간 거리 비교 데이터 구성 ──────────────────────────────────────────────

def build_distance_comparison(stats_df: pd.DataFrame,
                               coords: dict) -> pd.DataFrame:
    """연속 정류장 쌍 → haversine vs 실제 구간거리"""
    stat_raw = pd.read_csv(STAT_FILE, encoding="utf-8-sig", dtype=str)
    stat_raw = stat_raw.apply(lambda c: c.str.replace("\ufeff", "", regex=False))
    stat_raw["구간거리"] = pd.to_numeric(stat_raw["구간거리"], errors="coerce")
    stat_raw["노드순번"] = pd.to_numeric(stat_raw["노드순번"], errors="coerce")
    stat_raw = stat_raw.sort_values(["노선ID", "노드순번"])

    rows = []
    prev_nid = None
    prev_rid = None
    for _, r in stat_raw.iterrows():
        rid = str(r["노선ID"])
        nid = str(r["노드ID"])
        actual_m = r["구간거리"]
        if (rid == prev_rid and prev_nid is not None
                and pd.notna(actual_m) and actual_m > 50):
            c1 = coords.get(prev_nid)
            c2 = coords.get(nid)
            if c1 and c2:
                hav = haversine_m(c1[0], c1[1], c2[0], c2[1])
                if hav > 10:
                    rows.append({
                        "actual_m": actual_m,
                        "haversine_m": hav,
                        "ratio": actual_m / hav,
                    })
        prev_nid = nid
        prev_rid = rid

    return pd.DataFrame(rows)


# ─── 버킷 집계 헬퍼 ─────────────────────────────────────────────────────────

DIST_BINS = [0, 200, 400, 600, 800, 1200, 2000, 3000, 5000, 99999]
DIST_LABELS = ["0-200", "200-400", "400-600", "600-800",
               "800-1200", "1200-2000", "2000-3000", "3000-5000", "5000+"]


def bucket_stats(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["bucket"] = pd.cut(df["구간거리"], bins=DIST_BINS, labels=DIST_LABELS, right=False)
    grp = df.groupby("bucket", observed=True)
    agg = grp["transit_sec"].agg(["median", "count"]).rename(
        columns={"median": "actual_med", "count": "n"}
    )
    # 공식 평가에 산술 중간점 대신 구간 거리 실제 중앙값 사용
    dist_med = grp["구간거리"].median()
    agg["old_formula"] = [formula_old(m) for m in dist_med]
    agg["new_formula"] = [formula_new(m) for m in dist_med]
    agg["speed_med"] = grp["speed_kmh"].median()
    agg["dist_med"] = dist_med
    return agg.reset_index()


# ─── 시각화 ─────────────────────────────────────────────────────────────────

def plot(stats_df: pd.DataFrame, dist_df: pd.DataFrame):
    fig, axes = plt.subplots(2, 2, figsize=(14, 10))
    fig.suptitle("서울 버스 통계 분석 — 거리·시간 추정 검증", fontsize=14, fontweight="bold")

    # ── [0,0] 구간 거리 분포 ─────────────────────────────────────────────
    ax = axes[0, 0]
    clipped = stats_df["구간거리"].clip(upper=3000)
    ax.hist(clipped, bins=60, color="#4C72B0", edgecolor="white", linewidth=0.3)
    ax.set_title("구간 거리 분포 (서울, 3km 이하)")
    ax.set_xlabel("구간 거리 (m)")
    ax.set_ylabel("빈도")
    ax.xaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"{x:,.0f}"))
    median_d = stats_df["구간거리"].median()
    ax.axvline(median_d, color="red", linestyle="--", linewidth=1.2,
               label=f"중앙값 {median_d:.0f}m")
    ax.legend(fontsize=9)

    # ── [0,1] 유효 속도 vs 구간 거리 (hex bin) ──────────────────────────
    ax = axes[0, 1]
    mask = (stats_df["구간거리"] <= 3000) & (stats_df["speed_kmh"] <= 80)
    x = stats_df.loc[mask, "구간거리"].values
    y = stats_df.loc[mask, "speed_kmh"].values
    hb = ax.hexbin(x, y, gridsize=50, cmap="YlOrRd", mincnt=1, bins="log")
    fig.colorbar(hb, ax=ax, label="log(빈도)")
    # 버킷 중앙값 오버레이
    bk = bucket_stats(stats_df)
    mid_m = [(DIST_BINS[i] + DIST_BINS[i + 1]) / 2 for i in range(len(DIST_LABELS))]
    ax.plot(mid_m[:7], bk["speed_med"].values[:7], "o-",
            color="royalblue", linewidth=2, markersize=6, label="실측 중앙값")
    ax.set_title("유효 속도 vs 구간 거리")
    ax.set_xlabel("구간 거리 (m)")
    ax.set_ylabel("유효 속도 (km/h)")
    ax.legend(fontsize=9)

    # ── [1,0] 공식 비교: 기존 vs 개선 vs 실측 ──────────────────────────
    ax = axes[1, 0]
    bk = bucket_stats(stats_df)
    x_pos = np.arange(len(bk))
    w = 0.28
    ax.bar(x_pos - w, bk["actual_med"], width=w, label="실측 중앙값", color="#4C72B0")
    ax.bar(x_pos,     bk["old_formula"], width=w, label="기존 공식", color="#DD8452",
           alpha=0.85)
    ax.bar(x_pos + w, bk["new_formula"], width=w, label="개선 공식", color="#55A868",
           alpha=0.85)
    ax.set_title("통행시간 추정 공식 비교 (구간 거리 버킷별)")
    ax.set_xlabel("구간 거리 버킷")
    ax.set_ylabel("통행시간 (초)")
    ax.set_xticks(x_pos)
    ax.set_xticklabels(bk["bucket"], rotation=30, ha="right", fontsize=8)
    ax.legend(fontsize=9)
    # 오차율 표시 (개선 공식)
    for i, row in bk.iterrows():
        if row["actual_med"] > 0:
            err = (row["new_formula"] - row["actual_med"]) / row["actual_med"] * 100
            ax.text(i + w, row["new_formula"] + 2, f"{err:+.0f}%",
                    ha="center", fontsize=7, color="#2d6a2d")

    # ── [1,1] haversine 비율 분포 ────────────────────────────────────────
    ax = axes[1, 1]
    # 신뢰할 수 있는 단거리 구간만 (haversine 100-600m, ratio 0.5~3)
    reliable = dist_df[
        (dist_df["haversine_m"] >= 100) &
        (dist_df["haversine_m"] <= 600) &
        (dist_df["ratio"] >= 0.3) &
        (dist_df["ratio"] <= 4.0)
    ]
    ax.hist(reliable["ratio"], bins=60, color="#8172B3", edgecolor="white", linewidth=0.3)
    med_r = reliable["ratio"].median()
    ax.axvline(med_r, color="red", linestyle="--", linewidth=1.5,
               label=f"중앙값 {med_r:.3f}")
    ax.axvline(1.1, color="orange", linestyle=":", linewidth=1.5,
               label="기존 가정 × 1.1")
    ax.set_title("실제거리 / haversine 비율 (100-600m 구간)")
    ax.set_xlabel("비율 (실제 / haversine)")
    ax.set_ylabel("빈도")
    ax.legend(fontsize=9)

    fig.tight_layout()
    out_path = os.path.join(OUT_DIR, "bus_stats_analysis.png")
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    print(f"  saved → {out_path}")
    plt.show()


# ─── 메인 ────────────────────────────────────────────────────────────────────

def main():
    print("=== analyze_stats ===")
    print("통계 파일 로드 중...")
    stats_df = load_stats()
    print(f"  유효 구간: {len(stats_df):,}행")

    print("정류장 좌표 로드 중...")
    coords = load_stop_coords()
    print(f"  좌표 보유 정류장: {len(coords):,}개")

    print("연속 구간 haversine 비교 구성 중...")
    dist_df = build_distance_comparison(stats_df, coords)
    print(f"  비교 가능 구간 쌍: {len(dist_df):,}개")

    # 요약 통계 출력
    bk = bucket_stats(stats_df)
    print("\n[구간 거리 버킷별 통행시간 비교]  (공식 평가 기준: 버킷 내 거리 중앙값)")
    print(f"{'버킷':>12} {'중앙거리':>8} {'n':>7} {'실측(s)':>8} {'기존공식':>8} {'개선공식':>8} {'오차%':>7}")
    for _, row in bk.iterrows():
        if row["actual_med"] > 0:
            err = (row["new_formula"] - row["actual_med"]) / row["actual_med"] * 100
            print(f"{row['bucket']:>12} {row['dist_med']:>7.0f}m {row['n']:>7,.0f}"
                  f" {row['actual_med']:>8.1f} {row['old_formula']:>8.1f}"
                  f" {row['new_formula']:>8.1f} {err:>+7.1f}%")

    reliable = dist_df[
        (dist_df["haversine_m"] >= 100) &
        (dist_df["haversine_m"] <= 600) &
        (dist_df["ratio"].between(0.3, 4.0))
    ]
    print(f"\n[거리 비율 (haversine 100-600m)] 중앙값={reliable['ratio'].median():.3f}"
          f"  평균={reliable['ratio'].mean():.3f}  std={reliable['ratio'].std():.3f}")

    print("\n시각화 생성 중...")
    plot(stats_df, dist_df)
    print("done.")


if __name__ == "__main__":
    main()
