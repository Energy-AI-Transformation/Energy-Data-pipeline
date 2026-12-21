# 00. 현재 DB 구조 (2026-12-03 실측)

> 기획서(PRD)의 출발점. 코드 + 카탈로그 SELECT 로 확인했다. reltuples 는 근사치.

## 0. 요약

- 데이터 DB 3개: `pv-data-postgres`(pv), `demand-postgres`(demand), `energy-hub-db`(energy_hub, PostGIS). `energy-prefect-postgres` 는 Prefect 메타 전용.
- 발전 데이터는 **단일 마스터 `plants` + 단일 시계열 `generation`**. 발전원은 `plants.fuel_type` 컬럼으로 구분(STI). PV/풍력 전용 테이블 없음.
- 연구원 창구는 `pv.research` 하나, 그 뒤가 FDW 로 3 DB 에 퍼져 있다.
- **ADR 0003 의 "hub FDW 고장"은 이미 고쳐졌다.** pv → demand FDW(`demand_fdw`)는 12-03 비밀번호 교체 뒤 끊겼다가 **같은 날 고쳤다** (§5). 다만 `demand_fdw.sql` 에 옛 비밀번호가 남아 있다.

## 1. 인스턴스별 내용

### 1-1. `pv-data-postgres` (pg14, :5436, DB `pv`, 2.2GB)
- 정의 `ops/docker/docker-compose.yml:27-58`. 확장 `postgres_fdw`, `file_fdw`. **PostGIS 없음.**
- 역할: `pv`(superuser), `demo_ro`(→`research_ro`), `claude_ro`, `ml_ro`, `repl`(미사용).

| 객체 | 종류 | 행 | 크기 | 비고 |
|---|---|---|---|---|
| generation | table | 7.89M | 1.3GB | PK(timestamp, plant_id), FK→plants |
| plants | table | 142 | – | 마스터 (12-03 실측. 새 DB 에서는 호기 141개, 021 참고) |
| weather_asos | table | 4.74M | 744MB | 95 관측소, 2019~ |
| smp_hourly / smp_realtime_jeju / smp_weighted_avg | table | 372K / 82K / 16K | – | land/jeju/unified |
| v_generation_hourly/_daily/_monthly | view | – | – | 시간 보정은 hourly 한 곳 |
| research.* | view / foreign / function | – | – | 연구원 창구 |

- 발행 `pub_all`(FOR ALL TABLES), 구독자·슬롯 0.

### 1-2. `demand-postgres` (pg14, :5433, DB `demand`, 2.3GB)
| 객체 | 행 | 크기 | 비고 |
|---|---|---|---|
| demand_5min | 1.36M | 440MB | 2014~, 전국 5분, MW |
| demand_weather_1h | 6.36M | 1.6GB | 수요+ASOS 기온·습도 (weather_asos 와 값 중복) |
| gen_mix_5min | 29K | 8MB | 2026-08~, 계통 발전원 구성 MW |
| heat_demand / heat_demand_location | 499K / 19 | – | 2021~2023 정적 |
| jeju_supply_demand | 621K | 82MB | 2021~, 5분 |
| mv_hourly_national, mv_latest_weather | matview | – | |

### 1-3. `energy-hub-db` (PostGIS 16, 127.0.0.1:5437, 55GB) — Energy-hub 프로젝트 소유, 이 저장소 compose 밖
| 객체 | 행 | 크기 | 비고 |
|---|---|---|---|
| ev_charger / ev_charger_status | 26.8M / 116.8M | 15GB / 22GB | 06-13 이후 정지 |
| landcover | 13.9M | 16GB | MULTIPOLYGON |
| road | 610K | 404MB | LINESTRING |
| pv_facility | 120K | 78MB | POINT, capacity_kw, 인허가 기반 |
| power_plant | 12K | – | OSM POINT |
| substation / power_line | 1.2K / 4.7K | – | |
| wind_plant_location | 10 | – | 병합 전 이름·DROP 된 구테이블명 잔존 |
| weather_station | 19 | – | **기상관측소 아님, 열수요 지사** |
| admin_boundary | 250 | – | |
| jeju_demand_hourly / jeju_generation_mix | 48K / 47K | – | **06-30 / 2024 에서 정지** |
| jeju_supply_demand_local_bak | 571K | 54MB | demand 쪽 옛 사본 |
| pf.aws_obs_daily | 378K | 52MB | writer 이 저장소에 없음 |
| research.kepco_grid / grid_500m / kepco_geocoded | 3.6M / 401K / 219K | 1.4GB / … | grid_500m 은 4326+5179 |

## 2. 코어 모델 `plants` / `generation`

- DDL: `ops/sql/migrations/applied/schema_migration.py` → p9 계열. 이력 `ops/sql/migrations/README.md`.
- **키**: `plant_id` serial PK, 자연키 `UNIQUE(operator, source_key, unit_no)`. `plant_name` UNIQUE 해제. `official_code` 는 참고용(18/96, 가짜 포함).
- **operator**: nambu, namdong, dongseo, nongeochon, jungbu, seobu.
- **fuel_type 분포**: solar 86, wind 12, coal 12, combined 10, biomass 2, fuel_cell 12, hydro 8. 컬럼 COMMENT 는 아직 `thermal` 로 적혀 실제와 다름.
- **스펙 컬럼 채움률 낮음**: capacity_mw ≈40/142, install_angle 3, module_spec·inverter_spec 0. 풍력 스펙 자리 없음.
- **좌표**: lat/lon double, geometry 없음. 부지·본부 단위 근사. jungbu 28기 전부 등 미보유.
- **generation**: `(timestamp naive KST, plant_id, gen_kwh, source)`. 쓰기 `generation_core.py:65-122`. 모르는 설비면 RuntimeError(자동 생성 안 함). 커서 = DB max(ts).
- **매칭 키가 둘**: 수집기는 `(operator, fuel_type, plant_name, unit_no)` 로 찾고, 제약은 `(operator, source_key, unit_no)`.

## 3. 뷰

- `v_generation_hourly`: 남동 비태양광·비풍력만 −1h (원본이 구간종료). **남동 풍력도 원본이 구간종료(01:00~익일 00:00)인데 보정에서 빠져 있다** (12-03 확인).
- daily/monthly 는 hourly 위 롤업(비물리화).
- `research.plants`: 품질 판정 18건이 **VALUES 리터럴 하드코딩**. data_quality, valid_from/to, is_aggregate.
- `research.generation`: 무효 구간 필터.
- `research.weather_asos.has_solar_sensor`: 관측소 이름 하드코딩.

## 4. SMP · 수요 · 기상 · 제주

- SMP: `pipeline/fetch_data/smp/`, hour-ending N → (N-1)시. 외부 개인 DB 로 주간 사본(`SMP_LEGACY_DB_URL`).
- 수요: `DEMAND_DB_URL`. `demand_weather_1h` 는 KPX 수요 + ASOS CSV 파생.
- 기상: 관측소 마스터 테이블 없음, `station_name` 문자열이 조인 키(`pipeline/fetch_data/config/station_list.csv`). 예보는 `research.forecast()` 가 NAS 파일을 호출 시 읽음(UTC).
- 제주: 5분 수급은 정상. 시간별 수요·발전 구성은 CSV 까지만 쓰고 DB 적재는 멈춘 hub ETL 의존.

## 5. DB 간 연결

| 출발 | 서버 | 대상 | 계정 | 상태 |
|---|---|---|---|---|
| pv | hub_fdw (energy-hub-db) | hub.research.* | pv_fdw | 정상 |
| pv | demand_fdw (demand-postgres) | demand.research.* | demand | 12-03 끊김 → 같은 날 해결 |
| pv | oil_files (file_fdw) | /oil-data CSV | – | 정상 |
| hub | pv_data_server | pv.public.* | **superuser pv** | 정상 |
| hub | demand_server | demand.public.* | **superuser demand** | 정상 |

- demand_fdw 깨짐 → **2026-12-03 해결.** 원인은 12-03 비밀번호 교체 때 pv 쪽 user mapping 이 옛 값으로 남은 것. `ALTER USER MAPPING ... SET password` 로 고쳤고 pv·demo_ro 양쪽에서 5개 테이블 조회 확인. `ops/sql/research/demand_fdw.sql` 은 아직 옛 비밀번호 하드코딩 → 재실행 시 다시 깨짐.

## 6. GIS

- PostGIS 는 hub 에만. pv/demand 위치는 모두 double.
- **발전소 위치가 4곳에 따로, 연결 키 없음**: `pv.plants.lat/lon`(140), `hub.wind_plant_location`(10), `hub.power_plant`(OSM 12K), `hub.pv_facility`(인허가 120K).

## 7. Writer / Reader

- URL 해석 `pipeline/fetch_data/common/db_utils.py:18-57`. Flow 컨테이너 env 주입 `pipeline/prefect_flows/deploy.py:68-84`.
- Writer: pv.generation(남부·남동·중부·동서·농어촌 flow), weather_asos, smp_*; demand(5분·10분 flow 3개); hub 는 Energy-hub ETL(일부 정지).
- Reader: LibreChat → energy-mcp → pgbouncer → pv(demo_ro, research 만, `llm/mcp-server/energy_mcp/hints.py`, `test_guide_vs_db.py`), ml_ro/claude_ro → pv·demand, energy-hub-backend → hub(+FDW).

```
            Prefect flows
  DB_URL │                     │ DEMAND_DB_URL
         ▼                     ▼
 ┌─ pv :5436 (pg14) ──────┐   ┌─ demand :5433 (pg14) ─┐
 │ plants─FK─generation   │   │ demand_5min ...        │
 │ smp_* weather_asos     │   │ jeju_supply_demand     │
 │ research(창구)          │   └──▲─────────────▲───────┘
 └─┬──────────┬────▲──────┘      │             │
   │demand_fdw ✓───┼─────────────┘             │
   │hub_fdw ✓      │pv_data_server ✓ (super)   │demand_server ✓ (super)
   ▼               │                           │
 ┌─ energy-hub :5437 (PostGIS 16, 55GB) ───────┴─┐
 │ GIS: pv_facility power_plant substation ...   │
 │ 시계열(정지): jeju_* aws ev_charger*           │
 └───────────────────────────────────────────────┘
```

## 8. 재설계 시 위험 요소

**시간**
1. `generation` 원본 시각이 섞여 있다(남동 비태양광·비풍력만 구간종료). 뷰를 건너뛰고 원본을 복사하면 +1h 가 그대로 넘어간다. `p9_fix_backfill_shift.sql` 은 비멱등.
2. 남동 풍력은 구간종료로 저장돼 있으나 뷰 보정 누락 → 연구원 쪽에서 1시간 늦게 보임. 남부·중부·서부 풍력은 구간시작.
3. KPX hour-ending(SMP, 제주, ewp, ekr) — 새 적재기에서 N-1 변환 누락 주의.
4. 예보 UTC vs ASOS KST, forecast() 중복 버그 2건.
5. 모든 ts 가 naive KST.

**단위**
6. generation 은 전부 kWh (원천 라벨 MWh/KW 는 오기). 장흥 Wh÷1000 교정 비멱등.
7. 발전량 단위가 테이블마다 다름: gen_kwh(kWh), gen_mix_5min(MW), jeju_generation_mix(MWh), pv_facility.capacity_kw vs plants.capacity_mw.

**값 해석**
8. 영흥 1·2 쌍 보고 — 합계로만 의미.
9. 분당 복합 capacity_mw 의도적 공백.
10. 중부 9% 차이 = 발전소(site) vs 호기(unit) 묶음 불일치 → **site/unit 계층 필요**.
11. 영암 통합계열 is_aggregate 하드코딩.

**키·마스터**
12. 품질 메타가 뷰 리터럴 → 테이블로.
13. 매칭 키 이원화(plant_name vs source_key). RuntimeError 로 시계열 분기 막는 동작은 유지.
14. region 코드 불일치(plants mainland/jeju vs SMP land/jeju/unified).
15. fuel_type COMMENT 가 실제와 다름.

**중복**
16. demand_weather_1h 기온·습도 = weather_asos (1.6GB).
17. jeju_supply_demand_local_bak.
18. hub.weather_station = demand.heat_demand_location (열지사 19개).
19. 발전소 위치 4곳, 연결 키 없음.
20. SMP 외부 사본·CSV 미러.

**연결·운영**
21. ~~pv → demand FDW 깨짐~~ (12-03 해결, `demand_fdw.sql` 옛 비번은 남음). hub FDW 는 superuser 접속 → RO 계정으로.
22. pub_all 미사용.
23. 정지 데이터: jeju_*(06-30/2024), heat_demand(2023), ev_charger*(06-13).
24. 이름 의존: hub 백엔드(`v_generation_hourly`, plants 컬럼), MCP `KNOWN_VIEWS`, LibreChat/.pgpass/ml_ro(컨테이너·DB명·포트·계정).
25. 커서 = DB max(ts) → 이전 중 테이블이 비면 처음부터 재수집.

**미확인**: demand_fdw 비번 어긋난 시점, fix_plant_coordinates.sql 전수 적용 여부, aws_obs_daily·kepco_grid 갱신 주체, 정확한 COUNT(*).
