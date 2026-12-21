# Energy-Data-pipeline

국내 발전량·전력수요·SMP·기상·유가 데이터를 매일 자동으로 모아 PostgreSQL 에 쌓는 수집 서버다.
수집 일정은 Prefect 2 가 돌리고, 연구원은 직접 SQL 이나 LibreChat 자연어 조회로 꺼내 쓴다.

- **운영자**는 위에서부터 읽는다. 배포·점검·장애 대응이 앞에 있다.
- **연구원**은 [데이터 목록](#데이터-목록-연구원용)과 [GitBook 안내](docs/gitbook/README.md)로 바로 가면 된다.

한국지역난방공사 생산실적 추가: [이관·13시 자동 수집 안내](pipeline/fetch_data/heat/README.md).

---

## 한눈에 보기

```
 개발 PC ──git push──▶ GitHub ──Actions 빌드──▶ GHCR 이미지
                                                   │ docker compose pull
                                                   ▼
 ┌──────────────── 운영 서버 (~/energy-pipeline, 코드 없음) ────────────────┐
 │  energy-prefect-server ◀── energy-pipeline-worker ──▶ flow 컨테이너 (GHCR 이미지)  │
 │        │ (일정 관리)        (실행 요청)          │ 수집 → 적재            │
 │        ▼                                         ▼                        │
 │  energy-prefect-postgres                 pv-data-postgres   demand-postgres   │
 │  (Prefect 내부 기록)                 (발전·SMP·기상)    (수요·발전원 구성) │
 └──────────────────────────────────────────────┬─────────────┬─────────────┘
                                                │ 데이터 파일  │
                                       NAS iSCSI 디스크 (/mnt/iscsi-renewable, /mnt/iscsi)
```

| 컨테이너 | 하는 일 | 접속 (서버에서) |
|---|---|---|
| `pv-data-postgres` | 메인 DB. 발전량·발전소·SMP·기상 | `localhost:5436` (db/user `pv`) |
| `demand-postgres` | 수요 DB. 전국 수요 5분·발전원 구성 5분·제주 수급 | `localhost:5433` (db/user `demand`) |
| `energy-prefect-server` | 수집 일정·실행 기록. 웹 UI (내부 API DNS `energy-prefect-server`) | `http://localhost:4400` (서버 안에서만) |
| `energy-prefect-postgres` | Prefect 내부 기록용 DB | 외부 노출 없음 |
| `energy-pipeline-worker` | 일정이 되면 flow 컨테이너를 띄운다 | - |
| `energy-deployer` | 기동할 때 한 번 실행돼 수집 일정 19개를 등록하고 끝난다 | - |

**용어 세 개를 섞지 않는다.**
- **iSCSI** 는 DB 파일이 실제로 놓인 NAS 디스크다. 서버에는 `/mnt/iscsi-renewable`(pv DB), `/mnt/iscsi`(demand DB) 폴더로 보인다.
- **FDW** 는 한 DB 가 다른 DB 의 테이블을 자기 것처럼 읽는 연결이다. pv DB 의 `research.gen_mix_5min` 같은 테이블은 실제로는 demand DB 를 읽고 있다.
- **배포(GHCR)** 는 수집 코드 이미지만 바꾼다. DB 컨테이너는 공식 `postgres:14` 이미지라 배포와 상관없고, 데이터도 그대로다.

---

## 배포

코드는 개발 PC 에서 고치고, 서버는 이미지를 받기만 한다.

```bash
# 1) 개발 PC
git push origin main
#    → GitHub Actions 'docker-publish' 가 이미지를 빌드해
#      ghcr.io/energy-ai-transformation/energy-data-pipeline:{latest, <커밋sha>} 로 올린다.
#      Actions 탭에서 초록색이 될 때까지 기다린다.

# 2) 서버
cd ~/energy-pipeline
docker compose pull
docker compose up -d        # energy-deployer 가 다시 돌며 일정을 재등록한다
```

- 다음 flow 실행부터 새 코드가 쓰인다. 이미 돌고 있는 실행은 옛 이미지로 끝난다.
- **되돌리기**: `docker-compose.yml` 의 `:latest` 를 `:<이전 커밋sha>` 로 바꾸고 2) 를 반복한다.
- **compose 파일을 고쳤다면** 저장소의 `ops/docker/docker-compose.yml` 을 `~/energy-pipeline/` 로 다시 복사해야 반영된다.
- **`.env` 를 고쳤다면** `docker compose up -d` 만 다시 하면 된다. API 키는 등록 시점에 flow 설정에 들어가므로 deployer 가 다시 돌아야 반영된다.
- 일일 수집(09:00~10:30 KST) 시간대는 피해서 배포한다.

### LibreChat (연구원 자연어 조회)

수집 파이프라인과 같은 방식이다. main 푸시 때 이미지 3개가 GHCR 로 빌드되고
(`energy-mcp`, `energy-librechat`, `energy-llm-nginx`), 서버는 `~/librechat/` 에서 받기만 한다.

```bash
cd ~/librechat
docker compose pull && docker compose up -d
```

- 접속은 **Tailscale 주소에서만** 열린다(`100.127.20.105:8099`, CSV `:8098`). 연구원은 authkey 로 tailnet 에 합류한 뒤 접속한다. 절차는 `ops/tailscale/`.
- `~/librechat/` 에 두는 것: `compose.yml`(저장소 `llm/librechat/compose.yml` 사본)과 env 파일 `.env`(DEMO_RO_PW), `librechat.env`(OpenAI 키), `mcp.env`, `weather.env`. env 파일은 권한 600. nginx.conf·librechat.yaml·skills 는 이미지에 들어 있다.
- 연구원 계정·대화는 docker 볼륨 `librechat-users` 에 있다. 지우지 않는다. `docker compose down -v` 는 쓰지 않는다.
- **처음 전환할 때만** 옛 8109 스택의 계정을 옮긴다. 원본 볼륨은 확인이 끝날 때까지 남겨 둔다.
  ```bash
  docker stop librechat-direct-ip librechat-direct-ip-mongo   # mongod 가 꺼진 상태에서 복사해야 한다
  docker compose create mongodb                               # librechat-users 볼륨을 이 스택 소유로 만든다
  docker run --rm -v librechat-direct-ip_mongo-data:/from:ro -v librechat-users:/to alpine cp -a /from/. /to/
  docker compose up -d
  ```
- 설정(nginx.conf, librechat.yaml, skills)과 GitBook 문서(`describe_data` 카탈로그)를 고치면 main 에 푸시하고 위 명령을 다시 돌린다.

### 서버 처음 세팅

```bash
# GHCR 로그인 — GitHub 개인 토큰(classic), read:packages 권한만
echo <토큰> | docker login ghcr.io -u <GitHub아이디> --password-stdin

mkdir -p ~/energy-pipeline && cd ~/energy-pipeline
cp <저장소>/ops/docker/docker-compose.yml .
cp <저장소>/.env .  && chmod 600 .env
docker compose pull && docker compose up -d
```

compose 는 아래 호스트 경로를 직접 붙인다. 다른 서버로 옮길 때는 이 경로부터 맞춘다.

| 경로 | 용도 |
|---|---|
| `/mnt/iscsi-renewable/postgres/pv-data-postgres` | pv DB 데이터 (iSCSI) |
| `/mnt/iscsi/postgres/demand-postgres` | demand DB 데이터 (iSCSI) |
| `/mnt/nvme/Energy-Data-pipeline/data` | 수집 결과 CSV·커서 parquet. flow 컨테이너가 `/app/data` 로 쓴다 |
| `/mnt/nvme/weather-data/nas-weather` | 동네예보 원본 (읽기 전용) |
| `/mnt/iscsi-renewable/jeju_data` | 제주 CSV (Energy-hub 와 주고받는 파일) |

재부팅 뒤 자동 기동은 `ops/systemd/energy-data-pipeline.service` 가 맡는다. 설치는 `sudo ops/scripts/install_boot_recovery.sh`.

---

## 일상 점검

```bash
docker ps --format '{{.Names}}\t{{.Status}}' | grep -E 'pv-|demand'   # 컨테이너가 떠 있는지
docker logs --tail 50 energy-pipeline-worker                               # 실행 요청이 나가는지
```

- **실행 결과**는 Prefect UI(`http://localhost:4400`) 의 Flow Runs 에서 본다. 실패하면 Slack 으로도 알림이 온다.
- **데이터가 들어왔는지**는 DB 에서 바로 본다.
  ```sql
  SELECT p.operator, p.fuel_type, max(g.timestamp)
  FROM generation g JOIN plants p USING (plant_id) GROUP BY 1, 2 ORDER BY 1, 2;
  ```
  월 1회 수집(남동)은 최신값이 전월 말이 정상이다.
- **수동 재실행**: Prefect UI 에서 deployment 를 골라 *Run* 을 누른다. 컨테이너·이미지 조건이 운영과 같아서 이 방법이 가장 안전하다.

### 수집 일정 (KST)

| Deployment | 주기 | 내용 |
|---|---|---|
| `jeju-realtime-collection` | 5분 | 제주 계통수급 실시간 |
| `realtime-gen-mix-collection` | 5분 | KPX 발전원별 발전량 → demand DB `gen_mix_5min` |
| `unified-demand-collection` | 10분 | 전국 수요, 매시 수요-기상 집계 |
| `jeju-supply-demand-db-sync` | 10분 | 제주 수급 → demand DB (Energy-hub 가 FDW 로 읽음) |
| `hourly-oil-price` | 매시 05분 | 브렌트·WTI 1시간봉 → CSV (file_fdw) |
| `daily-weather-collection` | 매일 09:00 | 기상청 ASOS |
| `daily-smp-collection` | 매일 09:00 | 전날 SMP 시간별·일별 |
| `daily-nambu-pv-collection` | 매일 09:30 | 남부발전 PV |
| `daily-komipo-collection` | 매일 10:30 | 중부발전 신재생 |
| `daily-smp-realtime-jeju` | 매일 19:00 | 제주 실시간 15분 SMP |
| `weekly-smp-legacy-sync` | 매주 월 07:00 | SMP 개인 DB 백업 |
| `jeju-sukub-monthly-collection` | 매월 1일 01:00 | 제주 수급 |
| `jeju-gen-monthly-collection` | 매월 1일 02:00 | 제주 연료원별 거래량 |
| `monthly-smp-aggregate` | 매월 2일 07:00 | SMP 월·연 가중평균 |
| `monthly-namdong-pv-collection` | 매월 10일 10:00 | 남동발전 PV |
| `monthly-koen-gen-collection` | 매월 10일 10:00 | 남동발전 풍력·화력·연료전지·소수력 |
| `jeju-demand-quarterly-collection` | 분기 1일 03:00 | 제주 시간별 수요 |
| `yearly-ekr-pv-collection` | 1월 8일 04:00 | 농어촌공사 영암·율치 PV |
| `yearly-ewp-pv-collection` | 2월 8일 05:00 | 동서발전 PV |

정본은 `pipeline/prefect_flows/deploy.py` 의 `DEPLOYMENTS` 다. 이 표와 다르면 코드가 맞다.

---

## 자주 겪는 문제

| 증상 | 원인과 대응 |
|---|---|
| flow 가 `image not found` 로 실패 | 서버에 이미지가 없다. `docker compose pull` |
| `docker compose pull` 이 `denied` | GHCR 로그인이 풀렸거나 토큰이 만료됐다. 다시 `docker login ghcr.io` |
| 남동 월간 수집이 "plants 에 없는 설비" 로 멈춤 | 원천이 설비 표기를 바꿨다. 자동 등록은 일부러 막아 뒀다. 확인한 뒤 `plants` 에 등록하고 재실행 |
| KPX 발전원 구성이 매일 03:05 전후 실패 | KPX 점검 시간이다. 다음 회차가 채우므로 두면 된다 |
| koenergy.kr SSL 오류 | 사이트가 중간 인증서를 빠뜨린다. 수집기가 보충하고 있으니 인증서가 바뀌었는지 본다 |
| 중부발전 수집이 429 | 하루 호출 한도(약 1,000회) 초과. 다음 날 자동으로 이어 받는다 |
| 서버 재부팅 뒤 DB 가 안 뜸 | iSCSI 마운트 문제다. [iSCSI·Docker 복구 런북](docs/ISCSI_DOCKER_RECOVERY.md) |

**하지 말 것**
- `docker compose up --remove-orphans` 금지. 프로젝트 이름(`docker`)이 다른 스택과 겹쳐서 엉뚱한 컨테이너가 지워질 수 있다.
- `data/` 아래 `pwrgentran`·`komipo` parquet 은 지우지 않는다. 수집 커서와 미적재 원본이다.
- `.env` 를 이미지나 커밋에 넣지 않는다. `.dockerignore`·`.gitignore` 가 막고 있다.

---

## 데이터 목록 (연구원용)

접속 방법·사용 예시는 [GitBook 안내](docs/gitbook/README.md) 가 정본이다. 연구원은 `research` 스키마만 보면 된다.

LibreChat 자연어 조회는 AI 가 SQL 을 작성해 공용 읽기전용 role `demo_ro` 로 바로 실행하고, 사용한 SQL 과 CSV 링크를 함께 보여준다. OpenAI 로 전송되는 범위와 데이터 보존 기간도 GitBook 에 있다.

| 테이블 | 내용 | 주기 |
|---|---|---|
| `research.generation` | 발전소별 발전량 (kWh). 남부·남동·중부·동서·농어촌·서부 | 1시간 |
| `research.plants` | 발전소 목록. 연료원·운영사·용량·좌표·시군구 | - |
| `research.smp_hourly` | SMP 육지·제주 (원/kWh) | 1시간 |
| `research.smp_realtime_jeju` | 제주 실시간 SMP | 15분 |
| `research.smp_weighted_avg` | SMP 일·월·연 가중평균 | - |
| `research.weather_asos` | 기상청 ASOS 관측 | 1시간 |
| `research.demand_5min` | 전국 전력수요 | 5분 |
| `research.gen_mix_5min` | 발전원별 발전량 (KPX) | 5분 |
| `research.jeju_supply_demand` · `jeju_demand_hourly` · `jeju_generation_mix` | 제주 수급·수요·연료원별 거래량 | 5분·1시간·월 |
| `research.oil_hourly` | 브렌트·WTI | 1시간 |
| `research.substations` · `power_lines` · `kepco_grid` | 변전소·송전선로·배전망 | - |
| `research.heat_demand` · `aws_obs_daily` | 열수요·AWS 일별 관측 | - |

- 시간은 모두 KST, **구간 시작** 기준이다. 예를 들어 `13:00` 은 13:00~14:00 의 값이다.
- 발전량 시간 보정은 `v_generation_hourly` 한 곳에서만 한다. `research.generation` 은 그 위에 있어 따로 보정할 필요가 없다.
- 일부 테이블은 FDW 라 실제 데이터는 demand DB 나 Energy-hub DB 에 있다. 조회 방법은 똑같다.

---

## 개발

```bash
uv sync                 # 의존성
uv run pytest           # 테스트 (CI: .github/workflows/ci.yml)
```

호스트에서 수집기를 직접 돌릴 때는 `.env` 가 필요하다. DB 주소는 `resolve_db_url()` 이 컨테이너 호스트명(`pv-db`)을 `localhost:5436` 으로 바꿔 준다.

```bash
uv run python -m pipeline.fetch_data.pv.nambu_backfill --start 20260101 --end 20260131
```

### 디렉터리

```
pipeline/
  fetch_data/        수집기. 소스별 폴더 (pv, gen, komipo, smp, weather, demand, jeju, oil, ...)
    common/          DB 주소·generation 적재·Slack 알림·로거 공용 코드
  prefect_flows/     flow 래퍼와 deploy.py (일정 정본)
  tests/
ops/
  docker/            운영 compose·Dockerfile
  systemd/ scripts/  부팅 복구, DB 백업·복원, 일회성 도구
  sql/               research 스키마·FDW 정의, 마이그레이션 기록
llm/                 LibreChat + MCP 자연어 조회 서비스 (별도 compose)
docs/                런북·ADR·GitBook 원고
data/                운영 서버가 실제로 쓰는 데이터 폴더 (커밋 안 함)
```

- `@flow` 는 `pipeline/prefect_flows/` 에만 둔다. 수집기는 `run(...)` 하나를 노출한다.
- 수집기 파일명은 역할로 끝난다: `*_collect`(정기 수집), `*_backfill`(과거분), `*_transform`(형태 변환).
- 발전량은 `plants`/`generation` 코어 테이블에 바로 쓴다 (`pipeline/fetch_data/common/generation_core.py`). 처음 보는 설비는 자동으로 만들지 않고 멈춘다.
- 새 데이터 소스를 붙일 때는 [NEW_SOURCE_PLAYBOOK](docs/NEW_SOURCE_PLAYBOOK.md) 을 따른다.

### 환경 변수 (`.env`)

운영 정본은 **`~/energy-pipeline/.env`** 하나다(권한 600). 서버의 저장소 루트 `.env` 는 이 파일을 가리키는 심볼릭 링크라서, 컨테이너와 호스트에서 돌리는 수집기가 같은 값을 읽는다. 키를 바꿀 때는 정본만 고치고 `docker compose up -d` 를 한다. 백업 사본은 LUN 의 `/mnt/iscsi/backup/secrets/` 에 둔다. 개발 PC 는 운영 키를 복사하지 말고 자기 `.env` 를 따로 쓴다.

| 변수 | 용도 |
|---|---|
| `PV_DATABASE_URL` · `LOCAL_DB_URL` · `DB_URL` | pv DB 접속 (컨테이너용·호스트용) |
| `PREFECT_API_URL` | Prefect 서버 |
| `NAMBU_API_KEY` | 공공데이터포털 (남부발전·기상) |
| `NAMDONG_WIND_KEY` · `KOWEPO_API_KEY` · `KOMIPO_API_KEY` · `NAMBU_PWRGENTRAN_KEY` | 발전사별 API 키 |
| `SLACK_WEBHOOK_URL` | 실패 알림 |
| `SMP_LEGACY_DB_URL` | SMP 개인 DB 백업 (없으면 건너뜀) |

### 더 읽을 문서

- [ARCHITECTURE](docs/ARCHITECTURE.md): 수집·적재 흐름 상세
- [iSCSI·Docker 복구 런북](docs/ISCSI_DOCKER_RECOVERY.md): 디스크·DB 장애 대응
- [ADR](docs/adr/): 굵직한 설계 결정 기록
