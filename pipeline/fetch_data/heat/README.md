# KDH 시간대별 생산실적

별도 브랜치 `feat/kdh-production`에서 기존 HeatMap 수집기를 이관한다.
Prefect 일정은 **매일 13:00, Asia/Seoul**이다. Slack 허용·거부 절차 없이 실행한다.
서버에서 새 이미지를 빌드하고 배포를 등록해야 일정이 활성화된다.

| 구분 | 위치 |
| --- | --- |
| 수집·코드 변환 | `pipeline/fetch_data/heat/collector.py` |
| 최초 이관·DB 적재 | `pipeline/fetch_data/heat/pipeline.py` |
| 실행 Flow | `pipeline/prefect_flows/heat_flow.py` |
| 일정 정본 | `pipeline/prefect_flows/deploy.py`의 `daily-kdh-production` |
| 누적 CSV/XLSX·코드북 | `data/kdh/` |
| 누적 상태·DB 재전송 큐 | `data/kdh/state/production.sqlite3` |
| 운영 DB 테이블 | `public.kdh_production` (기본 연결: 기존 pv DB) |
| 연구 조회 뷰 | `research.kdh_production` (별도 SQL 적용 후) |

코드만 Git으로 관리한다. `data/`와 `.env`는 기존 `.gitignore`에 따라 제외된다.
데이터는 파일 복사로 서버에 옮기며, API 키는 서버의 기존 `.env`에 넣는다.
`slack_gate.py`, Slack 토큰, 승인 이력, 기존 LaunchAgent는 새 수집기에 사용하지 않는다.

## 1. 기존 데이터 최초 이관

저장소 루트에서 실행한다. 이 명령은 API를 호출하지 않는다.

```bash
uv sync --frozen
uv run python -m pipeline.fetch_data.heat.pipeline \
  --import-from /Users/icy71/GitHub/LAB/HeatMap/data/DATA_API/KDH_data \
  --files-only
```

원본 CSV/XLSX와 요약을 `data/kdh`에 복사하고 지사별 CSV를 SQLite에 적재한다.
2026-12-16 확인본은 **19개 지사, 90,204행, 2026-12-02~12-16**, 실적 키 중복 0건이다.
새 PostgreSQL에 아직 보내지 않은 날짜는 큐에 남는다. 최초 15일치가 대기하는 것이 정상이다.
대상에 내용이 다른 파일이 이미 있으면 덮어쓰지 않고 중단한다.

SQLite에 이미 누적한 이후에는 이관을 반복하지 않는다. DB 재전송은 `--sync-only`를 쓴다.

## 2. API 키·DB 연결

서버의 기존 `.env`에 `SAFETYDATA_API_KEY`를 추가한다.
기존 수집기 `.env`에서는 **이 키 하나만** 가져온다. Slack 토큰은 필요하지 않다.
DB 연결은 공통 `resolve_db_url()`을 사용한다 (`DB_URL`, `PV_DATABASE_URL` 등).
Mac에서 직접 접속할 때는 서버의 접근 가능한 주소·포트를 사용한다.

이관된 데이터를 서버의 기존 영속 볼륨 아래로 복사한다.

```text
Mac:   <이 브랜치 체크아웃>/data/kdh/
서버:  /mnt/nvme/Energy-Data-pipeline/data/kdh/
```

`state/production.sqlite3`도 함께 옮긴다. 수집 중에는 복사하지 않는다.

## 3. 포크에서 실행할 이미지

기존 Actions는 원본 조직의 GHCR 주소로 업로드하도록 고정돼 있다.
포크의 브랜치를 만들거나 푸시하는 것만으로 운영 수집기는 바뀌지 않는다.
이 변경은 `PIPELINE_IMAGE`로 실행 이미지를 선택할 수 있게 한다.
먼저 서버의 이 브랜치 체크아웃에서 로컬 이미지를 만들 수 있다.

```bash
docker build -t kdh-pipeline:heat -f ops/docker/Dockerfile .
```

서버의 운영 `.env`에 아래를 추가한다. 이미지를 빌드한 동일 Docker 호스트에서 실행한다.

```dotenv
PIPELINE_IMAGE=kdh-pipeline:heat
```

운영 compose는 저장소의 수정된 `ops/docker/docker-compose.yml`로 갱신한다.
운영 compose 폴더에서 다음을 실행한다. 기존 DB·Prefect가 실행 중이어야 한다.

```bash
# 이관된 SQLite 대기 자료를 DB에 먼저 적재한다. API 호출 없음.
docker compose run --rm pv-deployer \
  python -m pipeline.fetch_data.heat.pipeline --sync-only

# 연구 조회 뷰 생성. 기존 research_ro 역할이 있는 pv DB에서 실행.
docker exec -i pv-data-postgres psql -U pv -d pv \
  < /path/to/checkout/ops/sql/research/kdh_production.sql

# 새 이미지·API 키로 기존 일정들과 13시 KDH 일정을 다시 등록한다.
docker compose up -d --force-recreate pv-deployer
```

## 4. 전환 확인

Prefect에서 `Daily KDH Production Flow/daily-kdh-production`을 수동 1회 실행한다.
수집·파일 갱신·DB 적재가 완료되고 일정이 `0 13 * * *`, `Asia/Seoul`인지 확인한다.
새 배포의 첫 수집을 확인한 다음 Mac의 기존 승인 서비스를 비활성화한다.

```bash
launchctl disable "gui/$(id -u)/kr.heatmap.kdh-approval"
launchctl bootout "gui/$(id -u)/kr.heatmap.kdh-approval"
```

기존 원본과 설정은 보관한다. 원복하려면 `launchctl enable` 후 기존 설치 스크립트를 실행한다.
새 일정도 Prefect에서 일시 중지한다.

## 데이터 해석·복구

- 실적 키: 지사ID·열공급시설·열원시설·생산항목·실적일자·실적시간.
- 같은 키는 수정일시가 더 최신인 경우만 갱신한다. 0·음수도 보존한다.
- 생산항목은 열·전기·냉수생산이며, 기존 `research.heat_demand`와 별도 자료다.
- 시간 코드 1~24, 원천 생성·수정일시 문자열을 보존한다. 24시를 임의로 변환하지 않는다.
- 생산량 단위는 이 이관 작업에서 검증하지 못했다. 항목 간 합산·단위 환산을 하지 않는다.
- 재전송 큐는 DB 커밋 후 삭제한다. 실패하면 다음 실행에서 대기 날짜를 다시 보낸다.
- 다른 DB로 복구할 때는 `--sync-only --full-sync`로 모든 누적 날짜를 재전송한다.
- API 원본 JSON은 저장하지 않는다. 연도별·지사별 누적 CSV와 설비별 시트 XLSX를 유지한다.
- 새 서버의 API 이용승인·접속 IP는 실제 호출로 확인해야 한다.

검증 명령: `uv run pytest pipeline/tests/test_heat_pipeline.py`.
DB 관련 단위 검증은 모의 연결이며, 실제 PostgreSQL 적재 검증을 대신하지 않는다.
