# 03. DB2 설계 기획서 — 공간(GIS) DB

- 상태: 초안 (2026-12-03)
- 방식: **새 DB 를 만들어 이주** (옛 energy-hub-db 는 비교용으로 두었다가 정리)
- 이름은 모두 **제안**이다.

---

## 1. 한 줄 요약

**DB2 = "지도 위에 무엇이 어디 있나".**

시계열(언제 얼마였나)은 넣지 않는다 → [02-db1-design.md](02-db1-design.md).

| | 이름 (제안) |
|---|---|
| 컨테이너 | `gis-db` |
| DB | `energy_gis` |
| 저장 위치 | `/mnt/iscsi` (DB1 과 같은 LUN) |
| PostgreSQL | 16 + PostGIS 3.4 |
| 예상 크기 | 약 18G (토지피복 16G 가 대부분) |

---

## 2. 왜 새로 만드나 — 지금 energy-hub-db 의 문제

| # | 문제 | 내용 |
|---|---|---|
| 1 | 55G 중 37G 가 멈춘 데이터 | EV 충전 이력, 06-13 이후 수집 없음 |
| 2 | 시계열이 섞여 있음 | 제주 수요·발전 구성, AWS 관측 — 모두 멈춘 채 |
| 3 | 발전소 위치가 따로 놂 | `wind_plant_location`, `power_plant`, `pv_facility` 가 DB1 발전소와 이어지는 키 없이 각자 |
| 4 | 이름이 내용과 다름 | `weather_station` = 실제로 열수요 지사 |
| 5 | 옛 사본 | `jeju_supply_demand_local_bak` |
| 6 | 관리자 계정으로 FDW 접속 | pv·demand 를 superuser 로 읽음 |
| 7 | `pv_facility` 가 낡음 | 12만 건. 12-01 새로 모은 26.5만 건으로 바꿀 예정 |

---

## 3. 전체 그림

**이름 규칙**: 스키마 = 분야, 테이블 = 그 안의 물건. 줄임말·회사명(kepco)·출처 없는 이름은 쓰지 않는다. 출처가 의미를 바꾸면(OSM, RE:Cloud) 이름 끝에 붙인다.

스키마(폴더) 4개.

| 스키마 | 담는 것 |
|---|---|
| `map` | 바탕 지도 — 시군구 경계, 토지피복, 도로, 500m 분석 격자 |
| `power_grid` | 전력망 — 변전소, 송전선로, 배전망 여유용량 |
| `facility` | 설비 대장 — PV 인허가 설비, OSM 발전소, EV 충전기 위치 |
| `from_timeseries` | DB1 에서 FDW 로 빌려 온 발전소 목록 (읽기만) |
| `restricted` | **비공개 자료** — 배전망 접속 여유용량. research·FDW 계정에 권한을 주지 않는다 |

```
           DB1 (energy_timeseries)                          DB2 (energy_gis)
  ┌────────────────────────────┐         ┌──────────────────────────────────┐
  │ catalog.site  (발전소 + 좌표 점) │──FDW──→ │ from_timeseries.site, from_timeseries.unit (읽기 전용)  │
  │ catalog.unit  (호기)             │         │      │                          │
  │                              │         │      ▼ site_id 로 짝 맞춤        │
  │ research.substation …   ←────┼──FDW────│ facility.solar_permit (26.5만)    │
  │ research.solar_permit    ←────┤         │ facility.power_plant_osm         │
  └────────────────────────────┘         │ power_grid.* , map.*             │
                                         └──────────────────────────────────┘
```

**FDW 는 두 방향 하나씩만**:
- DB2 → DB1: 발전소 목록·좌표 (`from_timeseries`)
- DB1 → DB2: 연구원 창구에 공간 자료 노출 (`research.*`)

---

## 4. 테이블

### 4-1. `map` — 바탕 지도

| 새 이름 | 옛 이름 | 모양 | 행 | 비고 |
|---|---|---|---|---|
| map.sigungu_boundary | admin_boundary | 면 | 250 | 시군구 경계. 코드 체계는 6-1 |
| map.sigungu_code_history | 새로 | – | 수십 | 옛 시군구 코드 → 지금 코드 대응표 (6-1) |
| map.land_cover | landcover | 면 | 1,390만 | 16G. 가장 큼 |
| map.road | road | 선 | 61만 | |
| map.grid_500m | research.grid_500m | 면 | 40만 | 4326 + 5179 둘 다 |

### 4-2. `power_grid` — 전력망

| 새 이름 | 옛 이름 | 모양 | 행 | 비고 |
|---|---|---|---|---|
| power_grid.substation | substation | 점 | 1,185 | |
| power_grid.transmission_line | power_line | 선 | 4,685 | |
| restricted.distribution_spare_capacity | research.kepco_grid | – | 357만 | 배전망 접속 여유용량 (**비공개 자료**, `restricted` 스키마) |
| restricted.distribution_spare_capacity_location | research.kepco_geocoded | 점 | 22만 | 같은 이유로 비공개 |
| power_grid.transmission_line_endpoint | research.line_endpoint_clusters | 점 | 1.8천 | 지금 SRID 0 → 고쳐 넣음 |

### 4-3. `facility` — 설비 대장

| 새 이름 | 옛 이름 / 출처 | 모양 | 행 | 비고 |
|---|---|---|---|---|
| facility.solar_permit | **12-01 새로 수집** (`data/pv_facility/normalized/20261201/facilities_dedup.csv`) | 점 | 26.5만 | 옛 hub `pv_facility` 12만 건은 옮기지 않는다 |
| facility.solar_permit_source_row | `facilities_members.csv` | – | – | 원본 파일의 어느 행이 어느 설비로 묶였나 |
| facility.solar_permit_stats_recloud | RE:Cloud 인허가 현황 | – | 시군구별 | 수집 결과를 맞춰 보는 기준표 |
| facility.power_plant_osm | power_plant | 점 | 1.2만 | OpenStreetMap 출처임을 이름에 밝힘 |
| facility.ev_charger_location | ev_charger_latest | 점 | – | **위치만**. 상태 이력(37G)은 옮기지 않는다 |

### 4-4. `facility.solar_permit` 상세

| 컬럼 | 뜻 |
|---|---|
| facility_id | 번호. **한 번 매긴 번호는 바꾸지도 재사용하지도 않는다** (DB3 가 이 번호를 가리킨다) |
| permit_key | 재수집에 쓰는 자연키 (UNIQUE). 원본에 허가번호가 있으면 `permit:<시도>:<정규화한 허가번호>`, 없으면 `addr:` 뒤에 정제 주소·용량(kW)·허가일(YYYY-MM-DD)을 파이프로 이은 값의 SHA-1 앞 16자리를 붙인다. **이름까지 넣는다** (같은 번지에 100kW 미만으로 쪼갠 ○○1호·2호가 주소·용량·허가일까지 같아서). 이름·주소·용량·허가일이 모두 같은 행은 같은 설비의 이중 입력으로 보고 가장 작은 facility_id 로 합친다(`dup_of`, 적재 안 함). 20261201 기준 허가번호 6,651행, 주소 258,773행, 합침 1,302행 → 적재 264,122행, 키 중복 0. |
| name | 발전소 이름 (가려진 이름은 원문 그대로) |
| capacity_kw | 허가 용량 |
| address | 주소 |
| sido, sigungu | 시도·시군구 이름 |
| sigungu_code | 시군구 코드 (6-1 의 체계) |
| geom | 좌표 `geometry(Point, 4326)` |
| coord_source | 좌표를 어디서 얻었나: source(원본 파일) / kakao / vworld / naver / manual(사람 확인) |
| coord_quality | exact(번지까지 일치) / near(지오코더가 바로 옆 필지를 돌려줌, 수십 m) / parent(본번으로 찾음, 수십~수백 m) / failed(못 찾음, geom 비움) / none(번지 없는 마스킹 주소, 지오코딩 안 함). **발전소 매칭(100m)은 exact 만 쓰는 것이 기본** |
| self_use | 공공시설 자가용 여부 |
| license_date, start_date | 허가일, 사업개시일 |
| source_file | 원본 파일 |
| site_id | DB1 `catalog.site` 와 짝 (우리가 발전량을 수집하는 발전소만, 대부분 비어 있음). **설비↔발전소 연결의 유일한 주인** (추천안, 검토 #15). DB3 는 이 연결을 다시 적지 않는다 |
| removed_at | 재수집 때 원본에서 사라진 날. 행은 지우지 않는다 |

**지오코딩 결과 (12-04 완료)**: 약 26.5만 건 중 좌표 있음 24.4만(92%). 코드 `pipeline/fetch_data/pv_facility/geocode.py`, 캐시 `data/pv_facility/geocode_cache*.csv`, 결과 `data/pv_facility/normalized/20261201/facilities_geocoded.csv`.

| 지오코딩 `coord` 값 | 건수 | → coord_source / coord_quality |
|---|---|---|
| source | 70,375 | source / exact |
| kakao, kakao_fixed | 163,907 | kakao / exact |
| vworld | 4,058 | vworld / exact |
| naver_fixed | 4,193 | naver / exact |
| naver_loose | 1,943 | naver / near |
| naver_parent | 35 | naver / parent |
| failed | 774 | – / failed |
| none | 20,139 | – / none |

순서는 카카오 → VWorld → 네이버(NCP Maps Geocoding, 주소 보정 후). 주소 보정: 시도 오타, 빠진 시군구 채우기, 괄호 정제, 행정구역 개편(군위군 → 대구, 인천 검단·서해 → 서구, 영종·제물포 → 중구). 실패 774건은 `geocode_failed_review.csv` 로 사람 확인 중 (확인분은 coord_source=manual).

### 4-5. `from_timeseries` — DB1 에서 빌려 온 것

| 이름 | 원본 | 용도 |
|---|---|---|
| from_timeseries.site | DB1 `catalog.site` | 발전소 좌표를 지도에 올림 |
| from_timeseries.unit | DB1 `catalog.unit` | 발전소별 호기 수·이름 표시 |
| from_timeseries.site_geom (뷰) | from_timeseries.site 의 lat/lon → `geometry` | 공간 연산용 |

DB1 의 `gis_reader` 계정(읽기 전용)으로 접속한다. 주소는 IP 가 아니라 **컨테이너 이름**(`timeseries-db`)으로 적는다.

### 4-6. 옮기지 않는 것

| 옛 테이블 | 이유 | 처리 |
|---|---|---|
| ev_charger, ev_charger_status (37G) | 06-13 이후 멈춤 | 덤프 → NAS 공유 폴더 보관 |
| jeju_demand_hourly, jeju_generation_mix | 시계열 | **DB1 으로** (`timeseries.jeju_demand_1h`, `timeseries.jeju_generation_mix_1h`) |
| pf.aws_obs_daily | 시계열 | **DB1 으로** (`timeseries.weather_aws_1d`) |
| weather_station | 열수요 지사 = DB1 `catalog.heat_supply_branch` 와 같음 | DB1 쪽 하나만 |
| wind_plant_location | DB1 `catalog.site` 좌표로 대체 | 없음 |
| jeju_supply_demand_local_bak | 옛 사본 | 없음 |
| 옛 pv_facility (12만) | 새 수집본으로 대체 | 덤프 보관 |
| mv_sigungu_summary, mv_recloud_* | 옛 pv_facility 파생 | 새 solar_permit 위에 필요하면 다시 |
| tiger, topology 스키마 | 미국 주소 지오코더, 안 씀 | 확장 설치 안 함 |

---

## 5. DB 를 넘는 연결 — 외래키 대신 무엇으로 지키나

PostgreSQL 은 **DB 를 넘는 외래키를 걸 수 없다.** 그래서 `solar_permit.site_id` 가 DB1 에 실제로 있는 발전소인지, DB3 의 `solar_permit_facility_id` 가 DB2 에 있는 설비인지 DB 가 검사해 주지 않는다.

대신:
1. **매일 대조 작업 하나**가 세 DB 를 모두 본다 (검토 #29). Prefect flow 하나(`reconcile_flow`)가 DB1 `reconcile_ro`, DB2 `reconcile_ro`, DB3 `reconcile_ro` 로 각각 접속해 번호 목록을 읽고 파이썬에서 비교한다. 대조만을 위해 FDW 를 더 만들지 않는다.
   - DB2 `solar_permit.site_id` 중 DB1 `catalog.site` 에 없는 것
   - DB3 `image.subject` 의 `site_id`·`solar_permit_facility_id`, `document.document_link` 의 대상 번호 중 DB1·DB2 에 없는 것
   - 0건이 아니면 Slack 알림 (`pipeline/fetch_data/common/notify.py`).
2. **번호를 지우거나 다시 매기지 않는다.** DB1 은 호기·발전소를 지우지 않고 폐지를 품질 구간이나 용량 이력으로 표시한다. DB2 `solar_permit` 은 재수집 때 `permit_key` 로 덮어쓰고, 원본에서 사라진 설비는 `removed_at` 만 채운다. `TRUNCATE` 후 다시 넣는 방식은 쓰지 않는다.
3. 복구할 때(백업에서 되살릴 때)는 DB 끼리 시점이 다를 수 있다. 복구 절차 마지막에 1번 대조를 넣는다.

---

## 6. 좌표 규칙

| 규칙 | 내용 |
|---|---|
| 저장 | `geometry(…, 4326)` (위경도) |
| 거리·면적 계산 | 5179(한국 평면 좌표)로 바꿔서, 또는 `::geography` 로. 4326 그대로 거리를 재면 "도" 단위가 나온다 |
| 공간 인덱스 | geom 컬럼마다 GIST |
| SRID 0 금지 | 들어오는 자료는 SRID 를 반드시 지정 (CHECK) |

### 6-1. 시군구 코드 (검토 #17)

- **행정표준코드 시군구 5자리**를 쓴다 (법정동코드 앞 5자리). 세 DB 가 모두 이 체계 하나만 쓴다.
- **지금 코드만 저장한다.** 강원(2023-06, 42→51)과 전북(2024-01, 45→52)처럼 바뀐 코드는 적재할 때 `map.sigungu_code_history` 로 바꿔 넣는다. 예: 춘천 42110 → 51110.
- 원본 코드는 버리지 않는다. 출처 쪽 테이블에 `*_raw` 컬럼으로 남긴다 (예: AI Hub 메타의 `41820`).
- `map.sigungu_boundary` 를 새로 받을 때 이 체계와 같은지 먼저 확인한다.

---

## 7. 계정 (검토 #14)

| 계정 | 권한 | 쓰는 곳 |
|---|---|---|
| `gis_owner` | 테이블 소유, DDL | 마이그레이션만 |
| `gis_writer` | map·power_grid·facility·restricted 쓰기 | Prefect 수집기 (solar_permit 적재 등) |
| `timeseries_fdw` | map·power_grid·facility 읽기만. **`restricted` 없음** | DB1 `research` 의 FDW |
| `hub_app` | map·power_grid·facility 읽기. `restricted` 는 필요하면 이 계정에만 | Energy-hub 백엔드·martin |
| `restricted_ro` | `restricted` 읽기만 | 비공개 자료를 볼 권한이 있는 사람 |
| `reconcile_ro` | facility.solar_permit 의 번호 컬럼만 | 매일 대조 작업 |

- 비공개 자료는 **스키마로 막는다**. `restricted` 에 권한이 없는 계정은 FDW 로도 볼 수 없으니, LibreChat 쪽 research 창구에 실수로 노출될 길이 없다.
- 비밀번호는 `~/energy-pipeline/.env` 에만 둔다.

---

## 8. 누가 관리하나

| 할 일 | 주체 |
|---|---|
| DB2 운영(백업, 계정) | 이 파이프라인 |
| pv_facility 수집·적재 | 이 파이프라인 (`pipeline/fetch_data/pv_facility/`) |
| 전력망·바탕 지도 갱신 | **정해야 함** — 지금 Energy-hub ETL 이 멈춰 있다 |
| Energy-hub 백엔드 | 새 DB2 를 읽게 바꿀지, 접어둘지 **정해야 함** |

---

## 9. 이주 순서

DB1 과 같은 원칙: 옛 DB 는 손대지 않고, 새로 채우고, 비교하고, 바꾼다.

| 단계 | 할 일 | 확인 | 되돌리기 |
|---|---|---|---|
| 1 | `gis-db` 생성 (`/mnt/iscsi`), PostGIS, 스키마·계정 | 확장 버전 | 컨테이너 삭제 |
| 2 | map·power_grid·facility(power_plant_osm, ev_charger_location) 복사 — `pg_dump -t` 또는 FDW | 테이블별 행 수, SRID, 표본 도형 | 다시 복사 |
| 3 | solar_permit 지오코딩 → 적재 (`permit_key` 로 덮어쓰기) | coord_quality 별 개수, RE:Cloud 대비 비율(지금 97%), `permit_key` 중복 0 | 적재분 삭제 (아직 아무도 번호를 가리키지 않을 때만) |
| 4 | from_timeseries FDW 연결 (DB1 `timeseries-db` 가 먼저 있어야 함), site_id 짝 맞추기 | 대조 0건 | – |
| 5 | DB1 research 에서 DB2 공간 자료 FDW 노출 | LibreChat 에서 변전소·설비 질문 | – |
| 6 | EV 이력·옛 hub pv_facility 덤프 → NAS 보관 | 덤프 복원해 행 수 확인 | – |
| 7 | 옛 energy-hub-db 정리 | **삭제 직전 대상 목록 재확인** | 덤프에서 복원 |

---

## 10. 정해야 할 것

1. **이름 확정** (이 문서의 제안).
2. **전력망·바탕 지도를 누가 갱신하나** — Energy-hub ETL 이 멈춰 있다.
3. **Energy-hub 백엔드** — 새 DB2 를 읽게 고칠지, 접을지.
4. **EV 충전 이력** — 덤프 보관 후 DB 에서 빼도 되나 (추천: 뺀다).
5. ~~배전망 여유용량 비공개 처리~~ → `restricted` 스키마 + 전용 계정 (추천안, 7절). 확인만 필요.
6. **`permit_key` 생성 결과** — 20261201 설비 265,424행의 키와 `key_basis`를 `facilities_permit_key.csv`에 기록했다.
   - `permit` 6,651행. 원본의 허가번호 → 인허가번호 → 인허가관리번호 순으로 사용한다. 공백을 제거하고 하이픈 모양을 통일한 뒤, 같은 순위에 번호가 여러 개면 문자열 정렬의 첫 번호를 고른다. 설비 시도가 비어 있으면 원본 제공기관의 시도를 쓴다.
   - `addr` 258,773행. 기존 지오코딩 정제 함수로 지번 주소를 우선 정제하고, 정제한 지번이 비면 도로명 주소를 쓴다. `정제 주소|용량kW|허가일자|이름(공백 제거)`을 UTF-8 SHA-1로 해시한 앞 16자리를 쓴다. 용량·허가일은 정규화 결과의 값을 쓰고 누락값은 빈 문자열로 둔다.
   - 이름 없이 만들었을 때는 46,131행이 중복이었다(○○1호·2호 쪼개기 허가). 이름을 넣은 뒤 남은 중복 1,302행(944개 키)은 모든 값이 같은 이중 입력이라 `dup_of` 로 합친다(2026-12-08 결정). 원인별 건수와 예시는 `_permit_key_dups.txt`.
   - 재수집 때 키가 안 맞으면 좌표·용량으로 2차 대조한다.
