import pandas as pd
import os
import hashlib

# 1. 출력 디렉토리 생성
output_dir = '03_unique_id/data'
os.makedirs(output_dir, exist_ok=True)

# 2. 고유 ID 생성 함수 (재현성을 위해 해시 사용)
def generate_unique_id(row, columns):
    # 지정된 컬럼의 값을 문자열로 결합 (결측치는 빈 문자열로 처리)
    combined_string = "_".join([str(row[col]) if pd.notnull(row[col]) else "" for col in columns])
    # MD5 해시 생성 후 앞 10자리와 접두사 'ST_'를 붙여 고유 ID 생성
    return "ST_" + hashlib.md5(combined_string.encode('utf-8')).hexdigest()[:10]

# ==========================================
# 3. 도시철도 (Metro) 처리
# 기준: (지역, 노선명, 역명, osm_id)
# ==========================================
metro_file_path = '02_join_osm_railway_station/data/stop_metro_osm.csv'
df_metro = pd.read_csv(metro_file_path)

metro_keys = ['지역', '노선명', '역명', 'osm_id']
# 공통 키 이름인 'station_uid' 적용
df_metro['station_uid'] = df_metro.apply(lambda row: generate_unique_id(row, metro_keys), axis=1)

# 식별하기 쉽게 station_uid 컬럼을 맨 앞으로 이동
cols_metro = ['station_uid'] + [c for c in df_metro.columns if c != 'station_uid']
df_metro = df_metro[cols_metro]

metro_output_path = os.path.join(output_dir, 'stop_metro_unique.csv')
df_metro.to_csv(metro_output_path, index=False, encoding='utf-8-sig')
print(f"✅ 도시철도 데이터 저장 완료: {metro_output_path}")


# ==========================================
# 4. 코레일 (Korail) 처리
# 기준: (역명, osm_id)
# ==========================================
korail_file_path = '02_join_osm_railway_station/data/stop_korail_osm.csv'
df_korail = pd.read_csv(korail_file_path)

korail_keys = ['역명', 'osm_id']
# 공통 키 이름인 'station_uid' 적용
df_korail['station_uid'] = df_korail.apply(lambda row: generate_unique_id(row, korail_keys), axis=1)

# 식별하기 쉽게 station_uid 컬럼을 맨 앞으로 이동
cols_korail = ['station_uid'] + [c for c in df_korail.columns if c != 'station_uid']
df_korail = df_korail[cols_korail]

korail_output_path = os.path.join(output_dir, 'stop_korail_unique.csv')
df_korail.to_csv(korail_output_path, index=False, encoding='utf-8-sig')
print(f"✅ 코레일 데이터 저장 완료: {korail_output_path}")