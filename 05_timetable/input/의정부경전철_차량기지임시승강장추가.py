# uv run 05_timetable/input/의정부경전철_차량기지임시승강장추가.py

import os
import csv
import re

# ==========================================
# 1. 시각표 데이터 (주중/주말 및 방향별)
# ==========================================

# [상행] 차량기지임시승강장 -> 탑석 출발 시각 (차량기지 출발 기준)
depot_up_day_txt = """
06시 04 20 44 | 07시 12 36 | 08시 00 24 48 | 09시 12 39 | 10시 01 34 
11시 01 23 56 | 12시 29 57 | 13시 30 57 | 14시 30 58 | 15시 31 58 
16시 31 59 | 17시 24 49 | 18시 09 29 53 | 19시 17 41 | 20시 01 31 56 
21시 26 56 | 22시 26 50
"""
depot_up_sas_txt = """
06시 04 20 44 | 07시 10 40 | 08시 10 40 | 09시 10 40 | 10시 10 40
11시 10 40 | 12시 10 40 | 13시 10 40 | 14시 10 40 | 15시 10 40
16시 10 40 | 17시 10 40 | 18시 10 40
19시 04 28 52 | 20시 22 52 | 21시 28 | 22시 00 32 48
"""

# [하행] 탑석 -> 차량기지임시승강장 이동 시각 (탑석 출발 기준)
tapseok_down_day_txt = """
5시 50 | 6시 10 30 56 | 7시 16 40 | 8시 4 28 52 | 9시 16 44 | 10시 8 40
11시 7 29 | 12시 2 35 | 13시 3 36 | 14시 3 36 | 15시 4 37 | 16시 4 37
17시 5 32 54 | 18시 13 33 57 | 19시 21 45 | 20시 9 35 | 21시 5 35 | 22시 4 34
"""
tapseok_down_sas_txt = """
5시 50 | 6시 10 30 48 | 7시 20 48 | 8시 18 48 | 9시 18 48 | 10시 18 48
11시 18 48 | 12시 18 48 | 13시 18 48 | 14시 18 48 | 15시 18 48
16시 18 48 | 17시 18 48 | 18시 18 48
19시 12 36 | 20시 0 30 | 21시 0 36 | 22시 4 36
"""

# ==========================================
# 2. 유틸리티 함수
# ==========================================

def parse_times(text):
    text = re.sub(r'(\d+)\s*시', r'\1시', text)
    times = []
    current_hour = 0
    tokens = text.replace('\n', ' ').replace('|', ' ').split()
    for token in tokens:
        if '시' in token:
            current_hour = int(re.sub(r'\D', '', token))
        else:
            num = re.sub(r'\D', '', token)
            if num:
                times.append(current_hour * 60 + int(num))
    return sorted(times)

def time_to_mins(t_str):
    if not t_str: return -1
    parts = t_str.split(':')
    return int(parts[0]) * 60 + int(parts[1])

def mins_to_time(m):
    return f"{m // 60:02d}:{m % 60:02d}:00"

# ==========================================
# 3. 메인 파일 처리 로직
# ==========================================

def process_timetable():
    input_file = "05_timetable/input/의정부경전철_raw.csv"
    output_file = "05_timetable/input/의정부경전철.csv"
    
    # 시간표 메모리 로드 (중복 매칭 방지를 위해 pop 방식으로 소모)
    up_day = parse_times(depot_up_day_txt)
    up_sas = parse_times(depot_up_sas_txt)
    down_day = parse_times(tapseok_down_day_txt)
    down_sas = parse_times(tapseok_down_sas_txt)

    # 1. 파일 읽기
    with open(input_file, 'r', encoding='utf-8-sig') as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = list(reader)

    # 2. 열차 운행(Run) 단위로 그룹화 (열차도착시간이 비어있으면 새로운 열차의 시작으로 간주)
    runs = []
    current_run = []
    for row in rows:
        if row[6] == '':  # 열차도착시간 (Index 6)
            if current_run:
                runs.append(current_run)
            current_run = [row]
        else:
            current_run.append(row)
    if current_run:
        runs.append(current_run)

    # 3. 열차 그룹별 처리 로직 적용
    processed_runs = []
    for run in runs:
        day_type = run[0][2] # 주중주말 (Index 2)
        
        # [상행] 탑석에서 출발하는 열차인지 확인
        if run[0][1] == '탑석':
            tapseok_dep_m = time_to_mins(run[0][7]) # 첫 역의 출발시간
            schedule = up_day if day_type == 'DAY' else up_sas
            
            matched_d = None
            for d in schedule:
                # 차량기지 출발(D) 후 4~30분 이내에 탑석에서 출발하는 열차 매칭
                if 4 <= (tapseok_dep_m - d) <= 30:
                    matched_d = d
                    schedule.remove(d)
                    break
                    
            if matched_d:
                for r in run: r[8] = '차량기지임시승강장' # 모든 행의 출발역(Index 8) 변경
                run[0][6] = mins_to_time(matched_d + 4) # 기존 탑석역 도착시간 업데이트
                
                # 차량기지임시승강장 출발 행 생성 및 맨 앞에 삽입
                new_row = list(run[0])
                new_row[1], new_row[6], new_row[7] = '차량기지임시승강장', '', mins_to_time(matched_d)
                run.insert(0, new_row)

        # [하행] 탑석에서 종착하는 열차인지 확인
        elif run[-1][1] == '탑석':
            tapseok_arr_m = time_to_mins(run[-1][6]) # 마지막 역의 도착시간
            schedule = down_day if day_type == 'DAY' else down_sas
            
            matched_t = None
            for t in schedule:
                # 탑석 도착 후 0~30분 이내에 차량기지로 향하는 열차 매칭
                if 0 <= (t - tapseok_arr_m) <= 30:
                    matched_t = t
                    schedule.remove(t)
                    break
                    
            if matched_t:
                for r in run: r[9] = '차량기지임시승강장' # 모든 행의 도착역(Index 9) 변경
                run[-1][7] = mins_to_time(matched_t) # 기존 탑석역 출발시간 업데이트
                
                # 차량기지임시승강장 도착 행 생성 및 맨 끝에 삽입
                new_row = list(run[-1])
                new_row[1], new_row[6], new_row[7] = '차량기지임시승강장', mins_to_time(matched_t + 4), ''
                run.append(new_row)

        processed_runs.extend(run)

    # 4. 파일 저장
    os.makedirs(os.path.dirname(output_file), exist_ok=True)
    with open(output_file, 'w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(processed_runs)
        
    print(f"완료! 총 {len(runs)}개의 열차 흐름을 분석하여 '{output_file}'에 저장했습니다.")

if __name__ == "__main__":
    process_timetable()