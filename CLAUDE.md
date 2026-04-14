# Development guide

## Python configuration settings (uv + venv + Python 3.14)
- Use `uv run python3` for all Python execution (not system python3)
- Project venv is at `.venv/`
- You can use Pandas, openpyxl, xlrd
- Note that all csv, txt files are very large in capacity. These files can exceed 100,000 lines. The token capacity may be full soon.
- tail 이나 head 명령어를 이용해서 출력을 제한할 것. 프로그램 실행한 걸 모두 세션에 넣으면 토큰 늘어가서 아까워. (한번 실행에 1k token 이 늘어나는 경우가 있어.)

---

## 06_fare — 요금 DB 설계

### 철학
- **CSV = 분류/파라미터** (바뀌는 숫자, 역→구역 매핑, 노선→요금모듈 분류)
- **로직 = 코드 모듈** (`06_fare/engine/` 하위 지역별 모듈)
- `fare_rule.csv` 없음. 복잡한 규칙은 모듈 코드 + `doc/` 문서로

### 요금 엔진 인터페이스
```python
calculate_fare(trips: list[Trip], age: AgeCategory, discount: set[DiscountModifier]) -> FareResult
```
- `trip[]`: 라우팅 엔진이 이미 확정한 여정. 탭 이벤트 방식 아님
- `age`: 어린이 / 청소년 / 성인 / 노인
- `discount`: 조조할인, 장애인 등 (age와 별도 축)

**Trip 구조**
```python
@dataclass
class Trip:
    line_uid: str
    from_station: str
    to_station: str
    distance_km: float       # 버스·일반열차용 실거리
    departure_time: datetime
    service_type: str | None # 무궁화/KTX/직행우등 등 (열차·버스 서비스 구분)
    tags: set[str]           # CSV에서 부착된 태그
```

### 태그 시스템
각 trip에 태그를 부착해 모듈 디스패치:
- `fare_line.csv`의 `tap_in_tags` → 노선 탑승 시 부착
- `fare_station_tag.csv`의 `extra_tags` → 특정 역+노선 조합 시 추가 부착

태그 예시: `수도권`, `부산권`, `신분당선`, `공항철도`, `공항철도_독립운임`, `KTX`, `노인무료`, `조조할인_eligible`

### fare_module 종류
| fare_module | 대상 | 설명 |
|---|---|---|
| `수도권통합` | 수도권 전철·버스 전체 | 거리 누적, max 기본요금 |
| `지역통합` | 부산권/대구권/대전권/광주권 | 지역별 flat+환승 |
| `od_lookup` | 코레일 열차 전체, ITX-청춘 | OD 쌍 테이블 직접 조회 |
| `od_lookup_bus` | 시외·고속버스 | OD 쌍 테이블 (추후) |

### 거리 계산 방식 (`distance_method`)
| 값 | 대상 | 방법 |
|---|---|---|
| `shortest_path` | 수도권 전철, 부산 도시철도 | `fare_network_edge.csv` 그래프 |
| `rail_distance` | 코레일 열차 | 역간 영업거리 |
| `actual` | 버스 | `trip.distance_km` 직접 사용 |

### 수도권통합 요금 계산 규칙
- 기본요금 = max(trips의 base_fare) − 이전 납부액 (전철/버스 단독도 동일 공식)
- 거리 추가: 10km 초과 시 5km마다 100원, 50km 초과 시 8km마다 100원
- 거리 = 수도권 구간 최단경로 누적합
- 환승 유효시간: 주간 30분, 야간(21시~) 60분
- 버스 단독 구간 추가요금은 해당 버스 구간요금 상한 캡 적용

### 출력 CSV 파일
| 파일 | 역할 |
|---|---|
| `fare_line.csv` | 노선 → fare_module, base_fare, tap_in_tags, distance_method |
| `fare_station_tag.csv` | 역+노선 → extra_tags (예외 구간용, 소규모) |
| `fare_zone_member.csv` | 역 → 환승구역 매핑 |
| `fare_network_edge.csv` | 최단거리 계산용 그래프 |
| `fare_km_rate.csv` | 버스 km 단가 파라미터 (버스 잔존분) |
| `fare_od_korail.csv` | 코레일 OD 운임표 (KTX/ITX-새마을/무궁화/ITX-청춘) |

### 코레일 열차 요금 구조
- 실제 요금표는 OD 쌍 명시 테이블 (km 공식 아님)
- `fare_od_korail.csv` 컬럼: `service_group, from_station, to_station, grade, fare`
- service_group: `KTX` / `ITX-새마을` (ITX-마음·새마을·새마을호 동일 운임) / `무궁화` (무궁화·누리로 동일) / `ITX-청춘`
- KTX grade: `일반실` / `우등실` / `특실`
- 수서발 KTX: SRT와 동일 운임 (기준운임 대비 평균 10% 할인 적용)
- 강릉선/부전 KTX: 중앙선 구간 한시적 일반서비스 할인 적용 중

### 노선 요금 귀속
| 수단 | 요금 결정 단위 |
|---|---|
| 수도권 지하철 | 노선 (line) |
| 코레일 열차 | service_type (KTX/무궁화/ITX-새마을 등) × 노선 |
| 시외·고속버스 | service_class (일반/우등) |

- 단일 서비스 노선: `fare_line.csv`에 `km_rate_uid` 또는 `od_table_key` 직접 지정
- 다중 서비스 노선 (경부선 일반열차 등): `trip.service_type` → `fare_service_type.csv` 조회

### 신분당선 추가요금
- 구간(신사_강남 / 강남_정자 / 정자_광교)별 통과 여부로 추가요금 누적
- 노인 무료 (2023.12 정부 패소 판결)
- 모듈 코드에서 진입역·출구역 기반 계산

### 공항철도 이중 요금구간
- 환승운임구간 (서울~청라국제도시): 수도권통합 적용, 기본요금 1,550원
- 독립운임구간 (청라~인천공항T2): 별도 요금, 기본요금 1,200원
- `fare_station_tag.csv`로 청라 이동 역에 `공항철도_독립운임` 태그 부착

### GTFS Fares v2 대응 한계
아래 항목은 GTFS 표준으로 표현 불가 → 자체 스키마 유지:
- 수도권 환승 누적 거리 요금 (leg 단위 표준과 불일치)
- 열차 km 연속 공식 (이산 구간만 지원)
- fare_zone.csv 메타데이터 (max_transfers, distance_method 등)
- transfer_incompatible, nth_use_waiver 등 한국 고유 규칙
