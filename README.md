# Energy-Data-pipeline

국내 발전량, 전력수요, SMP, 기상, 유가, 열 생산실적을 자동으로 모아 PostgreSQL에 쌓는 수집 서버입니다. 수집 일정은 Prefect 2가 관리합니다. 시계열은 DB1, 공간 자료는 DB2, 문서와 이미지 정보는 DB3에 나눠 저장합니다.

| 찾는 내용 | 바로 가기 |
|---|---|
| 데이터를 조회하고 싶다 | [데이터 조회](#데이터-조회) |
| 수집이 잘 도는지 확인하고 싶다 | [일상 점검](#일상-점검), [수집 일정](#수집-일정) |
| 코드를 고쳐 반영하고 싶다 | [배포](#배포) |
| 장애가 났다 | [문제 해결](#문제-해결) |
| 수집기를 개발하고 싶다 | [개발](#개발) |

## 구성

```
 공공 API·웹 ──▶ flow 컨테이너 ──▶ DB1 timeseries-db ◀──FDW──▶ DB2 gis-db
                     ▲        └──▶ NAS 원본, CSV
                     │ 실행
           energy-pipeline-worker (energy-pool)
                     ▲ 일정
           energy-prefect-server ──▶ energy-prefect-postgres

 AI Hub 이미지 ──▶ SeaweedFS (원본, NAS)
              └──▶ DB3 document-db (메타데이터, 라벨, 객체 키)
```

### 데이터베이스

세 DB 모두 PostgreSQL 16이고, 데이터 파일은 NAS iSCSI 디스크의 `/mnt/iscsi/postgres/<컨테이너 이름>`에 있습니다.

| | 컨테이너 / DB 이름 | 담는 것 | 서버에서 접속 | 설계 |
|---|---|---|---|---|
| DB1 시계열 | `timeseries-db` / `energy_timeseries` | 발전소와 호기 목록, 발전량, 수요, SMP, 기상, 일사량, 열 | `127.0.0.1:5438` | [02](DB-PRD/02-db1-design.md) |
| DB2 공간 (PostGIS) | `gis-db` / `energy_gis` | 행정경계, 토지피복, 도로, 전력망, 태양광 인허가 | 호스트 포트 없음 | [03](DB-PRD/03-db2-design.md) |
| DB3 문서·이미지 (pgvector) | `document-db` / `energy_document` | 출처, 문서, 이미지 메타데이터와 라벨 | `127.0.0.1:5439` | [04](DB-PRD/04-db3-design.md) |

- DB1과 DB2는 FDW로 서로의 일부 테이블을 읽습니다. DB1에서 `research.substation`을 조회하면 DB2의 변전소가 나옵니다.
- 이미지 원본은 DB3에 넣지 않습니다. NAS의 SeaweedFS `pv-images` 버킷에 저장하고 DB3에는 객체 키를 기록합니다. S3 주소는 서버 안에서만 열리는 `http://127.0.0.1:9000`입니다.
- 이전 DB인 `pv-data-postgres`, `demand-postgres`, `energy-hub-db`는 복구와 대조용으로 보관하며 운영 수집의 기본 대상은 DB1입니다.

### 수집 서비스

| 이름 | 역할 |
|---|---|
| `energy-prefect-server` | 일정과 실행 기록을 관리합니다. UI는 서버의 `http://localhost:4400`입니다 |
| `energy-prefect-postgres` | Prefect 실행 기록과 스케줄 메타데이터 DB입니다 |
| `energy-pipeline-worker` | `energy-pool`에서 작업을 받아 flow마다 컨테이너를 띄웁니다 |
| `energy-deployer` | 배포를 Prefect에 등록하고 종료합니다. 평소에 멈춰 있는 것이 정상입니다 |

Compose 서비스 이름은 `pv-worker`, `pv-deployer`처럼 옛 이름을 씁니다. `docker` 명령에는 위 표의 컨테이너 이름을, `docker compose` 명령에는 서비스 이름을 넣습니다.

## 데이터 조회

방법은 세 가지입니다.

- **LibreChat** — 한국어로 질문하면 AI가 SQL을 작성하고 공용 읽기전용 role `demo_ro`로 실행합니다. 사용한 SQL과 CSV 링크도 제공하며, 접속과 사용법은 [GitBook 안내](docs/gitbook/README.md)에 있습니다.
- **Jupyter 노트북** — [DB 조회 예제](DB-PRD/notebooks/01_db_query_examples.ipynb)에 로컬 Mac/PC의 SSH 터널 연결, DB1~3 기본 조회, SeaweedFS 이미지 미리보기 및 CSV 저장 예제가 있습니다. 서버에서 실행하려면 노트북의 `LOCAL`을 `False`로 바꿉니다.
- **SQL** — 서버에서 `psql`로 접속합니다.

```bash
docker exec -it -e PGOPTIONS='-c default_transaction_read_only=on' \
  timeseries-db psql -X -U research_ro -d energy_timeseries
```

```sql
SELECT ts, unit_name, gen_kwh
FROM research.solar_generation_1h
WHERE unit_id = 9 AND ts >= '2024-06-01' AND ts < '2024-06-08'
ORDER BY ts;
```

### DB1 `research` 뷰

| 분야 | 뷰 | 내용 |
|---|---|---|
| 발전소 | `site`, `unit` | 발전소, 호기. 발전원, 운영사, 용량 |
| 발전량 | `generation_1h`, `generation_1d`, `generation_1mo` | 호기별 발전량(kWh). 시간, 일, 월 |
| | `solar_generation_1h`, `wind_generation_1h` | 태양광, 풍력만 고른 시간별 발전량 |
| 수급 | `demand_5min`, `generation_mix_5min` | 전국 수요, 발전원별 출력(MW) |
| | `demand_weather_1h` | 전국 평균 수요와 관측소별 기온, 습도 |
| 제주 | `jeju_supply_demand_5min`, `jeju_demand_1h`, `jeju_generation_mix_1h` | 수급, 수요, 연료원별 거래량 |
| 가격 | `smp_1h`, `smp_jeju_realtime_15min`, `smp_weighted_avg` | SMP |
| | `oil_1h` | 브렌트, WTI |
| 기상 | `weather_asos_1h`, `weather_aws_1h`, `weather_aws_1d` | ASOS 시간별, AWS 시간별과 일별 |
| 일사량 | `solar_irradiance_1h`, `unit_solar_irradiance_1h` | 천리안 2A(GK2A) 일사량. 발전소별, 호기별 |
| 열 | `heat_demand_1h`, `kdh_production_1h` | 열수요, 한국지역난방공사(KDH) 생산실적 |
| 공간 (DB2) | `substation`, `transmission_line`, `solar_permit`, `sigungu_boundary` | 변전소, 송전선로, 태양광 인허가, 시군구 경계 |

LibreChat은 `research` 대신 `mcp` 스키마를 읽습니다. `mcp.generation`, `mcp.smp_hourly`처럼 뷰 이름도 다르므로 SQL을 옮길 때 [대응 관계](DB-PRD/06-mcp.md)를 확인합니다.

### 값을 쓸 때 주의할 점

- 발전량과 수요의 `ts`는 한국 시간이며 구간이 시작하는 시각입니다. `13:00`의 발전량은 13:00~14:00에 해당합니다.
- `weather_aws_1h`의 `ts`는 KST 정시 관측 시각입니다. 발전량의 구간 시작과 의미가 다르므로 결합할 때 구분합니다.
- GK2A의 `ts`는 원본의 정시 라벨입니다. 누적 구간을 검증하기 전이라 발전량의 구간 시작과 같다고 볼 수 없습니다.
- KDH 실적은 날짜와 1~24시 코드를 원천 그대로 보존합니다. 생산항목별 단위와 시간 기준을 확인할 때까지 합산하지 않습니다.
- 기상 예보 함수의 시각은 UTC입니다.
- `unit_solar_irradiance_1h`와 `demand_weather_1h`에는 같은 값이 호기나 관측소마다 반복됩니다. 그대로 더하면 중복 집계됩니다.
- DB3 이미지를 학습에 쓰기 전에 `image.usage`의 `use_for_training`을 확인합니다.

AWS는 2018년부터, GK2A는 태양광 발전소 42곳을 대상으로 2019-07-25부터 과거 자료를 채우고 있습니다. AI Hub 71348 이미지도 적재 중입니다(2026-12-21 기준). 분석 전에 필요한 기간이 들어왔는지 조회하고, 진행 기록은 [AWS](DB-PRD/022-weather-nationwide.md), [GK2A](DB-PRD/042-gk2a-solar-raster.md), [AI Hub](DB-PRD/05-migration-runbook.md#ai-hub-71348-nas-수집) 문서에서 확인합니다.

## 일상 점검

```bash
# 컨테이너 상태
docker ps --format 'table {{.Names}}\t{{.Status}}' | grep -E 'timeseries-db|gis-db|document-db|energy-p'

# 워커 로그
docker logs --tail 50 energy-pipeline-worker

# 등록된 배포와 최근 실행
docker exec energy-pipeline-worker prefect deployment ls
docker exec energy-pipeline-worker prefect flow-run ls --limit 20

# 이미지 저장소
systemctl --user status energy-seaweedfs energy-images.socket
```

Prefect UI의 Flow Runs에서도 실행 결과를 볼 수 있습니다. 수집된 최신 시각은 DB1에서 확인합니다.

```sql
SELECT max(ts) FROM research.demand_5min;
SELECT max(ts) FROM research.weather_aws_1h;
SELECT max(performance_date) FROM research.kdh_production_1h;
```

ASOS·AWS·GK2A는 매시 15분 최신 두 정시의 관측값을 수집합니다. AWS와 GK2A의 과거 자료는 별도 배포에서 시간순으로 채웁니다. 과거 적재 진행은 `catalog.aws_hourly_collection`과 `catalog.solar_point_day`를 확인합니다. 월 1회 수집하는 남동발전 자료는 최신값이 전월 말이면 정상입니다.

실패한 수집은 Prefect UI에서 해당 배포의 *Run*을 눌러 다시 실행합니다. 터미널에서는 `flow 이름/배포 이름`을 지정합니다.

```bash
docker exec energy-pipeline-worker \
  prefect deployment run 'Daily KDH Production Flow/daily-kdh-production'
```

## 수집 일정

2026-12-21 기준 Prefect에 배포 26개가 등록돼 있습니다. 24개가 활성 상태이고 이전 DB 동기화용 2개는 중지 상태입니다. 시각은 모두 KST입니다.

| 배포 | 주기 | 내용 |
|---|---|---|
| `jeju-realtime-collection` | 5분 | 제주 계통수급 실시간 |
| `realtime-gen-mix-collection` | 5분 | KPX 발전원별 출력 |
| `unified-demand-collection` | 10분 | 전국 수요 |
| `jeju-supply-demand-db-sync` | 10분 | 제주 수급 CSV를 DB1에 적재 |
| `hourly-oil-price` | 매시 05분 | 브렌트, WTI |
| `hourly-weather-live` | 매시 15분 | 전국 ASOS·AWS 및 태양광 발전소 GK2A 최신 정시 관측 |
| `aws-nationwide-hourly` | 매시 20분 | 전국 AWS 과거 시간자료 (실행당 최대 2,000시간) |
| `gk2a-solar-hourly` | 매시 45분 | 태양광 발전소 42곳의 과거 위성 일사량 |
| `historical-gen-mix-reconciliation` | 매일 02:15 | 최근 3일 발전원별 출력 결측 보완 |
| `daily-weather-collection` | 매일 09:00 | 기상청 ASOS 일별 자료 보완 |
| `daily-smp-collection` | 매일 09:00 | 전날 SMP |
| `daily-nambu-pv-collection` | 매일 09:30 | 남부발전 태양광 |
| `daily-komipo-collection` | 매일 10:30 | 중부발전 신재생 |
| `daily-kdh-production` | 매일 13:00 | [KDH 생산실적](pipeline/fetch_data/heat/README.md) |
| `daily-smp-realtime-jeju` | 매일 19:00 | 제주 실시간 15분 SMP |
| `weekly-smp-legacy-sync` | 매주 월 07:00 | SMP 개인 DB 백업 |
| `jeju-sukub-monthly-collection` | 매월 1일 01:00 | 제주 수급 전월분 |
| `jeju-gen-monthly-collection` | 매월 1일 02:00 | 제주 연료원별 거래량 |
| `monthly-smp-aggregate` | 매월 2일 07:00 | SMP 월·연 가중평균 |
| `monthly-namdong-pv-collection` | 매월 10일 10:00 | 남동발전 태양광 |
| `monthly-koen-gen-collection` | 매월 10일 10:00 | 남동발전 풍력, 화력, 연료전지, 소수력 |
| `jeju-demand-quarterly-collection` | 1·4·7·10월 1일 03:00 | 제주 시간별 수요 |
| `yearly-ekr-pv-collection` | 매년 1월 8일 04:00 | 농어촌공사 영암·율치 태양광 |
| `yearly-ewp-pv-collection` | 매년 2월 8일 05:00 | 동서발전 태양광 |
| `db1-sync-realtime` | **중지** | 이전 DB의 5분 자료를 DB1로 복사 |
| `db1-sync-daily` | **중지** | 이전 DB의 나머지 자료를 DB1로 복사 |

수집기가 DB1에 직접 쓰고 있으므로 `db1-sync-*`는 다시 켜지 않습니다. `weekly-smp-legacy-sync`는 이름이 비슷하지만 별도의 백업 작업이며 활성 상태입니다.

배포 정의는 다섯 곳에 나뉘어 있습니다.

- 공통 수집: [`deploy.py`](pipeline/prefect_flows/deploy.py)의 `DEPLOYMENTS`
- 최신 기상: [`weather_live_flow.py`](pipeline/prefect_flows/weather_live_flow.py)
- AWS: [`aws_flow.py`](pipeline/prefect_flows/aws_flow.py)
- GK2A: [`solar_irradiance_flow.py`](pipeline/prefect_flows/solar_irradiance_flow.py)
- KDH: [`heat_flow.py`](pipeline/prefect_flows/heat_flow.py)

`deploy.py`에는 `daily-collection-summary`(매일 11:00 Slack 요약)도 정의돼 있지만 현재 Prefect에는 등록돼 있지 않습니다.

## 배포

### 이미지와 실행 환경

| 구분 | 현재 방식 |
|---|---|
| GHCR 이미지 | `main`에 푸시하면 [GitHub Actions](.github/workflows/docker-publish.yml)가 이미지 4개를 빌드해 `latest`와 커밋 SHA 태그로 올립니다. 서버에는 자동으로 반영되지 않습니다 |
| 운영 수집 이미지 | 서버에서 빌드한 로컬 태그로 고정했습니다. 배포마다 이미지가 지정돼 있고 `image_pull_policy`가 `Never`라 서버에 있는 이미지만 씁니다 |
| 호스트 파일 | 데이터, 인증 파일, NAS는 실행할 때 컨테이너에 연결합니다. 이미지를 바꿔도 이 파일은 그대로입니다 |

실제 사용 중인 태그는 Prefect UI의 각 배포 설정에서 확인합니다.

### 수집 코드 반영

1. [신규 DB 운영 문서](DB-PRD/05-migration-runbook.md#prefect-운영-전환-2026-12-21)의 빌드 명령으로 새 태그의 이미지를 만듭니다. 운영 중인 태그는 덮어쓰지 않습니다.
2. 현재 배포 목록과 `DEPLOYMENTS`의 차이를 확인합니다. 등록기를 실행하면 `DEPLOYMENTS` 전체가 등록되므로 `daily-collection-summary`도 추가됩니다.
3. `~/energy-pipeline/.env`의 `PREFECT_COLLECTOR_IMAGE`를 새 태그로 바꿉니다.
4. 등록기만 실행합니다.

```bash
cd ~/energy-pipeline
docker compose up --no-deps --pull never pv-deployer
```

다음 실행부터 새 이미지를 씁니다. 이미 실행 중인 작업은 이전 이미지로 끝납니다. 되돌릴 때는 이전 태그를 넣고 4번을 다시 실행합니다.

최신 기상, AWS, GK2A, KDH는 각 배포를 별도로 갱신합니다. 각 flow 파일의 `deploy()`가 이미지와 인증 파일 경로를 인자로 받아 등록합니다.

> 운영 중에는 변경하려는 서비스와 영향을 받는 배포를 확인하고 해당 서비스에 `--no-deps`를 지정합니다. 전체 Compose 재생성이나 종료는 DB와 Prefect 서버까지 영향을 줄 수 있으므로 서비스 복구 계획을 확인합니다. 동일 네트워크에 별도 스택의 컨테이너가 연결돼 있어 `--remove-orphans`의 대상도 확인합니다.

DB1~3은 별도 Compose 프로젝트 `energy-db-next`([설정](ops/docker/compose.db-next.yml))로 관리합니다. 최초 구축과 스키마 변경 절차는 [운영 문서](DB-PRD/05-migration-runbook.md)를 따릅니다. LibreChat은 `~/librechat/`에서 따로 운영하며 [배포 절차](DB-PRD/06-mcp.md#배포)도 별도입니다.

### 저장소 폴더를 옮기거나 지우기 전에

운영 서버의 `/mnt/nvme/Energy-Data-pipeline`은 소스 코드 보관용으로만 쓰이지 않습니다. 실행 중인 서비스가 이 경로를 직접 읽고 씁니다.

| 호스트 경로 | 사용하는 곳 |
|---|---|
| `/mnt/nvme/Energy-Data-pipeline/data` | 공통 수집 flow의 `/app/data`. CSV와 수집 커서 |
| `/mnt/nvme/Energy-Data-pipeline/data/oil` | DB1의 `/oil-data`. 유가 뷰의 원본 |
| `/mnt/nvme/Energy-Data-pipeline/ops/sql/next` | AI Hub 적재 서비스가 실행하는 스크립트 |
| 저장소의 `llm/`, `docs/gitbook/` | LibreChat 설정과 스킬, MCP 문서 조회에 연결된 파일 |
| `~/energy-pipeline/docker-compose.yml`, `.env` | 서버 배포 설정과 이미지 태그 |
| `/mnt/iscsi-renewable/jeju_data` | 공통 수집 flow의 제주 CSV |
| `/mnt/nvme/weather-data/nas-weather` | DB1의 예보 원본, GK2A와 KDH 원본 |
| `~/energy-pipeline/db-next/` | DB 비밀번호와 API 인증 파일 |

수집기 Python 코드는 실행 이미지 안에 있으므로 이미지 전용 서버를 구성할 수 있습니다. 현재 서버에서 저장소를 정리하려면 위 런타임 파일과 개발 브랜치의 미커밋 변경을 먼저 분리해 보관합니다. 소스 없는 배포 폴더 구성에는 다음 파일이 필요합니다.

1. 운영 데이터와 유가 CSV
2. 설정, 문서, LibreChat 스킬
3. systemd 서비스와 서비스가 실행하는 스크립트
4. 인증 파일
5. 미커밋 개발 작업의 별도 보관

옮긴 경로를 Compose, Prefect 배포, systemd에 반영하고 수집과 조회를 확인한 뒤 기존 폴더를 정리합니다.

## 문제 해결

| 증상 | 확인할 것 |
|---|---|
| flow가 이미지를 찾지 못함 | 배포에 지정된 태그가 `docker images energy-data-pipeline`에 있는지 확인합니다. 자동으로 내려받지 않습니다 |
| 재부팅 뒤 수집이 멈춤 | `systemctl --user status energy-db-next`로 확인합니다. NAS 마운트와 DB 파일을 검증한 뒤 DB1~3, Prefect 내부 DB, 서버, Worker 순으로 시작하는 서비스입니다 |
| NAS 디스크가 마운트되지 않음 | [iSCSI·Docker 복구 런북](docs/ISCSI_DOCKER_RECOVERY.md) |
| ASOS가 401로 실패 | 공공데이터포털에서 API 활용기간을 연장합니다. 다음 실행부터 빠진 날짜를 최대 31일씩 채웁니다 |
| 중부발전이 429로 실패 | 하루 호출 한도(약 1,000회)를 넘었습니다. 다음 날 이어서 받습니다 |
| KPX 수집이 03:05 전후 실패 | KPX 점검 시간입니다. 다음 회차가 채웁니다 |
| 발전량 수집이 "`catalog.unit_collector_key` 에 없는 설비"로 멈춤 | 원천의 설비 표기가 바뀌었는지 확인하고 DB1 `catalog`에 호기와 수집기 키를 등록한 뒤 다시 실행합니다 |
| koenergy.kr SSL 오류 | 사이트가 중간 인증서를 빠뜨려 수집기가 보충합니다. 인증서가 바뀌었는지 확인합니다 |
| KDH의 DB 적재 실패 | 원본이 NAS에 남아 있어 다음 실행에서 다시 적재합니다. [KDH 안내](pipeline/fetch_data/heat/README.md) |

`data/` 아래 `pwrgentran`, `komipo` parquet은 수집 커서와 미적재 원본이므로 지우지 않습니다. 이전 DB로 되돌리는 절차는 [복구와 폐기](DB-PRD/05-migration-runbook.md#복구와-폐기)에 있습니다.

## 개발

```bash
uv sync
uv run pytest
```

호스트에서 수집기를 직접 실행하면 `.env`의 DB에 실제로 쓸 수 있습니다. `DB_URL`이 가장 먼저 적용되고, 없으면 `PV_DATABASE_URL`과 `LOCAL_DB_URL`을 봅니다. 개발용 DB를 지정하고 운영 재수집에는 Prefect를 씁니다.

```
pipeline/
  fetch_data/       데이터별 수집기
    common/         DB 주소, 발전량 적재, 알림 공용 코드
  prefect_flows/    flow와 배포 등록
  tests/
ops/
  docker/           Compose, Dockerfile
  sql/next/         DB1~3 스키마와 이관 스크립트
  systemd/          부팅 복구, 이미지 저장소, 적재 서비스
  scripts/          백업, 복원, 일회성 도구
llm/                LibreChat과 MCP
DB-PRD/             DB 설계와 운영 문서
docs/               런북, ADR, GitBook 원고
```

- `@flow`는 `pipeline/prefect_flows/`에 둡니다.
- 수집기 파일 이름은 `*_collect`(정기 수집), `*_backfill`(과거 수집), `*_transform`(변환)으로 끝냅니다.
- 처음 보는 발전 설비는 자동으로 등록하지 않고 오류로 멈춥니다.
- 새 데이터는 [NEW_SOURCE_PLAYBOOK](docs/NEW_SOURCE_PLAYBOOK.md)을 따라 추가합니다.

### 환경 변수

공통 설정은 `~/energy-pipeline/.env`에 둡니다. DB1~3 비밀번호와 AWS, GK2A, KDH 인증 파일은 `~/energy-pipeline/db-next/`에 있습니다. 파일 권한은 0600으로 유지하고 커밋이나 이미지에 넣지 않습니다.

| 변수 | 용도 |
|---|---|
| `PREFECT_COLLECTOR_IMAGE` | 공통 수집 배포에 쓸 이미지 |
| `PREFECT_COLLECTOR_ENERGY_DB1` | `1`이면 DB1에 직접 적재 |
| `PREFECT_COLLECTOR_TIMESERIES_DB_URL` | 비밀번호를 뺀 DB1 주소 |
| `PREFECT_COLLECTOR_DB1_PGPASS_FILE` | DB1 비밀번호 파일의 절대 경로 |
| `SERVICE_KEY`, `NAMBU_API_KEY`, `NAMDONG_WIND_KEY`, `KOMIPO_API_KEY` | 수집 API 키 |
| `SLACK_WEBHOOK_URL` | 수집 알림 |
| `SMP_LEGACY_DB_URL` | SMP 개인 DB 백업. 없으면 건너뜁니다 |

공통 수집 설정을 바꾸면 `pv-deployer`를 다시 실행해야 배포에 반영됩니다.

## 더 읽을 문서

- [DB 설계 문서 목록](DB-PRD/README.md)
- [신규 DB 구축, 전환, 복구](DB-PRD/05-migration-runbook.md)
- [LibreChat과 MCP](DB-PRD/06-mcp.md)
- [설계 결정 기록](docs/adr/)
- [수집·적재 구조](docs/ARCHITECTURE.md): 이전 DB 기준으로 쓰인 부분이 있습니다
