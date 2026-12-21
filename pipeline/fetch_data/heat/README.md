# KDH 시간대별 생산실적 (DB1)

PR #14의 SafetyData `DSSP-IF-20392` 조회 로직과 코드북을 사용한다. 원천 지사, 열공급시설, 열원시설, 생산항목 식별자를 보존하여 DB1에 적재한다.

- 스키마는 `ops/sql/next/kdh_production_1h.sql`에서 관리한다. 수집 계정은 마이그레이션 적용 이후 INSERT 및 최신 수정본 UPDATE를 수행한다.
- `catalog.kdh_branch`, `catalog.kdh_facility`, `timeseries.kdh_production_1h`의 FK를 사용하고 `research.kdh_production_1h`로 조회한다. 원천 실적일(date), 시간(smallint, 1~24), 생산량(numeric)을 보존한다. 생산항목별 단위와 시간창 의미가 확인되기 전에는 원천값을 변환하거나 합산하지 않는다.
- 원본 스냅샷은 기상 NAS의 `kdh/production/pending/`에 gzip JSON으로 저장한다. DB 커밋 후 `kdh/production/raw/YYYY/MM/`으로 이동한다. DB 실패 시 다음 실행에서 대기 스냅샷을 다시 적재한다. 인증키 및 DB 비밀번호는 실행 이미지에 포함하지 않는다.
- Prefect `Daily KDH Production Flow/daily-kdh-production`은 별도 이미지, DB1 네트워크, NAS 볼륨 및 읽기 전용 인증 파일을 사용한다. 정기 실행은 매일 한국시각 13시이고 일시 실패는 최대 2회 재시도한다. 인증키 파일 `~/energy-pipeline/db-next/safetydata-api-key`에 키가 있어야 일정을 활성화할 수 있다.
- `sync_only=true`는 NAS의 대기 KDH 스냅샷만 재적재한다. 예전 CSV/XLSX에 원천 시설 코드가 없는 경우 코드북의 중복 명칭을 임의로 역매핑할 수 없다. 과거 파일은 확인 후 별도로 이관한다.

검증 명령은 `.venv/bin/python -m pytest -q pipeline/tests/test_kdh_db1_collection.py`이다.
