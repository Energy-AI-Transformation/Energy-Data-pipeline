# 02. DB1 설계 기획서 — 시계열 DB

- 상태: 초안 (2026-12-03)
- 방식: **새 DB 를 만들어 이주** (기존 pv·demand 는 고치지 않고 비교용으로 둔다)
- 이름은 모두 **제안**이다. 확정되면 이 문서에서 바꾼다.
- 기초 자료: [00-current-state.md](00-current-state.md), [01-terminology.md](01-terminology.md)

---

## 1. 한 줄 요약

**DB1 = "우리가 수집하는 발전소의 스펙" + "값이 언제 얼마였나".**

지도·공간 정보는 DB1 에 넣지 않는다 → [03-db2-design.md](03-db2-design.md).

| | 이름 (제안) |
|---|---|
| 컨테이너 | `timeseries-db` |
| DB | `energy_timeseries` |
| 저장 위치 | `/mnt/iscsi` (NAS LUN, 2026-12-03 300G 로 증설, 277G 남음) |
| 포트 | 새 포트 `5438` (옛 pv DB 가 `5436` 을 2주간 읽기 전용으로 더 쓰고, `5437` 은 옛 energy-hub-db 가 쓴다. 옛 DB 를 지운 뒤에도 5438 유지) |
| PostgreSQL | 16 (DB2 와 버전을 맞춘다) |

---

## 2. 왜 새로 만드나 — 지금 겪는 문제

| # | 문제 | 실제로 생긴 일 |
|---|---|---|
| 1 | 발전소와 호기(1호기, 2호기)가 구분 안 됨 | 중부발전이 공식 자료보다 9% 크다고 오판. 공식은 발전소 단위, 우리는 호기 단위였다 |
| 2 | 설비용량이 값 하나뿐 | 증설·폐지가 있으면 과거 이용률이 조용히 틀린다 |
| 3 | 품질 정보가 뷰 안에 박혀 있음 | "이 호기는 2021년부터만 믿을 수 있다" 같은 정보 18건이 SQL 안에 적혀 있다 |
| 4 | 관측소 목록이 없음 | 기상은 관측소 **이름 글자**로 조인한다. 오타 하나면 조용히 빠진다 |
| 5 | 시계열이 DB 3곳에 흩어짐 | 수요는 demand, 제주 시간별·AWS 는 hub. 오늘처럼 비밀번호가 바뀌면 FDW 가 끊긴다 |
| 6 | 원본 시각이 섞여 있음 | 남동 비태양광은 구간 끝으로 저장돼 뷰에서 −1시간 예외 처리. **남동 풍력도 구간 끝인데 보정이 빠져 1시간 늦게 보인다** |
| 7 | 이름이 내용과 안 맞음 | "pv" DB 의 절반이 SMP·기상. `weather_station` 은 실제로 열수요 지사 |

**새로 만들면** 6번(원본 시각)을 복사하면서 한 번에 고칠 수 있다. 기존 DB 를 UPDATE 하는 건 두 번 돌면 망가지는(비멱등) 작업이라 위험하지만, 새 DB 로 옮기는 길에 변환하면 그 위험이 없다.

---

## 3. 전체 그림

DB1 안을 **스키마(폴더) 3개**로 나눈다.

| 스키마 | 담는 것 | 누가 보나 |
|---|---|---|
| `catalog` | **목록** — 잘 안 바뀌고 작은 기준표 | 수집기, 관리자 |
| `timeseries` | **값** — 시간마다 쌓이는 큰 테이블 | 수집기, 관리자 |
| `research` | **창구** — catalog·timeseries 를 보기 좋게 정리한 뷰 | 연구원, LibreChat |

```
 catalog (목록)                                    timeseries (값)
 ───────────                                   ──────────
 region (지역)
 site (발전소) ── region
   ├──────────────────────────────────────────→ solar_irradiance_1h  위성 일사량 (시간)
   ├─ solar_point_day (UTC 날짜별 수집 이력)
   └─ unit (호기) ───────────────────────────→ generation_1h       발전량
        ├─ unit_collector_key (수집기 이름 → 호기, 옛 이름 포함)
        ├─ unit_capacity (용량 이력)
        └─ unit_data_quality  (품질 구간)

 station (기상 관측소) ──────────────────────→ weather_asos_1h     기상 (시간)
                                          ├→ weather_aws_1h      기상 (시간, 전국)
                                          └→ weather_aws_1d      기상 (일, 옛 hub)

 region ──────────────────────────────────────→ smp_1h              SMP
                                          └→ smp_weighted_avg             SMP 가중평균 (일/월/년)

 (목록 없음, 키 = 시각 하나)                       demand_5min         전국 수요
                                               generation_mix_5min        전국 발전원 구성
                                               jeju_supply_demand_5min   제주 수급
                                               jeju_demand_1h      제주 시간별 수요 (옛 hub)
                                               jeju_generation_mix_1h     제주 발전원 구성 (옛 hub)
                                               smp_jeju_realtime_15min      제주 실시간 SMP

 heat_supply_branch (열수요 지사) ──────────→ heat_demand_1h      열수요
```

화살표 = 외래키("이 값은 어느 목록에 속하나"). 같은 DB 안이라 DB 가 직접 검사한다.

---

## 4. 목록 테이블 (`catalog`)

### 4-1. `catalog.region` — 지역

| region | 뜻 |
|---|---|
| national | 전국 |
| mainland | 육지 |
| jeju | 제주 |
| unified | 2010년 이전 SMP (육지·제주 구분 없던 시절) |

지금은 `plants` 가 mainland/jeju, SMP 가 land/jeju/unified 로 따로 쓴다. 이사할 때 SMP 의 `land` → `mainland` 로 바꿔 넣는다.

### 4-2. `catalog.site` — 발전소 (부지)

| 컬럼 | 뜻 | 예 |
|---|---|---|
| site_id | 번호 | 1 |
| site_name | 발전소 이름 = **부지 + 발전원** | 영흥 석탄 |
| fuel_type | 발전원 (한 발전소 = 한 발전원) | coal |
| operator | 운영사 | namdong |
| region | 지역 (→ region) | mainland |
| lat, lon | 대표 좌표 1점 | 37.23, 126.43 |
| coord_quality | 좌표 정확도 | exact / site_approx / estimated / none |
| address, sido, sigungu | 주소 | |

- **발전소 = 부지 × 발전원** (2026-12-03 결정). 같은 영흥도라도 석탄·풍력·소수력·태양광은 발전소 4개. 공식 통계가 발전원별로 나오고, 호기 번호가 발전원마다 따로 매겨지기 때문이다.
- 옛 `plants` 142행 → 호기 141개(제주 2호기 1633+1635 병합) → 발전소 66곳. 묶음표는 [021-site-grouping.md](021-site-grouping.md).
- **`fuel_type`·`operator` 는 site 에만 둔다** (추천안, 검토 #4). 호기는 발전소를 따라간다. 한 발전소 = 한 발전원이라 호기에 따로 적으면 두 곳이 어긋날 수 있다.
- **왜**: 공식 통계는 발전소 단위다. 호기를 발전소로 묶어야 비교가 맞는다(문제 1). 영흥 1·2호기 쌍 보고도 "발전소 합계로 보라"고 안내할 수 있다.
- **좌표는 여기 한 곳에만** 둔다. DB2 는 이걸 FDW 로 읽어 지도에 올린다. 지금처럼 4곳에 따로 두지 않는다.
- `coord_quality`: 지금 좌표 상당수가 본부·부지 근사다. 정확도를 숨기지 않고 적는다.
  - [021-site-coordinates.csv](021-site-coordinates.csv) 의 confidence 를 옮기는 규칙: 정확 → `exact`, 부지근사 → `site_approx`, 추정 → `estimated`.
  - CSV 는 호기별이다. 발전소 1점은 **같은 발전소 호기 좌표 중 가장 많이 나온 점**, 모두 다르면 그 중심점으로 정한다. 하동 1·2·3·6호기처럼 호기별 점이 달라도 발전소에는 1점만 둔다.

### 4-3. `catalog.unit` — 호기 (옛 `plants`)

| 컬럼 | 뜻 | 누가 씀 | 예 |
|---|---|---|---|
| unit_id | **연결용 번호** (PK). 다른 테이블은 이 번호로 가리킨다 | DB 내부 | 46 |
| site_id | 어느 발전소인지 (→ site) | DB 내부 | 1 |
| unit_no | **호기 표기** (텍스트). 원천의 호기 번호·표기 그대로 | 모두 | 3 / CG1 / #3_1 / 북측부지 |
| unit_name | **표시 이름, 자동 생성** = 발전소 이름 + 호기 표기 | 연구원, AI | 영흥 석탄 3호기 |
| source_name | 원천이 쓰던 원래 이름 (옛 `plant_name`, 기록용) | 참고 | 영흥_3 |
| is_aggregate | 여러 호기를 합친 계열인가 | 모두 | true (영암 통합) |
| official_code | 참고용 공식 코드 (키 아님) | 참고 | |
| install_angle, module_spec, inverter_spec | PV 스펙 (값 있으면) | 참고 | |

**키 구조는 지금 방식을 유지한다** (2026-12-03 결정). 번호로 잇고, 수집기용 이름과 사람용 이름을 따로 둔다.

| 왜 이름을 PK 로 안 쓰나 | 실측 |
|---|---|
| 이름이 겹친다 | `plant_name` 중복 10건. 예: "태양광 1호기" = 중부 설비 5개, "하동본부" = 남부 6개. 번호(일련번호)는 이걸 구분하지만 이름은 못 한다 |
| 이름이 바뀐다 | 서부 풍력 병합 전후 이름 변경, 남부 997R 이 "부산운동장" 으로 잘못 들어감 |
| 크다 | FK 가 정수면 790만 행에 약 30MB, 한글 이름이면 300MB+ |

규칙:
- 유일키: `(site_id, unit_no)` — 사람 기준. 한 발전소 안에서 호기 표기는 겹치지 않는다.
- **현재 용량은 unit 에 두지 않는다** (추천안, 검토 #3). `unit_capacity` 에서 `valid_to` 가 빈 행이 현재 용량이고, `research.unit` 이 그 값을 보여 준다. 두 곳에 두면 증설 때 한쪽만 고쳐진다.
- **수집기 이름은 `catalog.unit_collector_key` 에 둔다** (검토 #5):

  | 컬럼 | 뜻 | 예 |
  |---|---|---|
  | operator | 운영사 | jungbu |
  | collector_key | 수집기가 원천과 짝 맞추는 이름 (옛 `source_key`) | jeju-pv-2 |
  | source_unit_no | 원천의 호기 표기 | 2 |
  | unit_id | 가리키는 호기 | 1633 |
  | valid_from, valid_to | 이 이름이 쓰인 기간 (모르면 비움) | ~ 2024-07-31 |

  - 유일키 `(operator, collector_key, source_unit_no)`. 한 호기에 이름이 여러 개 있을 수 있다.
  - 제주 2호기는 **1633 을 남기고** 옛 이름 `jeju-pv-2`(1635)와 새 이름 `jeju-hq-pv-2` 를 둘 다 1633 에 연결한다. 옛 이름으로 다시 들어와도 같은 호기에 쌓인다.
- **"모르는 설비가 오면 수집을 멈춘다"** 는 동작을 지킨다. 지금 수집기는 `plant_name` 으로 찾는데, 새 DB 에서는 **`unit_collector_key` 로 찾게** 고친다(키 이원화 해소).
- **호기 표기는 운영사마다 제각각이던 것을 `unit_no` 하나로 모은다.**

  | 운영사 | 지금 이름 | 지금 호기 번호 위치 | 새 `unit_no` |
  |---|---|---|---|
  | 남부 | 하동본부 | `unit_no` 1~6 | 1~6 그대로 |
  | 남동 | 영흥_3 | 이름 끝, `unit_no` 는 전부 1 | 이름에서 꺼냄 → 3 |
  | 중부 | 태양광 1호기 (본부는 `site_name`) | 이름 안 | 이름에서 꺼냄 → 1 |

- 지금 이름이 겹치는 10건(중부 "태양광 1호기" ×5, 남부 "하동본부" ×6 등)은 이 규칙으로 모두 풀린다. 중부는 발전소가 달라서, 남부는 호기 표기가 달라서.
- `research` 뷰는 `unit_name`(발전소 + 호기)을 보여 준다. 연구원·AI 가 "태양광 1호기" 만으로 여러 설비를 섞어 조회하지 않는다.
- `site.fuel_type` 은 CHECK 제약으로 허용 값(solar / wind / coal / combined / biomass / fuel_cell / hydro)을 박는다. `thermal` 같은 옛 값이 들어오면 거부.
- 연구원·AI 는 `research` 뷰에서 이름으로 보고, 번호는 뒤에 숨는다.

### 4-4. 발전원별로 나누지 않는다 — 저장은 합치고, 보기만 나눈다

실무 관행(EIA, ENTSO-E, Ember, Kimball — [012-industry-practice.md](012-industry-practice.md))과 같다.

| | 어떻게 |
|---|---|
| 목록 | `catalog.unit` 하나. 발전원은 발전소(`site.fuel_type`)에서 따라온다 |
| 발전량 | `timeseries.generation_1h` 하나. 모든 발전원 |
| 보기 | `research.solar_generation_1h`, `research.wind_generation_1h` 같은 **필터 뷰** (6장) |

`timeseries` 의 값 테이블은 `catalog` 의 모태 테이블을 **외래키로 바로** 가리킨다. 같은 DB 안의 스키마(폴더)라서 FK 가 작동하고, 목록에 없는 `unit_id` 는 DB 가 거부한다.

**발전원별 테이블을 덧붙이는 때** (발전량 테이블은 그대로 두고 추가만):

| 조건 | 예 |
|---|---|
| 그 발전원만의 **스펙**이 실제로 들어올 때 | `catalog.unit_solar(unit_id, 모듈, 인버터…)`, `catalog.unit_wind(unit_id, 허브 높이, 터빈 수…)` |
| 그 발전원만의 **측정값**이 생길 때 | `timeseries.solar_inverter_5min`(인버터 출력·일사량), `timeseries.wind_scada_10min`(풍속·가동률) |
| 시간 단위나 키가 더 잘게 내려갈 때 | 1분·10분 SCADA, 인버터·터빈 단위 |

지금은 해당 없음: PV 전용 컬럼 3개는 값이 있는 행이 3 / 0 / 0, 풍력 전용 정보는 수집하지 않는다. 그래서 PV 3개 컬럼은 `catalog.unit` 에 둔다. 키는 항상 `unit_id` 하나.

### 4-5. `catalog.unit_capacity` — 용량 이력

| 컬럼 | 뜻 | 예 |
|---|---|---|
| unit_id | 호기 | 42 |
| valid_from / valid_to | 이 용량의 기간 (지금도면 valid_to 비움) | 2019-01-01 ~ 2023-06-30 |
| capacity_mw | 용량 | 3.0 |
| capacity_basis | 기준 | gross / net / unknown |
| note | 출처·메모 | 2023 증설 |

- 같은 호기의 기간이 겹치면 DB 가 거부한다(제약 한 줄).
- 처음엔 옛 `plants.capacity_mw` 로 "기간 무한" 한 행씩 넣고, 증설 정보를 알게 되면 나눈다.
- 이 테이블이 **용량의 유일한 주인**이다. 현재 용량은 `valid_to` 가 빈 행이다.
- 분당 복합 10기처럼 **일부러 비운 용량**은 행을 만들지 않고 `unit.note` 나 품질 구간 메모에 이유를 적는다.

### 4-6. `catalog.unit_data_quality` — 품질 구간

지금 `research.plants` 뷰 안 VALUES 18건을 테이블로 꺼낸다. **한 행 = 한 호기의 한 기간 판정**이다 (검토 #2). 호기 하나에 구간이 여러 개 있을 수 있다. 예: 행원(1616)은 앞뒤 두 구간이 "소수력 값 혼입", 중부 1633 은 세 구간이 "종일 0".

| 컬럼 | 뜻 | 예 |
|---|---|---|
| unit_id | 호기 | 1616 |
| valid_period | 기간 (`daterange`, 끝이 열려 있으면 지금까지) | [2013-01-01, 2014-10-06) |
| granularity | 어느 값에 대한 판정 | hourly / daily / all |
| quality | 판정 | valid / invalid / suspect |
| reason | 이유 분류 | other_source_mixed / all_zero / time_shift / aggregate_pair |
| note | 메모 | 소수력 값 혼입 추정. 남부발전 확인 필요 |

- 같은 호기·같은 `granularity` 의 기간이 겹치면 DB 가 거부한다 (`EXCLUDE USING gist`, btree_gist 확장).
- 행이 없는 기간은 "미검증" 으로 본다(지금과 같음).
- `research.generation_1h` 는 `quality = invalid` 구간을 뺀다.
- "영흥 1·2 쌍 보고, 합계로 볼 것" 처럼 기간과 무관한 안내는 `unit.note` 에 둔다.

### 4-7. `catalog.station` — 기상 관측소

| 컬럼 | 뜻 |
|---|---|
| station_id | 기상청 지점번호 |
| station_name | 이름 |
| network | asos / aws |
| lat, lon | 좌표 |
| has_solar_sensor | 일사 센서 유무 (지금은 뷰 안 하드코딩) |

원본: `pipeline/fetch_data/config/station_list.csv` + 기상청 지점 정보. 값 테이블은 이름이 아니라 **`station_id` 로** 연결한다.

`catalog.asos_daily_collection`은 ASOS 일일 보완 적재 완료일을 관리한다. 최신 정시 관측과 별도의 일일 복구 커서다.

### 4-8. `catalog.heat_supply_branch` — 열수요 지사

지금 `demand.heat_demand_location` 과 `hub.weather_station` 이 **같은 19개 지사**를 따로 들고 있다. 하나로 합친다. 이름에서 "weather" 를 뺀다.

### 4-9. KDH 생산시설

`catalog.kdh_branch`는 KDH 원천 지사 코드를 PK로 보관한다. `catalog.kdh_facility`는 `facility_id`를 PK로, `branch_code`를 `catalog.kdh_branch` FK로 정의한다. 원천 지사·열공급시설·열원시설 코드 조합에 UNIQUE를 적용한다. 시설 이름은 중복될 수 있다.

`timeseries.kdh_production_1h`는 `facility_id`를 FK로 삼고 PK `(facility_id,item_code,performance_date,performance_hour)`로 관리한다. 실적일은 date, 원천 시간은 smallint(1~24), 생산량은 numeric이며 원천 수정 시각과 정렬값을 저장한다. 열수요는 기존 `catalog.heat_supply_branch` FK를 유지한다. 지사 또는 실제 발전소의 열공급 관계가 확인되면 별도 매핑을 검토한다.

원천 단위와 시간창 확인 전 원천 실적일·시간을 사용한다. 연구용 조회는 `research.kdh_production_1h` 뷰에서 제공한다. NAS 업로드 경로는 `/mnt/nvme/weather-data/nas-weather/kdh/incoming/`이다. 2026-12-21 스키마 적용 시점에는 생산실적이 아직 적재되지 않았다. KDH 수집기는 `pipeline/fetch_data/heat/` 및 독립 Prefect `daily-kdh-production` 배포에 연결한다. 2026-12-21 인증키를 등록하고 최초 11,429행(19개 지사, 277개 시설)을 적재했다. 매일 13시 정기 실행을 활성화했다. 원본 스냅샷은 `kdh/production/` 아래 NAS에 보존한다.

---

## 5. 값 테이블 (`timeseries`)

### 5-1. 이름 규칙

**테이블 이름 끝 = 한 행의 시간 단위.** `_5min`, `_15min`, `_1h`, `_1d`.

`generation_1h` 와 `demand_5min` 을 섞어 쓰는 쿼리는 이름만 봐도 이상하다는 게 보인다.

### 5-2. 목록

| 새 이름 | 옛 이름 (위치) | 한 행 = | 단위 | 더해도 되나 |
|---|---|---|---|---|
| generation_1h | generation (pv) | 호기 1개, 1시간. `source` 컬럼 유지 (api / file / backfill) | kWh (전력량) | O |
| weather_asos_1h | weather_asos (pv) | 관측소, 1시간 | ℃, %, MJ/m² | X (평균) |
| weather_aws_1h | 기상청 전국 AWS API | 관측소, 1시간 | ℃, m/s, mm 등 | 자료별 집계 규칙 |
| solar_irradiance_1h | 기상청 GK2A AI-DSR | 태양광 발전소, 1시간 | MJ/m² | 시간창 확인 후 동일 발전소의 연속 시간만 합산 |
| kdh_production_1h | 행정안전부 KDH 시간대별생산실적 API | 열원시설·생산항목, 1시간 | 원천 단위 확인 중 | 시간창·단위·시설 중복 검증 후 집계 |
| weather_aws_1d | pf.aws_obs_daily (hub) | 관측소, 1일 | ℃ 등 | X |
| demand_5min | demand_5min (demand) | 전국, 5분 순간값 | MW (출력) | **X** |
| generation_mix_5min | gen_mix_5min (demand) | 전국, 5분 순간값 | MW | **X** |
| jeju_supply_demand_5min | jeju_supply_demand (demand) | 제주, 5분 순간값 | MW | **X** |
| jeju_demand_1h | jeju_demand_hourly (hub) | 제주, 1시간 | 확인 필요 | 확인 필요 |
| jeju_generation_mix_1h | jeju_generation_mix (hub) | 제주·발전원, 1시간 | MWh | O |
| smp_1h | smp_hourly (pv) | 지역, 1시간 | 원/kWh | **X** (가격) |
| smp_jeju_realtime_15min | smp_realtime_jeju (pv) | 제주, 15분 | 원/kWh | **X** |
| smp_weighted_avg | smp_weighted_avg (pv) | 지역·기간(일/월/년) | 원/kWh | **X** |
| heat_demand_1h | heat_demand (demand) | 지사, 1시간 | 확인 필요 | 확인 필요 |

**"더해도 되나"가 핵심이다.** 예전 사고(ADR 0001)는 kWh(전력량)와 MW(순간 출력)를 섞어 더해서 생겼다. 이 표를 테이블 설명(COMMENT)에 그대로 적고, 테스트가 COMMENT 없는 테이블을 잡아낸다.

### 5-3. 옮기지 않는 것

| 옛 테이블 | 이유 | 대신 |
|---|---|---|
| demand_weather_1h (1.6GB) | 기온·습도가 weather_asos 와 똑같은 사본 | `research.demand_weather_1h` 뷰 (demand_5min 시간 평균 + weather_asos_1h) |
| mv_hourly_national, mv_latest_weather | 위 테이블 파생 | 필요하면 새 뷰 위에 다시 |
| jeju_supply_demand_local_bak (hub) | 옛 사본 | 없음 |
| generation.id 같은 쓰지 않는 serial id | 키는 (시각, 대상) | 없음 |

### 5-4. 시간 규칙 (모든 값 테이블 공통)

1. 시각은 **한국 시간, 구간 시작**. `13:00` = 13:00~14:00.
2. 원본이 다르게 오면 **적재할 때 고쳐 넣는다**. 뷰에서 고치지 않는다.
   - KPX "14시" = 13~14시 → 13:00 으로 (SMP 는 이미 이렇게 한다)
   - 남동 비태양광(구간 끝) → **이사하면서 −1시간** 변환. 이후 수집기도 같이 고친다
   - **남동 풍력도 같은 방식으로 −1시간** (2026-12-03 확정). 원본 CSV 가 "1시~24시 발전량"이고 수집기(`pipeline/fetch_data/gen/transform_gen.py:92`)가 "1시"를 01:00 으로 넣어, DB 의 하루가 01:00~다음날 00:00 이다. 남부·중부·서부 풍력은 00:00~23:00 으로 이미 구간 시작이라 그대로 둔다
3. 타임존 없는 `timestamp` 를 쓰고, COMMENT 에 "KST 구간 시작"을 적는다.
4. 예외는 하나도 두지 않는다.

| 발전원·운영사 | DB 의 하루 | 원본 뜻 | 이주 시 |
|---|---|---|---|
| 남동 비태양광 (화력·연료전지·수력) | 01:00 ~ 다음날 00:00 | 구간 끝 | −1시간 |
| **남동 풍력** | 01:00 ~ 다음날 00:00 | 구간 끝 | **−1시간** |
| 남부 태양광 5계열 (`9988`·`9989`·`9985`·`9987`·`9979`) 의 backfill 구간 2020-10-06 ~ 2025-09-08 | – | 10월 21일 이미 보정한 backfill-fixed 135,408행 | **추가 이동 없음**. 이관 시 가중 평균 시각 12.16시, API 12.17시 확인 |
| 나머지 전부 (남동 태양광, 남부·중부·서부·동서·농어촌) | 00:00 ~ 23:00 | 구간 시작 | 그대로 |

GK2A 정시 일사량은 UTC 원본 기준시각(`source_at`)과 KST 정시(`ts`)를 보관한다. 원본 누적 시간창의 시작·종료 시각을 확인한 후 발전량의 구간 기준과 정렬한다. [일사량 수집 설계](042-gk2a-solar-raster.md) 참조.

### 5-5. 키와 인덱스

| 테이블 | 기본키 |
|---|---|
| generation_1h | (unit_id, ts) |
| weather_asos_1h | (station_id, ts) |
| weather_aws_1h | (station_id, ts) |
| solar_irradiance_1h | (site_id, ts) |
| catalog.solar_point_day | (site_id, source_day) |
| kdh_production_1h | (facility_id, item_code, performance_date, performance_hour) |
| weather_aws_1d | (station_id, day) |
| demand_5min, generation_mix_5min | (ts) |
| jeju_supply_demand_5min | (ts) |
| jeju_demand_1h | (ts) |
| jeju_generation_mix_1h | (ts, fuel_type) |
| smp_1h | (region, ts) |
| smp_jeju_realtime_15min | (ts) |
| smp_weighted_avg | (region, period_type, price_type, period) |
| heat_demand_1h | (branch_id, ts) |

- 시각 컬럼 이름: **하루보다 짧은 단위는 `ts`** (`timestamp`, KST 구간 시작), **하루 단위는 `day`** (`date`), 일·월·년이 섞인 집계는 `period` (`date`, 그 기간의 첫날) + `period_type`. 지금은 `timestamp`, `ts` 가 섞여 있다. COMMENT 에 뜻을 적는다.
- `generation_1h.source` 는 남긴다 (검토 #6). 5-4 의 +1시간 교정 구간과 1587 처럼 파일 적재분만 있는 계열을 구분하는 근거다.

### 5-6. 이름 규칙 정리

| 대상 | 규칙 | 예 |
|---|---|---|
| 스키마 | 분야를 줄이지 않고 | `catalog`(목록), `timeseries`(값), `research`(창구) |
| 값 테이블 | 무엇 + 한 행의 시간 단위 | `generation_1h`, `demand_5min` |
| 출처가 뜻을 바꾸면 | 이름에 붙임 | `weather_asos_1h`, `weather_aws_1d`, `smp_jeju_realtime_15min` |
| 줄임말 | 쓰지 않음 (업계 표준 SMP·ASOS 만 예외) | `gen_mix` → `generation_mix` |

---

## 6. 창구 (`research`)

연구원·LibreChat 은 `research` 만 본다. 이번엔 **이름도 새로** 정리한다.

| research 뷰 | 내용 |
|---|---|
| research.site | 발전소 + 좌표 + 호기 수·합계 용량 |
| research.unit | 호기 + 발전소 이름 + 현재 용량 + 품질 판정 |
| research.generation_1h | generation_1h 에서 품질 무효 구간을 뺀 것 + 발전소·호기 이름 |
| research.solar_generation_1h | 위에서 태양광만 (필터 뷰) |
| research.wind_generation_1h | 위에서 풍력만 (필터 뷰) |
| research.generation_1d / _1mo | 위의 일·월 합계 |
| research.weather_asos_1h | 기상 + 관측소 이름·일사센서 유무 |
| research.solar_irradiance_1h | 발전소별 위성 일사량과 평균 W/m² |
| research.unit_solar_irradiance_1h | 호기별 위성 일사량 조회 |
| research.kdh_production_1h | KDH 시설별·항목별 원천 생산실적 |
| research.demand_5min, generation_mix_5min, jeju_supply_demand_5min … | 값 테이블 그대로 |
| research.demand_weather_1h | 5-3 의 대체 뷰 |
| research.smp_1h, smp_jeju_realtime_15min, smp_weighted_avg | 그대로 |
| research.oil_1h | 유가 (file_fdw, 지금 방식 유지) |
| research.forecast() | 예보 함수 (지금 방식 유지) |
| research.substation, transmission_line, solar_permit … | **DB2 에서 FDW 로** 가져온 공간 자료 |

LibreChat 쪽 허용 목록(`llm/mcp-server/energy_mcp/hints.py`)과 테스트(`test_guide_vs_db.py`)를 새 이름으로 같이 고친다.

**뷰 원칙** (AI 가 SQL 을 쓰는 도구의 지침 — [012](012-industry-practice.md)):
- 발전원별 필터 뷰는 **2~4개까지만**. 많아지면 AI 가 오히려 헷갈린다. 화력·연료전지 등은 `research.generation_1h` 에서 `fuel_type` 으로 거른다.
- 모든 뷰에 COMMENT: 한 행 = 무엇, 단위, 더해도 되나.

---

## 7. 계정

| 계정 | 권한 | 쓰는 곳 |
|---|---|---|
| `timeseries_owner` | 테이블 소유, DDL | 마이그레이션만 |
| `timeseries_writer` | catalog·timeseries 쓰기 | Prefect 수집기 |
| `research_ro` | research 읽기만 | LibreChat(`demo_ro`), 연구원 |
| `ml_ro` | catalog·timeseries·research 읽기 | A6000 서버 |
| `gis_reader` | catalog.site, catalog.unit 읽기만 | DB2 의 FDW |
| `hub_ro` | research 중 발전량·SMP 뷰 읽기만 | Energy-hub 백엔드 (추천안, 검토 #13). `timeseries-db` 를 hub 도커 망에도 붙인다 |
| `reconcile_ro` | catalog 읽기만 | 매일 대조 작업 (DB2·DB3 와 번호 대조, [03](03-db2-design.md) 5절) |

DB2 계정은 [03-db2-design.md](03-db2-design.md), DB3 계정은 [04-db3-design.md](04-db3-design.md) 에 있다.

지금은 수집기와 hub FDW 가 **관리자(superuser) 계정**으로 붙는다. 새 DB 에서는 관리자 계정을 쓰는 곳을 없앤다. 비밀번호는 `~/energy-pipeline/.env` 에만 둔다.

---

## 8. 이주 순서

**원칙**: 옛 DB 는 끝까지 손대지 않는다. 새 DB 를 채우고 → 비교하고 → 접속을 바꾼다. 문제가 생기면 접속만 되돌린다.

| 단계 | 할 일 | 확인 | 되돌리기 |
|---|---|---|---|
| 1 | `timeseries-db` 컨테이너 생성 (`/mnt/iscsi`), 스키마·테이블·계정 생성 | 빈 테이블 목록이 이 문서와 같나 | 컨테이너 삭제 |
| 2 | catalog 채우기: region, station, heat_supply_branch, site, unit, unit_collector_key, unit_capacity, unit_data_quality | 옛 plants 142행이 unit 141개로 다 들어갔나 (1633+1635 병합 1건). collector_key 142개가 모두 연결됐나. **site 묶음표는 사람이 확인** | 다시 채움 |
| 3 | timeseries 채우기: 옛 DB 를 FDW 로 읽어 `INSERT … SELECT` (시각 변환 포함) | 테이블별 행 수, 최신 시각, 남동 비태양광·풍력 −1h 표본 확인 | TRUNCATE 후 다시 |
| 4 | research 뷰 생성, DB2 FDW 연결 | 옛 research 와 새 research 결과 비교 (표본 쿼리 10개) | 뷰 다시 |
| 5 | 수집기 코드를 새 테이블 이름으로 수정 (`generation_core.py`, smp, demand, weather, jeju) | 테스트 통과 | git revert |
| 6 | **전환**: 수집 flow 잠깐 멈춤 → 그 사이 쌓인 값 한 번 더 복사 → `.env` 접속 주소 변경 → flow 재등록·재개 | 5분·10분·일 flow 성공, 최신 시각 이어짐 | `.env` 되돌리고 재등록 |
| 7 | LibreChat·MCP, ml_ro(A6000 은 포트 5436 → 5438), `.pgpass` 접속 주소 변경 | LibreChat 에서 질문 5개 | 주소 되돌림 |
| 8 | 옛 pv·demand 를 **읽기 전용 2주** 유지 | 아무도 옛 DB 를 안 쓰나 (접속 로그) | – |
| 9 | 옛 DB 덤프 → NAS 공유 폴더 보관 → 컨테이너·데이터 삭제 | 덤프를 임시 DB 에 복원해 행 수 확인 | 덤프에서 복원 |

1~5 는 운영에 영향 없다. 6 에서 수집이 수십 분 멈춘다. 9 는 삭제라서 실행 직전 대상 목록을 다시 확인받는다.

---

## 9. 정해야 할 것

1. **이름 확정** — 컨테이너·DB·스키마·테이블 이름 (이 문서의 제안).
2. **발전소 묶기 기준** — 같은 부지·다른 운영사, 영암 통합 계열. → 2단계 전에 묶음표 초안을 만들어 확인받는다.
3. **용량 기준 gross/net** — 모르면 `unknown` 으로 시작해도 되나.
4. ~~풍력 시간 규칙~~ → **확정 (2026-12-03)**: 남동 풍력은 구간 끝 → −1시간, 나머지 풍력은 구간 시작. 이주 전 풍속 자료와 표본 대조 1회.
5. **제주 시간별 수요·열수요 단위** — 원본 확인 후 5-2 표를 채운다.
6. **전환 시간대** — 실시간 수요 화면을 보는 사람이 있는지.
