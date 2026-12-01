# DB 를 시계열 DB 와 공간 DB 두 개로 나눈다

- 상태: **제안** (2026-12-02 작성, 선배 검토 전)
- 수치는 모두 2026-12-02 실측이다.

## 요약

지금 DB 는 세 개(pv, demand, energy-hub)이고, 이름과 내용이 맞지 않는다. 나누는 기준을
**"위치(어디에 있나)는 공간 DB, 값의 흐름(언제 얼마였나)은 시계열 DB"** 로 정하고 두 개로
합친다.

- **시계열 DB**: 지금의 pv + demand. 여기에 energy-hub 에 있는 시계열(제주 수요·발전 구성, AWS 관측)을 더한다. 이 파이프라인이 쓰고 관리한다.
- **공간 DB**: 지금의 energy-hub 에서 시계열을 뺀 것. PostGIS 를 쓰고 Energy-hub 가 관리한다.
- **EV 충전 상태 이력(37GB)** 은 06-13 부터 수집이 멈췄다. 파일로 보관하고 DB 에서 뺀다.

연구원이 보는 창구(`research` 스키마, 테이블 이름)는 바꾸지 않는다. 바뀌는 건 그 뒤쪽이다.

## 지금 모습

| DB | LUN | 크기 | 들어 있는 것 |
|---|---|---|---|
| pv (`pv-data-postgres`) | sdd | 2.2GB | 발전량 790만 행, ASOS 474만 행, SMP 3종, 발전소 140곳, 연구원 창구 `research` |
| demand (`demand-postgres`) | sdc | 2.3GB | 수요-기상 시간별 636만 행, 전국 수요 5분, 제주 수급, 열수요, 발전원 구성 5분 |
| energy-hub (`energy-hub-db`) | sdd | **54GB** | EV 충전 이력 37GB, 토지피복 15GB, 도로, 배전망·격자, 변전소·송전선로, PV 설비, 제주 발전·수요 |

LUN 사용량은 sdd 62/98GB, sdc 5.2/98GB 다. sdd 를 채운 건 PV 가 아니라 EV 이력이다.

### 문제

1. **이름과 내용이 다르다.** "PV DB" 의 절반은 SMP·기상이다.
2. **같은 종류가 흩어져 있다.**
   - 기상은 세 DB 에 나뉘어 있다. ASOS 는 pv, 수요에 붙인 기온·습도(`demand_weather_1h`)는 demand, AWS 일별은 energy-hub 에 있다. `demand_weather_1h` 는 수요와 같은 ASOS CSV 를 합친 파생 테이블이라 기온 값이 `weather_asos` 와 겹친다.
   - 제주는 두 DB 에 나뉘어 있다. 수급은 demand, 발전 구성·시간별 수요는 energy-hub 에 있다. 거기에 수급 백업 사본(`jeju_supply_demand_local_bak`, 57만 행)도 energy-hub 에 따로 있다.
3. **멈춘 연결이 있다.**
   - energy-hub 의 FDW 두 개(`demand_server`, `pv_data_server`)가 고정 IP 로 적혀 있다. 11-26 재부팅 뒤 엉뚱한 컨테이너를 가리켜서 인증 오류가 난다.
   - 제주 CSV 를 energy-hub DB 로 옮기는 `energy-hub-etl` 이 3개월 전에 멈췄다. 이 파이프라인은 CSV 를 계속 쓰지만(`jeju_demand_2026.csv` 10-01 갱신), DB 는 시간별 수요가 06-30, 발전 구성이 2024-12 에 멈춰 있다.
   - 논리복제 발행 `pub_all` 은 남아 있지만 구독하는 곳이 없다(복제 슬롯 0개).
4. **멈춘 데이터가 공간을 차지한다.** EV 충전 이력(`ev_charger` 15GB, `ev_charger_status` 22GB)은 06-13 이후 들어오지 않는다.

## 결정

### 나누는 기준

| 성격 | 놓는 곳 | 예 |
|---|---|---|
| 시간축으로 쌓이는 값 | 시계열 DB | 발전량, 수요, 발전원 구성, SMP, 유가, 기상 관측값, 제주 수급 |
| 위치·모양, 지도 연산이 필요한 것 | 공간 DB | 배전망, 격자, 변전소·송전선로, 토지피복, 도로, 행정경계, PV 설비, 충전기 위치 |
| 시계열과 자주 JOIN 하는 작은 목록 | **시계열 DB** (이름 + 좌표 점) | 발전소 140곳(`plants`), 관측소 목록 |

같은 대상도 두 쪽으로 나뉜다. PV 는 설비 위치(공간)와 발전량(시계열)으로, EV 는 충전기 위치(공간)와 상태 이력(시계열)으로 나뉜다.

### 목표 구성

**시계열 DB** — 지금의 `pv-data-postgres` 를 그대로 키운다.
- 기존: `generation`, `plants`, `weather_asos`, `smp_*`, 유가(file_fdw)
- demand 에서 옮겨 옴: `demand_5min`, `gen_mix_5min`, `jeju_supply_demand`, `demand_weather_1h`, `heat_demand`, `heat_demand_location`, `mv_hourly_national`
- energy-hub 에서 옮겨 옴: `jeju_demand_hourly`, `jeju_generation_mix`, `aws_obs_daily`
- 컨테이너 이름·DB 이름(`pv`)·포트(5436)·계정은 바꾸지 않는다. 바꾸면 LibreChat, `demo_ro`·`ml_ro` 사용자의 접속 정보, `.pgpass` 가 한꺼번에 깨진다. 이름이 내용과 안 맞는 건 문서로 해결한다.

**공간 DB** — 지금의 `energy-hub-db` 에서 시계열을 뺀다.
- 남는 것: `kepco_grid`, `grid_500m`, `kepco_geocoded`, `substation`, `power_line`, `power_plant`, `landcover`, `road`, `admin_boundary`, `pv_facility`, `ev_charger_latest`, `weather_station`, `wind_plant_location`, recloud·rps 집계
- 시계열이 필요하면 시계열 DB 를 FDW 로 읽는다. 주소는 IP 가 아니라 컨테이너 이름으로 적는다.

**연결은 두 방향 하나씩만 남는다.**
- 시계열 → 공간: 연구원 창구 `research.substations` 등 공간 테이블 노출
- 공간 → 시계열: Energy-hub 백엔드가 쓰는 발전량·SMP·수요·제주

## 검토한 다른 안

| 안 | 내용 | 기각 이유 |
|---|---|---|
| 현재 유지 + 정리만 | 세 DB 를 그대로 두고 깨진 연결만 고친다 | 기상·제주가 계속 흩어지고, 새 데이터가 올 때마다 어디 둘지 다시 정해야 한다 |
| 주제별 4분할 | GIS / PV / demand / 기타 | PV 와 demand 는 같은 시계열이고 연구원이 늘 JOIN 한다. 나누면 FDW 만 는다. "기타" 는 지금의 energy-hub 처럼 기준 없이 커진다 |
| DB 하나로 통합 | pv 에 PostGIS 를 깔고 공간 데이터까지 합친다 | FDW 는 0 이 되지만 두 프로젝트(이 파이프라인, Energy-hub)가 한 DB 를 같이 소유하게 된다. 장애·백업·권한의 책임이 섞인다. pv 는 postgres 14, energy-hub 는 PostGIS 16 이라 버전도 맞춰야 한다 |

두 개로 나누면 **DB 마다 쓰는 주체가 하나**가 된다. 시계열 DB 는 이 파이프라인이, 공간 DB 는 Energy-hub 가 쓴다.

## 진행 순서

각 단계는 끝에 확인할 수 있는 것을 둔다. 앞 단계 확인이 끝나야 다음으로 간다.

### 1단계. 빼기 (공간 확보, 위험 낮음)
1. EV 이력 두 테이블(`ev_charger`, `ev_charger_status`)을 `pg_dump -Fc` 로 sdc 의 보관 폴더에 덤프한다.
   - 확인: 덤프를 임시 DB 에 복원해서 행 수가 원본과 같은지 본다.
2. 확인이 끝나면 두 테이블을 DROP 한다. 약 37GB 가 비고 sdd 여유가 32GB 에서 약 69GB 로 는다.
   - Energy-hub 백엔드의 `ev_charger_status` 사용처 1곳을 먼저 확인한다.
3. `jeju_supply_demand_local_bak` 을 demand 의 `jeju_supply_demand` 와 대조한다. 겹치면 같은 방식으로 덤프 후 DROP 한다.
4. 안 쓰는 발행 `pub_all` 을 지운다.

### 2단계. 끊긴 연결 고치기
1. energy-hub FDW 두 개의 host 를 `pv-data-postgres`, `demand-postgres` 로 바꾼다.
   - 확인: energy-hub 에서 `v_generation_hourly`, `demand_5min` 이 조회되는지 본다.
2. 제주 시간별 수요·발전 구성을 이 파이프라인이 CSV 수집 뒤 바로 DB 에 적재하게 바꾼다. 멈춘 `energy-hub-etl` 에 대한 의존을 없앤다. 처음에는 demand DB 에 적재한다(3단계에서 함께 옮긴다).

### 3단계. demand 를 시계열 DB 로 합치기
1. demand 수집 flow 3개(`unified-demand-collection`, `realtime-gen-mix-collection`, `jeju-supply-demand-db-sync`)를 잠시 멈춘다.
2. demand 테이블을 pv 로 복사한다(`pg_dump -t ... | pg_restore`).
   - 확인: 테이블별 행 수와 최신 시각이 같은지 본다.
3. 수집기의 접속 주소(`DEMAND_DB_URL`)를 pv 로 바꾼다. 연구원 창구의 `research.demand_*` 는 FDW 에서 로컬 테이블을 보는 뷰로 바꾼다. 이름은 그대로 둔다.
4. energy-hub FDW 의 demand 쪽 주소를 pv 로 바꾼다.
5. flow 를 다시 켠다. 멈춘 동안의 공백은 수집기가 DB 커서 기준으로 메운다.
   - 확인: 5분·10분 flow 가 성공하고, `test_guide_vs_db` 가 통과하는지 본다.
6. demand-postgres 는 1주일간 읽기 전용으로 두었다가 덤프·보관한 뒤 내린다.

### 4단계. energy-hub 의 시계열을 시계열 DB 로
- `jeju_demand_hourly`, `jeju_generation_mix`, `aws_obs_daily` 를 pv 로 옮긴다. energy-hub 는 FDW 로 읽는다.
- 확인: Energy-hub 백엔드가 같은 결과를 내는지 본다.

### 5단계. 정리 (선택)
- LUN 배치를 정리한다. sdc 는 시계열 DB(이 파이프라인), sdd 는 공간 DB(Energy-hub)로 나누면 LUN 마다 주인이 하나가 된다. pv 데이터 폴더를 sdc 로 옮기는 작업은 수 분의 중단이 필요하다.
- README, 런북, GitBook 카탈로그, MCP `describe_data` 를 새 구성에 맞춘다.

## 정해야 할 것

1. **EV 충전 데이터를 계속 수집할 계획이 있는가.** 없으면 1단계대로 보관 후 삭제한다. 있으면 시계열 DB 로 옮기고 수집기를 되살린다.
2. **공간 DB 와 Energy-hub 프로젝트의 주인은 누구인가.** `energy-hub-etl`·프론트엔드·nginx 가 멈춰 있다. 공간 DB 를 계속 갱신할 주체가 없으면, 공간 DB 도 이 파이프라인이 맡을지 정해야 한다.
3. **3단계의 중단 시간.** demand 수집이 수십 분 멈춘다. 공백은 수집기가 메우지만, 실시간 화면을 보는 사람이 있다면 시간대를 맞춰야 한다.

## 결과

- 새 데이터가 들어오면 "위치인가, 값의 흐름인가" 하나만 물으면 둘 곳이 정해진다.
- DB 사이 연결은 FDW 두 방향으로 줄고, 모두 컨테이너 이름으로 적혀서 재부팅에 깨지지 않는다.
- 대가로 3단계 동안 demand 조회 경로가 바뀐다. 연구원 창구 이름은 그대로라 연구원 쪽 변경은 없다.
- DB 이름 `pv` 는 내용과 맞지 않은 채 남는다. 접속 정보를 깨지 않기 위해 받아들인 것이다.
