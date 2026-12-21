# 신규 DB 초기 구축 및 검증

2026-12-20에 운영 DB와 분리해 스키마 구축을 마쳤다. 12월 21일 Prefect 수집기를 DB1 직접 쓰기로 전환했다. [LibreChat·MCP](06-mcp.md), [제주 브릿지](07-bridge.md), [EnergyHub와 EV](../ops/sql/next/hub.md)는 DB1과 DB2를 사용한다. 기존 세 DB는 보존한다. 학습 서버 연결은 보류 중이다.

| DB | 컨테이너 | 기본 테이블 | 현재 접속 범위 |
|---|---|---|---|
| [energy_timeseries](../ops/sql/next/timeseries.sql) | timeseries-db | catalog 13개, 기본 시계열 15개와 충전 상태 1개 | 127.0.0.1 포트 5438 |
| [energy_gis](../ops/sql/next/gis.sql) | gis-db | map 5개, power_grid 3개, facility 5개, restricted 2개 | 전용 Docker 네트워크 내부 |
| [energy_document](../ops/sql/next/document.sql) | document-db | source 4개, document 3개, image 4개 | 127.0.0.1 포트 5439 |

기본 테이블 수에는 확장 기능의 시스템 테이블과 외부 테이블을 포함하지 않는다. 세 DB 모두 PostgreSQL 16, Asia/Seoul을 사용한다. 실제 데이터 디렉터리는 각각 `/mnt/iscsi/postgres/<컨테이너 이름>`이다. DB1의 유가 CSV와 기상 예보 NAS 경로는 읽기 전용이다.

## 시작과 검증

저장소 루트에서 Docker 접근 권한이 있는 배포 사용자로 실행한다. iSCSI와 예보 NAS가 먼저 마운트돼 있어야 한다.

```bash
python3 ops/sql/next/bootstrap.py
```

[실행 스크립트](../ops/sql/next/bootstrap.py)는 [전용 Compose](../ops/docker/compose.db-next.yml) 프로젝트 `energy-db-next`만 기동한다. 신규 DB 비밀번호는 배포 환경과 분리해 `~/energy-pipeline/db-next/.env`에 보관한다. 권한은 0600이며 최초 생성 후 별도 보안 백업이 필요하다. 계정 키는 `DB1_RESEARCH_RO_PASSWORD`와 같은 형식이다. 소유 역할은 NOLOGIN이며 DDL은 관리자 세션에서 SET ROLE로 수행한다.

초기 DDL은 DB별 한 트랜잭션으로 적용한다. 중단 시 같은 명령을 다시 실행한다. 이미 만든 소유 역할과 FDW 서버는 건너뛴다. 재실행은 기존 DDL 변경을 배포하지 않는다. 이후 변경은 별도 마이그레이션으로 적용한다. DB 컨테이너는 현재 서버 재부팅 시 자동 기동 등록을 하지 않았다.

검증은 [DB1](../ops/sql/next/verify_timeseries.sql), [DB2](../ops/sql/next/verify_gis.sql), [DB3](../ops/sql/next/verify_document.sql)에서 역할별 조회와 제약 위반을 시험하고 롤백한다. 초기 데이터는 지역 4개와 라이선스 규칙 11개다. 2026-12-20에 전체 로그인 역할 17개의 TCP 인증, 재실행, 기존 컨테이너 시작 시각 불변을 확인했다.

신규 세 컨테이너만 중지할 때는 아래 명령을 사용한다. iSCSI 데이터는 유지된다.

```bash
docker compose -p energy-db-next --env-file ~/energy-pipeline/db-next/.env -f ops/docker/compose.db-next.yml stop
```

## 설계 적용 사항

- DB1은 `catalog.site`에 운영사와 발전원을 둔다. 원천 이름은 호기에 보존하고 `research.unit`에서 표시 이름을 계산한다. 용량 기간은 양끝 포함이며 시작 미상은 `-infinity`, 현재는 종료일 NULL이다. 품질은 `daterange`로 표현한다. hourly와 all의 무효 구간은 시간별 조회에서, daily의 무효 구간은 일·월 집계에서 제외한다.
- 시계열 테이블은 KST 구간 시작과 5분, 15분, 1시간 경계를 검사한다. 외부 예보 함수는 기존 UTC 반환 규약을 유지한다. 제주 시간 수요는 수집기의 `demand_mw`를 따르고, 열수요는 원천 단위 확인 전까지 합산하지 않는다.
- DB1의 연구용 뷰 28개 중 공간 뷰 4개는 [from_gis](../ops/sql/next/from_gis.sql)를 통해 좌표 또는 WKT를 읽는다. DB2는 [from_timeseries](../ops/sql/next/from_timeseries.sql)에서 발전소와 호기만 읽는다. FDW 계정에는 restricted 권한이 없다. DB2 대조 계정은 설비 번호와 발전소 번호에 더해 DB3 대조에 필요한 시군구 코드만 읽는다.
- DB3에는 FDW가 없다. `document.usage`와 `image.usage`는 규칙을 계산하는 뷰다. 실제 학습 코드는 학습 가능 여부와 함께 연구 한정, 사진 제외 조건도 확인해야 한다. 읽기 계정은 원본 테이블도 조회할 수 있다. pgvector 확장은 설치했고 임베딩 테이블은 모델 결정 후 생성한다.

## 초기 설계와 실측 차이

1. [발전소 묶음표](021-site-grouping.md)를 검토하고 1635와 1633의 수집기 키는 모두 1633으로 연결한다. 남동 비태양광과 풍력은 한 시간 앞당긴다. 남부 태양광은 [대상과 기간](02-db1-design.md#5-4-시간-규칙-모든-값-테이블-공통)을 대조한 결과 이미 보정돼 있어 추가 이동을 하지 않는다.
2. [인허가 키](03-db2-design.md)로 중복을 제외하고 0부터 시작하는 기존 facility_id를 보존한다. 허가 대장과 발전소 연결 키는 site_id다. 기존 번호를 명시해 적재할 때는 OVERRIDING SYSTEM VALUE를 쓰고, 자동 번호 발급 전 시퀀스를 기존 최대 번호 이후로 맞춘다. 원본에 행 번호가 없으면 원본 파일과의 대조가 필요하다.
3. 지도 원본의 좌표계를 확인해 4326으로 변환한 다음 적재한다. 선로 끝점은 컬럼 선언과 달리 실제 행의 SRID가 모두 4326이며 저장된 변전소 거리와 1m 이내로 일치한다. 제한 자료는 restricted 안에서만 다룬다.
4. 이관 후 참조 번호 대조, 백업·복원, 수집기 및 조회 결과 비교를 마친 뒤 전환한다. 일일 대조 일정, 외부 LAN 접근, TERRA 실험 모델 카탈로그는 현재 배치에 포함하지 않았다.

## 2026-12-20 이관 절차

아래는 전환 전 초도 복사용이다. 운영 중인 DB에서 다시 실행하지 않는다. [migrate.py](../ops/sql/next/migrate.py)는 옛 서버 세 곳에서 읽기 전용 세션으로 COPY 하고 새 서버의 세션 임시 테이블에서 검증한다. 원본 DB에 FDW 계정이나 임시 스키마를 만들지 않는다. 새 DB는 단계 또는 청크마다 커밋한다. 대량 작업은 같은 NAS 쓰기 대역폭을 공유하므로 순서대로 실행한다.

```bash
python3 ops/sql/next/migrate.py units
python3 ops/sql/next/migrate.py generation_1h demand_5min generation_mix_5min
python3 ops/sql/next/migrate.py jeju_supply_demand_5min jeju_demand_1h jeju_generation_mix_1h
python3 ops/sql/next/migrate.py smp_1h smp_jeju_realtime_15min smp_weighted_avg heat_demand_1h
python3 ops/sql/next/migrate.py weather_asos_1h weather_aws_1d
python3 ops/sql/next/migrate.py verify_series
python3 ops/sql/next/migrate.py base ev grid capacity_location road capacity
python3 ops/sql/next/migrate.py permits
python3 ops/sql/next/migrate.py land_cover
python3 ops/sql/next/migrate.py verify
docker exec -i document-db psql -XqAt -v ON_ERROR_STOP=1 -U postgres -d energy_document < ops/sql/next/register_71348.sql
bash ops/scripts/setup_seaweedfs.sh
uv run --script ops/sql/next/load_aihub_71348.py
```

- DB1과 인허가는 이미 채워진 테이블에 초도 복사를 거부한다. 실패하면 마지막 실패 단계부터 호출한다. ASOS가 AWS보다 먼저다. GIS의 capacity와 land_cover는 50만 ID씩 처리하며 `land_cover:500000`처럼 시작 ID를 줄 수 있다. 중단된 범위를 포함해서 재개한다. 기존 행과 값이 다르면 중단한다.
- 남동 비태양광은 풍력 포함 1시간을 뺀다. 남부 5계열은 [10월 21일 조치](../ops/sql/migrations/applied/p9_fix_backfill_shift.sql)로 이미 backfill-fixed로 바뀌었고 현재 API와 발전량 가중 평균 시각이 일치한다. 135,408행은 그대로 둔다. 1634의 2021년 이후 무효 구간은 원시값을 보존하고 연구 뷰에서 제외한다. 일 합계만 유효한 기간은 일·월 집계에 포함한다. 전국 수요의 시간 평균은 5분 관측값 12개가 모두 있어야 한다.
- GIS는 2018 경계에 대응하는 코드와 2026년 신규 행정구역을 구분한다. RE:Cloud 11개 시 합계는 특정 일반구에 배분하지 않는다. 원본에 남겨 둔다. 인허가의 시군구·발전소 연결은 검증 후 채운다. 20261201 자료의 source_row는 원본 엑셀의 행 번호를 유추하지 않고 facilities_members.csv의 헤더 제외 레코드 순서(1부터)를 쓴다. 미배정 -1은 제외한다. 명백한 위경도 전도는 두 축을 교환하고 확인 불가 좌표와 비숫자 용량은 NULL로 둔다.
- DB3는 [NAS의 SeaweedFS 객체](041-db3-image-schema.md#5-2-경로-규약)을 가리킨다. 71348 검증 SAR만 대상이다. 원본 전체 수집은 아래 NAS 작업에서 진행하며 외부 학습 서버 접근은 별도 작업이다.

### 운영 전환 조건

1. 현재 수집기와 새 결과를 같은 기간·키로 대조한다. 적재 중 바뀐 값, 지연 도착과 정정분, 제주 시간별 CSV를 포함해 최종 동기화한다. verify_series는 각 테이블의 복사 시점까지 대조하고 이후 신규 행은 점검 범위에서 제외한다. 복원 시험까지 마치기 전 운영 데이터를 제거하지 않는다.
2. 새 코드가 포함된 이미지에서만 배포 등록 환경에 `ENERGY_DB1=1`, `TIMESERIES_DB_URL`을 함께 지정한다. DB 호스트는 timeseries-db, DB명은 energy_timeseries, 역할은 timeseries_writer다. 비밀번호는 별도 비밀 저장소에서 해당 계정 하나만 전달한다. Prefect 자체 메타데이터 DB는 유지한다. 플래그가 없으면 기존 네트워크와 DB를 사용한다. 새 호기는 미리 catalog에 등록하며 동서 설비의 좌표·용량 갱신은 수동 검토 대상이다.
3. MCP, PgBouncer, EnergyHub 백엔드와 지도 타일, 외부 브리지의 읽기 경로를 각각 검증한다. 디지털 트윈 전용 제주 계통 상태·요약 테이블은 이관하지 않는다. DB1·2를 공유하는 다른 소비자까지 중단하지 않는다.
4. 전환 후 옛 DB는 읽기 전용으로 관찰한다. 되돌릴 때는 새 쓰기를 멈추고 변경분을 대조한 후 기존 접속과 이미지로 복귀한다.

### 확인 기록

- 2026-12-20에 발전량 7,976,753행을 이관했다. 원본에 동일한 호기·시각 변환을 적용한 후 출처 5종의 건수, numeric 합계, 전체 행 해시 합계를 대조했다. 모두 일치했다.
- 시군구 매핑 중 수동 지정한 일반구 32개의 이름과 코드가 [행정안전부 2026-07-01 법정동 코드](https://www.mois.go.kr/frt/bbs/type001/commonSelectBoardArticle.do?bbsId=BBSMSTR_000000000052&nttId=127039)의 jscode20260701.zip과 일치했다. 2018년 경계의 분할이나 통합은 별도 처리 대상이다.
- 2026-12-20 자동 GIS 검증은 RE:Cloud 원천 행 수의 4배를 계산하는 식에서 임시 테이블 참조가 남아 중단됐다. 12월 21일 배수를 원천 건수 조회 밖에서 계산하도록 고치고 `python3 ops/sql/next/migrate.py verify`로 재검증했다. 13개 대상 모두 계획된 제외 건수를 반영한 후 일치했다.

- DB1 12개 테이블 총 16,960,795행이 복사 시점까지 원천과 동일했다. 집계 전에 DB1과 동일한 열 순서, 시각과 키로 변환해 건수와 행 해시 합계를 비교했다. 5분 수요의 기준 시각은 12월 20일 19시 55분, 발전원별 출력은 20시, 제주 수급은 19시 50분이다. 제주 시간별 수요는 2026-06-30, 발전원별 거래량은 2024-12-31까지다. NAS의 demand, gen CSV도 동일하다. ASOS 시계열은 2026-12-12, AWS는 2026-06-15까지다.
- DB2 인허가는 264,122건, 좌표 보유 243,430건, 출처 연결 390,896건이다. 위경도 전도 4,999건을 변환했다. 시설 190914의 좌표와 읽을 수 없는 용량 값 8건은 비웠다. 배전망 여유용량은 3,611,724건이다. 토지피복 13,843,551건, 변전소 1,185건이 이관됐다.
- DB1에서 공간 FDW로 인허가 264,122건, DB2에서 시계열 FDW로 호기 141기와 발전소 66곳을 확인했다. DB3에 검증용 SAR 134장의 해시와 박스 라벨 156건을 적재하고 반복 실행 후 건수가 유지되는 것을 확인했다.

## Prefect 운영 전환 (2026-12-21)

기존 20개 배포의 ID, 실행 인자, Cron 및 시간대를 보존했다. 수요·발전원 구성·제주 수급과 발전량·SMP·ASOS가 DB1을 사용한다. 제주 실시간 원본과 유가 등 CSV 수집 경로는 유지한다. 제주 시간별 수요와 발전원 거래량은 CSV 저장 후 DB1에도 적재한다. 수요·기상 결합은 DB1의 `research.demand_weather_1h` 뷰를 쓴다. AWS 일별 자료는 이관된 과거 자료다. [전국 AWS 시간자료](022-weather-nationwide.md)는 별도 배포에서 직접 수집한다. [GK2A 지점 일사량](042-gk2a-solar-raster.md)은 Prefect `gk2a-solar-hourly` 배포에서 매시 45분에 태양광 42곳을 대상으로 수집한다. [KDH 생산실적](../pipeline/fetch_data/heat/README.md)은 별도 `daily-kdh-production` 배포에서 매일 13시에 DB1에 적재하도록 구성했다. 2026-12-21 인증키 등록 및 정기 실행 활성화를 확인했다.

- 기존 동기화 2개를 중지하고 예약 및 진행 중 실행이 없는지 확인했다. 전환 직전 12개 테이블을 다시 동기화했다. 00시 48분에 실패한 동기화의 누락분도 반영했다. 00시 55분 첫 운영 실행에서 DB1 발전원별 출력은 00시 50분까지, 기존 demand는 00시 45분까지였다.
- 배포 호스트의 `~/energy-pipeline/.env`에서 아래 네 값을 관리한다. [Compose](../ops/docker/docker-compose.yml)가 배포 컨테이너에만 짧은 변수명으로 전달한다. 워커는 Prefect API와 Docker 소켓을 사용한다. 워커나 배포 등록기가 기존 pv-db 기동을 기다리지 않는다.
- DB1 비밀번호는 `~/energy-pipeline/db-next/writer.pgpass` 파일에서만 읽는다. 파일 권한은 0600이고 작업 컨테이너에서 `/run/secrets/db1.pgpass`에 읽기 전용으로 연결한다. 전환용 [설정 생성기](../ops/sql/next/sync_config.py)는 비밀번호 교체 시 이 파일과 기존 동기화 파일을 갱신한다.

```dotenv
PREFECT_COLLECTOR_IMAGE=energy-data-pipeline:db1-20261221
PREFECT_COLLECTOR_ENERGY_DB1=1
PREFECT_COLLECTOR_TIMESERIES_DB_URL=postgresql://timeseries_writer@timeseries-db:5432/energy_timeseries
PREFECT_COLLECTOR_DB1_PGPASS_FILE=/home/dlwhdtmd/energy-pipeline/db-next/writer.pgpass
```

[운영 이미지](../ops/docker/Dockerfile.db1-collectors)는 기존 설치 이미지에 수집 모듈과 설정을 반영한다. 운영 태그를 덮어쓰지 않도록 새 태그로 빌드한다. 배포 등록 전 현재 배포와 저장소의 배포 목록 차이도 확인한다. 이번 전환에서는 미등록 알림 배포를 추가하지 않았다.

```bash
git ls-files -co --exclude-standard -z -- 'pipeline/fetch_data/*.py' 'pipeline/fetch_data/config/*' 'pipeline/prefect_flows/*.py' 'ops/docker/Dockerfile.db1-collectors' |
  tar -cf - --null -T - |
  docker build --network=none --pull=false -t energy-data-pipeline:db1-candidate -f ops/docker/Dockerfile.db1-collectors -
```

[사용자 서비스](../ops/systemd/energy-db-next.service)는 NAS 마운트와 PG_VERSION을 확인한 뒤 기존 DB1·DB2, Prefect 메타데이터 DB, 서버, 워커 순으로 기동한다. 배포를 재등록하지 않는다. `systemctl --user status energy-db-next`로 점검한다. 시스템 범위의 기존 energy-data-pipeline.service는 비활성화 상태이며 이전 경로를 참조한다.

### 운영 검증 결과

- 전환 시각을 기준으로 시계열 12개 총 16,960,966행을 대조했다. 원천에 키와 시간 변환을 적용하고 각 테이블의 행 수와 행 해시 합계를 비교했다. 12개 모두 일치했다. DB1에만 새로 발생한 자료는 이 비교에서 제외했다.
- 01시 예약 실행에서 전국 수요, 발전원별 출력, 제주 실시간 수집과 제주 DB 동기화가 모두 성공했다. DB1의 세 테이블은 00시 55분까지 갱신됐고 구 demand는 각각 00시 45분, 00시 45분, 00시 40분까지였다.
- 기존 pv와 전환 후 demand의 격리 복원이 성공했다. EnergyHub 전체 백업과 복원은 `energy-cutover-archive-energy_hub` 사용자 서비스 및 `energy_hub.log`의 restored 기록을 확인한다. 임시 덤프 파일은 복구에 사용하지 않는다.
- DB1과 DB2의 권한 및 제약 검증을 롤백으로 마쳤다. 격리한 PostgreSQL 16에서 실제 쓰기 검사를 포함한 파이프라인 테스트 294개가 통과했다. 운영 DB1에서는 읽기 역할별로 발전소 좌표 66개와 지도 호기 141개를 검증했다.
- EnergyHub 교체 중 약 25초간 502 응답이 발생했다. 교체 후 8088의 수요 시각과 8091의 제주 수급 시각이 DB1과 일치했다. EV는 00시 57분과 01시 02분 두 정기 실행의 DB1 상태 갱신 및 충전기별 최대 20건을 확인했다.

### 복구와 폐기

기존 pv, demand, energy_hub에서 01시 01분 이후 새 연결의 기본값을 읽기 전용으로 설정하고 재접속해 확인했다. 이전 세션이나 명시적 설정까지 차단하는 권한 변경은 아니다. 원복이 필요하면 기존 서버 각각의 postgres 관리 DB에서 `ALTER DATABASE pv RESET default_transaction_read_only`를 실행한다. 나머지 서버에서는 pv 대신 demand, energy_hub를 쓴다. 새 세션에서 상태를 확인한 뒤 쓰기를 재개한다.

전환 설정과 백업은 호스트의 권한 0700 디렉터리 `~/energy-pipeline/db-next/cutover-20261221004250/`에 있다. 접근 정보가 포함된 파일은 Git에 추가하지 않는다. 전체 덤프와 역할 파일의 체크섬을 확인하고 격리된 동일 버전 서버로 복원한다. demand의 전환 후 백업은 `final/`에 있다. 백업 뒤 변경된 데이터는 덤프만으로 복구할 수 없다.

장애 시 쓰기 배포를 먼저 중지하고 진행 중인 실행 종료를 확인한다. DB1·2에서만 발생한 변경분을 별도 보존하고 구 스키마의 시간·호기·지역 변환을 역으로 대조한다. 기존 이미지와 배포 설정은 `prefect.json`을 참고한다. Prefect 2 갱신 시 schedules를 명시하고 실제 다음 실행 시각을 검증한다. 메타데이터 DB와 NAS 원본은 삭제 대상에서 제외한다. 기존 DB 폐기는 전체 복원, 외부 사용자와 정기 작업의 의존성 확인 및 전환 후 변경분 보존을 마친 뒤 판단한다.

### 전환 전 동기화 기록

[DB1 동기화](../pipeline/prefect_flows/db1_sync.py) 두 배포는 현재 중지 상태다. 직접 수집 중에는 다시 활성화하지 않는다.

| 배포 | KST | 범위 |
|---|---|---|
| db1-sync-realtime | 매시 03분부터 5분 간격 | 전국 수요, 발전원 구성, 제주 수급 |
| db1-sync-daily | 매일 11시 35분 | 발전량, ASOS, AWS, SMP 3종, 열수요, 제주 시간별 수요와 발전원 거래량 |

같은 종류의 동시 실행을 막고, 테이블별로 커밋한다. 최근 정정분을 다시 읽고 변경된 행만 덮어쓴다. 삭제와 재조회 범위 밖의 과거 정정은 자동으로 반영하지 않는다. 장기 중단 후 또는 전환 직전에는 verify_series로 전체를 대조한다. DB1 직접 수집으로 전환할 때는 **두 동기화 배포를 먼저 일시 중지하고 실행 종료를 확인**한다. 운영 접속을 유지한 채 동기화만 중지하려면 같은 두 배포만 일시 중지한다.

구 DB로 복귀한 뒤 동기화를 복구할 때만 아래 명령을 쓴다. 마운트하는 파일을 교체한 후에는 새 작업 컨테이너부터 설정이 적용된다.

```bash
.venv/bin/python ops/sql/next/sync_config.py
tar -cf - ops/docker/Dockerfile.db1-sync pipeline/prefect_flows/db1_sync.py ops/sql/next/migrate.py pipeline/fetch_data/config/station_list.csv | docker build --network=none -t energy-data-pipeline:db1-sync-20261220 -f ops/docker/Dockerfile.db1-sync -
docker run --rm --network pv-pipeline-network -e PREFECT_API_URL=http://energy-prefect-server:4200/api --entrypoint python energy-data-pipeline:db1-sync-20261220 -m pipeline.prefect_flows.db1_sync energy-data-pipeline:db1-sync-20261220 "$HOME/energy-pipeline/db-next/sync.json"
```

### ASOS 기상 수집

12월 20일 운영 키의 12월 19일 서울 관측 조회가 401 DEADLINE_HAS_EXPIRED_ERROR를 반환했다. 운영 DB의 마지막 날짜는 12월 12일이다. daily-weather-collection은 09시 일정을 유지하며 복구 로직을 DB1 운영 이미지에 포함했다. 기상청 활용기간을 연장하면 다음 실행에서 마지막 날짜 다음 날부터 한 번에 최대 31일을 수집한다. 날짜를 명시하면 해당 날짜만 처리한다. 401·403은 지점별 재시도를 중단한다. 정식 이미지를 갱신하지 않고 기존 배포 스크립트로 전체를 재등록하면 이 수정이 덮어써질 수 있다.

## AI Hub 71348 NAS 수집

[다운로드](../ops/scripts/download_aihub_71348.py)와 [이름 대조](../ops/scripts/verify_aihub_71348.py)를 분리한다. 기존 Validation ZIP 11개를 보존하고 Training 15개, Validation 4개, Other 1개를 추가 수집한다. 원본과 작업 파일은 NAS 전용이다. 개별 ZIP은 CRC를 통과한 뒤에만 확정하고 SHA-256과 항목 수를 NAS의 manifest.json에 기록한다. 재시작 시 이미 확정한 파일은 크기를 확인해 건너뛴다. 전송 방식은 `asyncio`와 `aiohttp`를 사용한다. 최대 2개 ZIP을 동시에 받고, NAS 쓰기와 tar 처리는 작업 스레드에서 수행한다. 전송이 끝난 파일은 전송 슬롯을 반환하고 별도 검증을 기다린다. NAS 부하와 manifest 동시 쓰기를 피하려고 CRC·SHA-256 검사와 결과 기록은 한 번에 한 파일씩 처리한다.

- `.partial/<fileSn>.zip`은 전송 중이다. 중간 재개를 지원하지 않아 실패한 파일만 처음부터 다시 받는다. 각 파일은 최대 4번 시도하고 재시도 대기 중에는 전송 슬롯을 사용하지 않는다.
- `.partial/<fileSn>.ready`는 모든 조각의 연속성을 확인한 ZIP이다. 재시작하면 다운로드를 건너뛰고 검증부터 진행한다. 검사 실패 시 확정 경로에 게시하지 않는다. 최종 경로에 이미 있는 파일은 덮어쓰지 않는다.

- 사용자 서비스 aihub-71348-download와 aihub-71348-verify는 이번 이관의 일회성 작업이다. 서비스 로그는 `journalctl --user -u aihub-71348-download -u aihub-71348-verify`에서 확인한다.
- 다운로드가 끝나면 31개 ZIP 목록과 이미지·라벨·메타데이터 이름을 대조하고 SHA-256을 재검사한다. 25cm 학습 영상 중 2건의 첫 글자 S와 s가 달라 대소문자를 통일해 비교한다. 같은 역할 안에서 통일 후 중복되는 이름은 오류 처리한다.
- 실제 다운로드와 DB3 적재는 별개다. 2026-12-21 04시 05분 전체 다운로드가 완료됐고 31개 ZIP의 이름과 해시를 대조했다. DB3 등록 초기 자료는 검증용 SAR 134장과 박스 156개였다. 대량 영상의 학습 사용은 이용 조건 확인 전 비활성 상태를 유지한다.

## SeaweedFS 이미지 저장소

2026-12-20에 단일 노드 [SeaweedFS 4.58](https://github.com/seaweedfs/seaweedfs/releases/tag/4.58)을 채택했다. ZIP 수집은 기존 작업이 계속 맡는다. 검증용 SAR 134장으로 초기 발행을 마쳤고 2026-12-21에는 71348 전체 영상을 발행하는 작업을 시작했다.

1. Linux amd64 배포 계정으로 `bash ops/scripts/setup_seaweedfs.sh`를 실행한다. iSCSI 마운트와 바이너리 해시를 확인하고 사용자 systemd 서비스와 소켓을 등록한다. 로그인 전 기동하려면 `loginctl show-user "$USER" -p Linger`가 yes여야 한다.
2. `systemctl --user status energy-seaweedfs energy-images.socket`으로 확인한다. S3는 `http://127.0.0.1:9000`에서 경로 방식, 리전 `us-east-1`로 접근한다. 다른 서비스는 별도 네트워크 네임스페이스에 둔다. `~/.config/energy-seaweedfs/s3.json`은 0600으로 보호한다. 적재용 ingest와 검증용 reader의 키는 분리하며 설정 파일 전체를 학습 서버에 전달하지 않는다.
3. 출처 등록 후 `uv run --script ops/sql/next/load_aihub_71348.py`를 실행한다. 기존 객체는 다시 읽어 검증하고 누락된 객체만 생성한다. 오류가 나면 DB3 전환을 보류한다. 같은 키의 내용이 다르면 원본 ZIP과 객체 해시를 조사한다. 원인을 확인한 후 재실행한다.
4. 중지할 때는 `systemctl --user stop energy-images.socket energy-images.service energy-seaweedfs.service`를 쓴다. 다시 시작할 때는 `systemctl --user start energy-seaweedfs.service energy-images.socket`을 쓴다. 최초 기동 시 NAS 부하에 따라 준비에 1분 이상 걸릴 수 있다.
5. 원본 ZIP과 `.seaweedfs`는 DB1~3과 같은 LUN을 사용한다. 30 GiB 여유분을 유지한다. 31개 ZIP의 영상 압축 해제 예상 합계는 93.81 GiB이며 시작 당시 196 GiB 이상 여유가 있었다. 같은 LUN에 둔 ZIP은 디스크 장애에 대비한 독립 백업이 아니다. 복구 시 인덱스, 키 파일과 볼륨을 포함한 `.seaweedfs` 전체와 별도 보관한 S3 계정 설정이 필요하다.

12월 20일 검증 결과는 재기동 후 TIFF 134장 SHA-256 일치, 재적재 시 새 객체 0개, DB3의 서로 다른 키 134개와 박스 156개다. 익명 GET과 reader PUT은 모두 HTTP 403이었다. 이용 조건 확인 전 학습·검색 허용 건수는 0건이다.

### 전체 이미지 및 메타데이터 적재 (2026-12-21)

- [전체 적재기](../ops/sql/next/load_aihub_71348.py)는 기존 이름 대조 함수를 재사용한다. `--check`로 원본 이미지와 라벨·메타의 이름, 해상도, 촬영 연도·제공처, 라벨 좌표 형식을 확인했다. 영상 64,202장, 라벨 304,102개다. Other 참고자료는 원본 ZIP으로 보존한다.
- [키 변경 SQL](../ops/sql/next/image_source_keys.sql)을 적용했다. 내용이 동일해도 서로 다른 원본 이름과 라벨을 저장할 수 있도록 영상의 SHA-256을 일반 인덱스로 바꾸었다. 객체 경로와 촬영 묶음 내 원본 이름 각각의 UNIQUE 제약은 유지한다. 기존 사진 ID와 라벨은 보존했다.
- 원본 ZIP을 NAS에서 메모리로 읽어 TIFF를 S3에 12개 병렬 업로드하고 원본 SHA-256과 읽기 결과를 대조한다. 128장 단위로 DB3에 묶음, 이미지, 원본 라벨 및 세 ZIP의 항목 경로를 같은 트랜잭션에서 저장한다. 다음 묶음 업로드 중 이전 묶음 DB 등록을 진행한다. 원본의 24개 동일 해시 쌍은 독립된 파일명과 라벨 기록으로 남긴다.
- 완료한 트랜잭션의 원본 ZIP 항목 경로·CRC·크기 및 S3 객체 크기가 일치하면 재실행할 때 이미 검증된 해시를 재사용한다. 객체만 먼저 생성된 건은 다시 읽어 해시 확인 후 등록한다. 동일 원본 이름의 값·라벨 충돌은 오류로 중단한다.
- 배포한 [사용자 서비스](../ops/systemd/aihub-71348-ingest.service)를 `systemctl --user start aihub-71348-ingest.service`로 실행한다. `journalctl --user -fu aihub-71348-ingest.service`에서 DB3 커밋 기준 진행률을 확인한다. `source.collection_run`에 실행과 처리 건수를 기록하고 마지막에 SeaweedFS 키 집합 및 DB3 원본 라벨 건수를 대조한다.
- 71348의 이용 조건은 기존 규칙을 유지한다. 좌표가 없는 영상은 임의로 지오코딩하지 않고 원본 주소, 시군구 코드와 설비 정보를 JSON 메타데이터에 보존한다. 촬영 묶음의 날짜 정밀도는 연도다.

## AI Hub 514 산업시설 열화상 CCTV

2026-12-21 [AI Hub 514](https://www.aihub.or.kr/aihubdata/data/view.do?currMenu=115&dataSetSn=514&topMenu=100)의 [파일 목록](../ops/scripts/aihub_514.tsv) 42건을 대조했다. 원천 ZIP은 학습용 18개와 검증용 3개, 라벨 ZIP은 학습용 18개와 검증용 3개다. TL10은 추가 라벨 폴더에서 받는다. 목록에 표시된 원천 합계 약 1,927GB는 압축 상태 기준이다.

- [공통 수집기](../ops/scripts/download_aihub.py)는 원본 및 임시 파일을 `/mnt/nvme/weather-data/nas-weather/pv-images/aihub_514/`에 둔다. 상위 nas-weather는 CIFS NAS 마운트다. 로컬 장치는 거부한다. 기존 71348의 iSCSI 디렉터리와 manifest는 분리한다. 이 폴더는 기상 데이터와 같은 공유 공간이므로 용량과 접근 권한을 확인한다.
- [사용자 서비스](../ops/systemd/aihub-514-download.service)는 설치해 두었다. 처음 받은 응답은 HTTP 502와 계정 신청·승인 필요 안내였다. 종료 코드 77은 자동 재시도하지 않는다. [출처 등록 SQL](../ops/sql/next/register_514.sql)은 DB3에 blocked 상태를 최초 기록하며 이후 승인 상태를 덮어쓰지 않는다.
- AI Hub 계정 승인 확인 후 `systemctl --user start aihub-514-download.service`로 시작한다. `journalctl --user -fu aihub-514-download.service`에서 확인한다. 첫 라벨 한 개가 검증되면 최대 두 개씩 비동기 전송한다. 71348과 같이 ZIP CRC를 검사하고 SHA-256을 기록한다. 완료 시 데이터 폴더에서 `sha256sum -c SHA256SUMS.downloaded`로 42개를 확인한다.
- DB3 등록 상태와 실제 이용 조건은 별도로 갱신한다. 수집기가 학습·검색 권한을 켜거나 이미지를 SeaweedFS에 복제하지 않는다. [공개 명세](https://www.aihub.or.kr/aihubdata/data/view.do?aihubDataSe=ty&currMenu=&dataSetSn=514&topMenu=)의 facility_id는 설비 식별자다. DB2의 변전소 ID와 동일하다는 근거가 없다.

2026-12-21 `hourly-weather-live` 배포를 추가해 매시 15분 최신 ASOS·AWS·GK2A 정시 관측을 함께 수집한다. 기존 AWS 및 GK2A 과거 수집과 ASOS 일일 보완은 독립적으로 운영한다. ASOS 기존 일일 완료일은 `catalog.asos_daily_collection`에 기록하고 최신 관측을 별도로 적재한다.
