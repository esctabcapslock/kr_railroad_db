"""
05_timetable/process_timetable.py

시간표 CSV → station_uid 매핑 + 운행계통(route) + 플랫폼 배정 + Block Transfer
출력: data/station_mapping.csv, route.csv, route_stop.csv, trip.csv, block_transfer.csv
"""

import os, re, json, math, hashlib
from collections import defaultdict
import pandas as pd

ROOT    = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE    = os.path.dirname(os.path.abspath(__file__))
IN_DIR  = os.path.join(BASE, 'input')
OUT_DIR = os.path.join(BASE, 'data')
os.makedirs(OUT_DIR, exist_ok=True)

# ═══════════════════════════════════════════════════════════════
# 1. 입력 파일 로드 & 정규화
# ═══════════════════════════════════════════════════════════════

FILES = [
    ('korail_timetable.csv',        'korail'),
    ('smrt_timetable_20260212.csv', 'smrt'),
    ('신분당선.csv',                  '신분당선'),
    ('GTX-A.csv',                   'gtx_a'),
    ('용인경전철.csv',                '용인경전철'),
    ('인천국제공항철도.csv',         '인천국제공항철도'),
    ('대전교통공사_20240930_변환.csv',     '대전교통공사'),
    ('대구교통공사_20251231_변환.csv',     '대구교통공사'),
    ('부산-김해경전철_20220516_변환.csv', '부산김해경전철'),
    ('부산교통공사_20220831_변환.csv',     '부산교통공사'),
    ('신림선.csv',     'smrt'),
    ('우이신설선.csv',     'smrt'),
    ('의정부경전철.csv',     '의정부경전철'),
    ('인천1호선.csv',     '인천교통공사'),
    ('인천2호선.csv',     '인천교통공사'),
    ('인천2호선.csv',     '인천교통공사'),
    ('광주1호선.csv',     '광주교통공사'),
    ('김포골드.csv',     '김포 골드라인'),
]

COLS = ['호선','역사명','주중주말','방향','급행여부','열차코드',
        '열차도착시간','열차출발시간','출발역','도착역', '서비스종류']

STATION_NAME_MAP = {
    '신창':       '신창(순천향대)',  
    '쌍용':       '쌍용(나사렛대)',  
    '홍성(출발)': '홍성',
    '홍성(도착)': '홍성',
    '청라언덕3':  '청라언덕',       
    '명덕3':      '명덕',            
}

STATION_NAME_MAP_SRC = {
    ('대전교통공사', '대전'): '대전역',  
}

def norm_station_name(name, src=None):
    if src and (src, name) in STATION_NAME_MAP_SRC:
        return STATION_NAME_MAP_SRC[(src, name)]
    return STATION_NAME_MAP.get(name, name)

def parse_sec(t):
    if pd.isna(t) or str(t).strip() == '':
        return None
    p = str(t).strip().split(':')
    try:
        h, m = int(p[0]), int(p[1])
        s = int(float(p[2])) if len(p) > 2 else 0
        return h*3600 + m*60 + s
    except Exception:
        return None

frames = []
for fname, src in FILES:
    df = pd.read_csv(os.path.join(IN_DIR, fname), low_memory=False)
    
    df.rename(columns={
        '열차번호': '열차코드',
        '도착시간': '열차도착시간',
        '출발시간': '열차출발시간'
    }, inplace=True)
    
    df['source_file'] = src
    if '역사코드' not in df.columns:
        df['역사코드'] = None
    
    df['열차코드'] = df['열차코드'].astype(str)
    if df['열차코드'].str.match(r'^\d+$').all():
        df['열차코드'] = df['호선'].astype(str) + '_' + df['열차코드']
    
    target_cols = ['source_file'] + COLS + ['역사코드']

    for col in target_cols:
        if col not in df.columns:
            df[col] = None

    frames.append(df[target_cols])

tt = pd.concat(frames, ignore_index=True)
tt['arrival_sec']   = tt['열차도착시간'].apply(parse_sec)
tt['departure_sec'] = tt['열차출발시간'].apply(parse_sec)
tt['stop_sec'] = tt.apply(
    lambda r: r['departure_sec'] if pd.notna(r['departure_sec']) else r['arrival_sec'], axis=1)

def _midnight_transform(s: pd.Series) -> pd.Series:
    vals = s.values.astype(float)
    valid = vals[~pd.isna(vals)]
    if len(valid) and valid.max() >= 22 * 3600:
        vals = [v + 86400 if (v == v and v < 6 * 3600) else v for v in vals]
    return pd.Series(vals, index=s.index)

tt['stop_sec'] = (tt.groupby(['source_file', '호선', '열차코드', '주중주말'])['stop_sec']
                    .transform(_midnight_transform))

print(f"총 시간표 행: {len(tt):,}")

# ═══════════════════════════════════════════════════════════════
# 2. 서비스 종류 분류
# ═══════════════════════════════════════════════════════════════

ILBAN_KW = ['무궁화', 'ITX', '새마을', '누리로', '마음', '누리로']

def classify(row):
    raw_svc = str(row.get('서비스종류', '')).strip()
    raw_line = str(row.get('호선', '')).strip()
    
    # 1. 광역전철인 경우 (일반/급행 구분 유지)
    if raw_svc == '광역전철':
        if str(row.get('급행여부', '0')).strip() == '1':
            return '급행전철'
        return '일반전철'

    # 2. 원본 서비스종류(등급)가 명확한 경우 그대로 반환 (KTX, SRT, 무궁화, ITX-새마을 등)
    if raw_svc and raw_svc != 'nan' and raw_svc != 'None':
        return raw_svc

    # 3. 원본 정보가 부실한 경우 열차코드(이름)로 등급 유추 (Fallback)
    code = str(row['열차코드']).upper()
    if 'KTX-산천' in code: return 'KTX-산천'
    if 'KTX_산천' in code: return 'KTX_산천'
    if 'KTX-청룡' in code: return 'KTX-청룡'
    if 'KTX-이음' in code: return 'KTX-이음'
    if 'KTX' in code: return 'KTX'
    if 'SRT' in code: return 'SRT'
    if 'ITX' in code: return 'ITX'
    if 'ITX-새마을' in code: return 'ITX-새마을'
    if 'ITX-마음' in code: return 'ITX-마음'
    if 'ITX-청춘' in code: return 'ITX-청춘'
    if '새마을' in code: return '새마을'
    if '무궁화' in code: return '무궁화'
    if '누리로' in code: return '누리로'

    
    # 4. 일반열차 키워드도 안 걸리면 전철 급행여부로 판단
    if str(row.get('급행여부', '0')).strip() == '1':
        if raw_line == '공항철도':
            return '공항철도 직통열차'
        else:
            return '급행전철'
        
    return '일반전철'


tt['서비스종류'] = tt.apply(classify, axis=1)
print("서비스종류:", tt['서비스종류'].value_counts().to_dict())

# ═══════════════════════════════════════════════════════════════
# 3. 참조 데이터 로드
# ═══════════════════════════════════════════════════════════════

UID_DIR  = os.path.join(ROOT, '03_unique_id', 'data')
PF_PATH  = os.path.join(ROOT, '04_platform_exit', 'data', 'platform.csv')
RAW_DIR  = os.path.join(ROOT, '00_raw_data', 'data')

df_k     = pd.read_csv(os.path.join(UID_DIR, 'stop_korail_unique.csv'))
df_m     = pd.read_csv(os.path.join(UID_DIR, 'stop_metro_unique.csv'))
df_pf    = pd.read_csv(PF_PATH)
df_lm    = pd.read_csv(os.path.join(RAW_DIR, 'line_metro.csv'))
df_lk    = pd.read_csv(os.path.join(RAW_DIR, 'line.csv'))

# ═══════════════════════════════════════════════════════════════
# 4. 호선 → 노선명 정규화 매핑
# ═══════════════════════════════════════════════════════════════

KR_LINE = {
    '경부선':       '경부고속선',
    '호남선':       '호남고속선',
    '강릉선':       '경강선 (원주~강릉)',
    '중앙선':       '중앙선',
    '전라선':       '전라선',
    '경전선':       '경전선',
    '동해선(강릉)': '경강선 (원주~강릉)',
    '동해선(포항)': '동해선 (태화강~삼척)',
    '중부내륙선':   '중부내륙선',
    '경강선':            '경강선 (성남~여주)',
    '경의중앙선':        '경의선',
    '경춘선':            '경춘선',
    '수인분당선':        '분당선',
    '동해선':            '동해선 (부산진~태화강)',
    '서해선':            '서해선 (대곡~원시)',
    '대경선':            '동해선 (부산진~태화강)',
    'GTX-A':             '수도권 광역급행철도 에이선',
    '신분당선':           '신분당선',
    '용인경전철':         '용인 에버라인',
    '목포보성선':         '목포보성선',
}

METRO_LINE = {}
for _, row in df_lm.iterrows():
    name = str(row['name']).strip()
    METRO_LINE[name] = name
    
for _, row in df_lm.iterrows():
    name = str(row['name']).strip()
    alias = str(row.get('alias', '') or '')
    for a in [x.strip() for x in alias.split(',') if x.strip()]:
        if a not in METRO_LINE:
            METRO_LINE[a] = name

SMRT_LINE = {
    '1': '서울 도시철도 1호선',
    '2': '서울 도시철도 2호선',
    '3': '서울 도시철도 3호선',
    '4': '서울 도시철도 4호선',
    '5': '서울 도시철도 5호선',
    '6': '서울 도시철도 6호선',
    '7': '수도권 전철 7호선',
    '8': '수도권 전철 8호선',
    '9': '서울 도시철도 9호선',
}

LOCAL_LINE_MAP = {
    ('부산교통공사', '1'): '부산 도시철도 1호선',
    ('부산교통공사', '2'): '부산 도시철도 2호선',
    ('부산교통공사', '3'): '부산 도시철도 3호선',
    ('부산교통공사', '4'): '부산 도시철도 4호선',
    ('대구교통공사', '1'): '대구 도시철도 1호선',
    ('대구교통공사', '2'): '대구 도시철도 2호선',
    ('대구교통공사', '3'): '대구 도시철도 3호선',
    ('대전교통공사', '1'): '대전 도시철도 1호선',
}

def norm_line(호선, src):
    s = str(호선).strip()
    if (src, s) in LOCAL_LINE_MAP:
        return LOCAL_LINE_MAP[(src, s)]
    if src == 'smrt':
        return SMRT_LINE.get(s, METRO_LINE.get(s, s))
    return KR_LINE.get(s, METRO_LINE.get(s, s))

# ═══════════════════════════════════════════════════════════════
# 5. 역 검색 인덱스 구성 & 스코어링 (별명 감점 삭제)
# ═══════════════════════════════════════════════════════════════

def haversine(lat1, lon1, lat2, lon2):
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat/2)**2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon/2)**2
    return R * 2 * math.asin(min(1.0, math.sqrt(max(0.0, a))))

by_name   = defaultdict(list)
uid_coord = {} 

for db_src, src_df in [('korail', df_k), ('metro', df_m)]:
    has_alias = '별명' in src_df.columns
    for _, r in src_df.iterrows():
        uid  = r['station_uid']
        name = str(r['역명'])
        noson= str(r['노선명'])
        lat  = float(r['osm_lat'])  if pd.notna(r.get('osm_lat')) else None
        lon  = float(r['osm_lon'])  if pd.notna(r.get('osm_lon')) else None
        aliases = []
        if has_alias and pd.notna(r.get('별명')):
            raw_alias = str(r['별명']).replace('"', '').replace("'", "")
            aliases = [a.strip() for a in raw_alias.split(',') if a.strip()]
        
        entry = {'uid': uid, 'name': name, 'noson': noson, 'lat': lat, 'lon': lon,
                 'aliases': aliases, 'db_src': db_src}
                 
        by_name[name].append(entry)
        for al in aliases:
            if all(e['uid'] != uid for e in by_name[al]):
                by_name[al].append(entry)
        if lat and lon:
            uid_coord[uid] = (lat, lon)


def find_station(search_name, noson_target, prev_lat=None, prev_lon=None, radius_km=None, prefer_db=None):
    cands = list(by_name.get(search_name, []))
    if not cands:
        return None, None, None, 'unmatched_no_name'

    scored_cands = []
    for c in cands:
        score = 0
        
        # 1. 노선명 일치도
        if noson_target:
            if c['noson'] == noson_target:
                score += 1000
            elif noson_target in c['noson'] or c['noson'] in noson_target:
                score += 500
        
        # [수정] 2. 역명 정확도 (본명 또는 별명이 완벽히 일치하면 압도적 가점 부여하여 ambiguous 탈출)
        if c['name'] == search_name or search_name in c['aliases']:
            score += 5000
            
        # 3. 데이터베이스 선호도
        if prefer_db and c['db_src'] == prefer_db:
            score += 30

        # 4. 거리 및 인접성
        dist = 9999.0
        if prev_lat is not None and prev_lon is not None and c['lat'] is not None and c['lon'] is not None:
            dist = haversine(prev_lat, prev_lon, c['lat'], c['lon'])
            if radius_km and dist <= radius_km:
                score += 300
                score += max(0, 300 - int(dist))

        scored_cands.append((score, dist, c))

    scored_cands.sort(key=lambda x: (-x[0], x[1]))
    best_score, best_dist, best_c = scored_cands[0]
    
    if len(cands) == 1:
        status = 'matched' if best_dist == 9999.0 else 'matched_proximity'
        return best_c['uid'], best_c['lat'], best_c['lon'], status
        
    if best_score < 400 and (prev_lat is None or best_dist > radius_km):
        return None, None, None, 'ambiguous'
        
    if len(scored_cands) > 1:
        second_score, _, _ = scored_cands[1]
        # 둘 다 완벽한 역명/별명 일치(5000점 이상)가 아닌 상황에서의 동점 방어
        if best_score == second_score and best_score < 5000:
            return None, None, None, 'ambiguous'

    status = 'matched_proximity' if best_dist < 9999.0 else 'matched'
    return best_c['uid'], best_c['lat'], best_c['lon'], status

# ═══════════════════════════════════════════════════════════════
# 6. station_uid 매핑 테이블 구축
# ═══════════════════════════════════════════════════════════════

RADIUS = {'고속열차': 100, '일반열차': 100, '급행전철': 50, '일반전철': 50}

mapping = {}

for (src, line, tcode, weekday), grp in tt.groupby(
        ['source_file', '호선', '열차코드', '주중주말'], sort=False):

    grp_s = grp.dropna(subset=['stop_sec']).drop_duplicates(subset=['역사명','stop_sec']).sort_values('stop_sec')
    if grp_s.empty:
        continue

    svc   = grp_s.iloc[0]['서비스종류']
    rad   = RADIUS.get(svc, 50)
    noson = norm_line(line, src)
    
    METRO_SOURCES = {'smrt', '신분당선', 'gtx_a', '용인경전철', '인천국제공항철도',
                     '대전교통공사', '대구교통공사', '부산김해경전철', '부산교통공사'}
    prefer_db = 'metro' if src in METRO_SOURCES else 'korail'

    prev_lat = prev_lon = None

    for i, (_, row) in enumerate(grp_s.iterrows()):
        name_raw = str(row['역사명'])
        name = norm_station_name(name_raw, src)
        key  = (src, str(line), name_raw)

        if i < 2:
            uid, lat, lon, status = find_station(name, noson, prefer_db=prefer_db)
        else:
            uid, lat, lon, status = find_station(name, noson, prev_lat, prev_lon, rad, prefer_db=prefer_db)

        if uid and lat:
            prev_lat, prev_lon = lat, lon

        if key not in mapping:
            mapping[key] = {'uid': uid, 'lat': lat, 'lon': lon,
                            'status': status, 'note': ''}
        else:
            existing = mapping[key]
            if existing['uid'] and uid and existing['uid'] != uid:
                existing['status'] = 'conflict'
                existing['note']   = f'also:{uid}'

rows_map = []
for (src, line, name), val in mapping.items():
    rows_map.append({
        'source_file':  src,
        '호선':          line,
        '역사명':        name,
        'station_uid':  val['uid'] or '',
        'lat':          val['lat'] or '',
        'lon':          val['lon'] or '',
        'match_status': val['status'],
        'match_note':   val['note'],
    })
df_map = pd.DataFrame(rows_map)
df_map.to_csv(os.path.join(OUT_DIR, 'station_mapping.csv'), index=False, encoding='utf-8-sig')

bad = df_map[df_map['match_status'].isin(['unmatched','unmatched_no_name','conflict','ambiguous'])]
print(f"\nstation_mapping: {len(df_map)}개  문제: {len(bad)}개")

# ═══════════════════════════════════════════════════════════════
# 7. 시간표에 station_uid 추가
# ═══════════════════════════════════════════════════════════════

def lookup(row):
    v = mapping.get((str(row['source_file']), str(row['호선']), str(row['역사명'])))
    return v['uid'] if v else None

tt['station_uid'] = tt.apply(lookup, axis=1)

# ═══════════════════════════════════════════════════════════════
# 8. [개편] 운행계통(route) 도출 - "정차 패턴(Sequence) 기준 완벽 분리"
# ═══════════════════════════════════════════════════════════════

def make_uid(*parts):
    s = '|'.join(str(p) for p in parts)
    return 'RT_' + hashlib.md5(s.encode()).hexdigest()[:8]

routes_dict = {}
trip_rows   = []

# 열차(Trip) 단위로 순서를 추출하고 완전히 동일한 패턴(Sequence)끼리만 묶어서 Route 발급
for (src, line, direction, svc, dep_name, arr_name, tcode, weekday), tgrp in tt.groupby(
        ['source_file','호선','방향','서비스종류','출발역','도착역','열차코드','주중주말'], sort=False):

    seq = (tgrp.dropna(subset=['station_uid','stop_sec'])
               .drop_duplicates(subset=['station_uid','stop_sec'])
               .sort_values('stop_sec')['station_uid'].tolist())
               
    # 연속 중복 제거 (정차 직후 출발 등)
    seq = [seq[0]] + [seq[i] for i in range(1, len(seq)) if seq[i] != seq[i-1]]
    
    # 순환 시퀀스 보정 (출도착역이 같고 총 길이가 2인 경우만 무효화)
    if len(seq) == 2 and seq[0] == seq[-1]:
        seq = seq[:-1]
        
    if len(seq) < 2:
        continue

    # 튜플로 만들어 고유 패턴의 키로 사용
    seq_tuple = tuple(seq)

    # Route 고유 식별 키 (노선, 방향, 서비스, 출/도착, 정차패턴)
    route_key = (src, line, direction, svc, dep_name, arr_name, seq_tuple)

    if route_key not in routes_dict:
        ruid = make_uid(line, svc, direction, dep_name, arr_name, '|'.join(seq))
        routes_dict[route_key] = {
            'route_uid':   ruid,
            'source_file': src,
            '호선':         line,
            '방향':         direction,
            '서비스종류':   svc,
            '출발역':       dep_name,
            '도착역':       arr_name,
            'stop_count':  len(seq),
            'stop_uids':   json.dumps(seq, ensure_ascii=False),
        }

    ruid = routes_dict[route_key]['route_uid']

    trip_rows.append({
        'source_file': src,
        '호선':         line,
        '열차코드':     tcode,
        '서비스종류':   svc,
        '주중주말':     weekday,
        'route_uid':   ruid,
    })

df_routes = pd.DataFrame(list(routes_dict.values())).drop_duplicates('route_uid')
df_trips  = pd.DataFrame(trip_rows).drop_duplicates(['source_file','열차코드','주중주말'])

df_routes.to_csv(os.path.join(OUT_DIR, 'route.csv'), index=False, encoding='utf-8-sig')
df_trips.to_csv(os.path.join(OUT_DIR,  'trip.csv'),  index=False, encoding='utf-8-sig')
print(f"\nroute.csv: {len(df_routes)}개  trip.csv: {len(df_trips)}개")

# ═══════════════════════════════════════════════════════════════
# 9. 플랫폼 배정
# ═══════════════════════════════════════════════════════════════

pf_by_station = defaultdict(list)
for _, r in df_pf.iterrows():
    pf_by_station[r['station_uid']].append({
        'uid':     r['platform_uid'],
        'dirs':    str(r.get('direction_station_uids', '') or ''),
        'virtual': bool(r.get('is_virtual', True)),
    })

rs_rows = []
for _, route in df_routes.iterrows():
    ruid  = route['route_uid']
    stops = json.loads(route['stop_uids'])

    for order, suid in enumerate(stops):
        next_uid = stops[order + 1] if order + 1 < len(stops) else None
        pfs = pf_by_station.get(suid, [])

        pf_uid = note = ''
        if not pfs:
            note = 'no_platform'
        elif len(pfs) == 1:
            pf_uid = pfs[0]['uid']
            note   = 'virtual' if pfs[0]['virtual'] else ''
        else:
            matched = None
            if next_uid:
                for pf in pfs:
                    if next_uid in pf['dirs']:
                        matched = pf['uid']
                        break
            pf_uid = matched or pfs[0]['uid']
            note   = '' if matched else 'ambiguous'

        rs_rows.append({
            'route_uid':     ruid,
            'stop_order':    order,
            'station_uid':   suid,
            'platform_uid':  pf_uid,
            'platform_note': note,
        })

uid_name = {}
for _, r in df_k.iterrows():
    uid_name[r['station_uid']] = str(r['역명'])
for _, r in df_m.iterrows():
    if r['station_uid'] not in uid_name:
        uid_name[r['station_uid']] = str(r['역명'])

df_rs = pd.DataFrame(rs_rows)
df_rs.insert(df_rs.columns.get_loc('platform_uid'), '역명',
             df_rs['station_uid'].map(uid_name).fillna(''))
df_rs.to_csv(os.path.join(OUT_DIR, 'route_stop.csv'), index=False, encoding='utf-8-sig')
print(f"route_stop.csv: {len(df_rs):,}행")

# ═══════════════════════════════════════════════════════════════
# 10. 순환선 Block Transfer 처리
# ═══════════════════════════════════════════════════════════════

def sec_str(s):
    s = int(s)
    return f"{s//3600:02d}:{(s%3600)//60:02d}:{s%60:02d}"

def uid_of(src, line, name):
    v = mapping.get((src, str(line), name))
    return v['uid'] if v else None

def find_block_transfers(line_tt, arrive_uid, depart_uid, max_gap=300):
    results = []
    trip_max = line_tt.groupby(['열차코드','주중주말'])['stop_sec'].max()
    trip_min = line_tt.groupby(['열차코드','주중주말'])['stop_sec'].min()

    arrive_rows = line_tt[line_tt['station_uid'] == arrive_uid].copy()
    depart_rows = line_tt[line_tt['station_uid'] == depart_uid].copy()

    for weekday in ['DAY', 'SAT', 'END']:
        arr = arrive_rows[arrive_rows['주중주말'] == weekday].copy()
        dep = depart_rows[depart_rows['주중주말'] == weekday].copy()

        arr = arr[arr.apply(
            lambda r: trip_max.get((r['열차코드'], weekday), -1) == r['stop_sec'], axis=1)]
        dep = dep[dep.apply(
            lambda r: trip_min.get((r['열차코드'], weekday), -1) == r['stop_sec'], axis=1)]

        for _, ar in arr.iterrows():
            at  = ar['stop_sec']
            best = None
            for _, dr in dep.sort_values('stop_sec').iterrows():
                dt  = dr['stop_sec']
                gap = dt - at
                if gap <= 0:
                    continue
                if gap > max_gap:
                    break
                if best is None or gap < best['gap_seconds']:
                    best = {
                        'source_file':        ar['source_file'],
                        '주중주말':            weekday,
                        'arriving_trip':       ar['열차코드'],
                        'arriving_direction':  ar['방향'],
                        'arriving_time':       sec_str(at),
                        'departing_trip':      dr['열차코드'],
                        'departing_direction': dr['방향'],
                        'departing_time':      sec_str(dt),
                        'junction_arrive_uid': arrive_uid,
                        'junction_depart_uid': depart_uid,
                        'gap_seconds':         int(gap),
                    }
            if best:
                results.append(best)
    return results

bt_rows = []

seongsu_uid = uid_of('smrt', '2', '성수')
if seongsu_uid:
    line2_tt = tt[(tt['source_file']=='smrt') & (tt['호선'].astype(str)=='2')]
    bt2 = find_block_transfers(line2_tt, seongsu_uid, seongsu_uid, max_gap=90)
    bt_rows.extend(bt2)
    print(f"2호선 block transfer: {len(bt2)}쌍")

eungam_uid = uid_of('smrt', '6', '응암')
if eungam_uid:
    line6_tt = tt[(tt['source_file']=='smrt') & (tt['호선'].astype(str)=='6')]
    bt6 = find_block_transfers(line6_tt, eungam_uid, eungam_uid, max_gap=180)
    bt_rows.extend(bt6)
    print(f"6호선 block transfer: {len(bt6)}쌍")

df_bt = pd.DataFrame(bt_rows)
df_bt.to_csv(os.path.join(OUT_DIR, 'block_transfer.csv'), index=False, encoding='utf-8-sig')
print(f"block_transfer.csv: {len(df_bt)}쌍")

print("\n✅ 완료")
