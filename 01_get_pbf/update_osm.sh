#!/usr/bin/env bash
# update_osm.sh — Geofabrik 한국 OSM PBF 최신 버전 확인 후 다운로드 & 철도 필터링
#
# 실행: bash data/scripts/update_osm.sh  (프로젝트 루트에서)
#
# 동작:
#   1. south-korea-latest.osm.pbf 에 HEAD 요청 → 302 Location 헤더로 버전 파일명 확인
#   2. 로컬에 같은 파일이 없으면 다운로드
#   3. osmium tags-filter 로 철도 요소만 추출 → kr_rail_filtered.osm.pbf

set -euo pipefail

OSM_DIR="01_get_pbf/data"
LATEST_URL="https://download.geofabrik.de/asia/south-korea-latest.osm.pbf"
FILTERED="$OSM_DIR/kr_rail_filtered.osm.pbf"

mkdir -p "$OSM_DIR"

# ── 1. 302 Location 헤더에서 최신 버전 파일명 확인 ────────────────────────────
echo "▶ Geofabrik 최신 버전 확인 중..."
LOCATION=$(curl -sSI --max-time 15 "$LATEST_URL" | grep -i "^Location:" | awk '{print $2}' | tr -d '\r\n')

if [ -z "$LOCATION" ]; then
    echo "  오류: Location 헤더를 찾을 수 없습니다." >&2
    exit 1
fi

REMOTE_FILE=$(basename "$LOCATION")   # e.g. south-korea-260317.osm.pbf
RAW_PBF="$OSM_DIR/$REMOTE_FILE"

echo "  원격 파일: $REMOTE_FILE"
echo "  Location:  $LOCATION"

# ── 2. 이미 같은 버전이 로컬에 있는지 확인 ───────────────────────────────────
if [ -f "$RAW_PBF" ]; then
    echo "  최신 버전 이미 존재: $RAW_PBF"
    if [ -f "$FILTERED" ]; then
        # 원본보다 필터 파일이 더 최신이면 재생성 불필요
        if [ "$FILTERED" -nt "$RAW_PBF" ]; then
            echo "  kr_rail_filtered.osm.pbf 도 최신 상태. 완료."
            exit 0
        fi
    fi
    echo "  kr_rail_filtered.osm.pbf 가 없거나 구버전 → 재생성"
else
    echo "▶ 새 버전 다운로드: $REMOTE_FILE"

    # 구버전 원본 파일 정리
    for old in "$OSM_DIR"/south-korea-*.osm.pbf; do
        [ "$old" = "$RAW_PBF" ] && continue
        [ -f "$old" ] || continue
        echo "  구버전 삭제: $(basename "$old")"
        rm -f "$old"
    done

    # 다운로드 (-L 로 리다이렉트 추적)
    curl -L --progress-bar --max-time 3600 \
        "$LATEST_URL" \
        -o "$RAW_PBF"

    echo "  다운로드 완료: $RAW_PBF"
fi

# ── 3. osmium tags-filter — 철도 요소만 추출 ─────────────────────────────────
echo ""
echo "▶ osmium 필터링 중 (→ kr_rail_filtered.osm.pbf)..."

osmium tags-filter \
    -r \
    "$RAW_PBF" \
    \
    n/railway \
    w/railway \
    r/public_transport \
    r/route=subway \
    r/route=light_rail \
    r/route=tram \
    r/route=train \
    r/route=monorail \
    r/route=railway \
    \
    -o "$FILTERED" \
    --overwrite

echo ""
echo "✅ 완료"
echo "   원본:    $RAW_PBF"
echo "   필터링:  $FILTERED"
echo "   크기:    $(du -sh "$FILTERED" | cut -f1)"

# n/railway=station \
# n/railway=subway \
# n/railway=halt \
# n/railway=stop \
# n/railway=subway_entrance \
# n/railway=train_station_entrance \
# n/public_transport=stop_position \
# n/public_transport=platform \
# \
# w/railway=rail \
# w/railway=subway \
# w/railway=light_rail \
# w/railway=monorail \
# w/railway=tram \
# w/railway=platform \
# w/railway=station \
# w/railway=halt \
# w/public_transport=platform \
# \
# r/type=public_transport \
# r/type=route 