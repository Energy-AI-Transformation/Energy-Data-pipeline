# EnergyHub와 EV 운영 전환

2026-12-21 KST에 적용한 구성이다. 활성 서비스는 예전 energy-hub-db에 연결하지 않는다. 운영 앱은 별도 배포본이므로 이 저장소에 변경분을 패치로 보관한다.

| 서비스 | 연결과 데이터 |
|---|---|
| FastAPI | DB2 energy_gis의 hub_app 역할로 hub_api를 읽는다. DB1 자료는 기존 timeseries FDW에서 gis_owner → gis_reader로 읽는다. Redis DB 3을 사용한다. |
| Martin | DB2 hub_tiles 역할이 같은 이름의 스키마에 있는 7개 뷰만 읽는다. nginx 허용 목록도 유지한다. 시작 시 1,382만 건 토지피복의 전체 범위를 계산하지 않는다. |
| seri-data | 09시의 EV 마스터를 DB2 facility.ev_charger_location에 갱신한다. 5분마다 NAS CSV에 기록하고 DB1 timeseries.ev_charger_status에 충전기별 최신 20건을 유지한다. DB별 ev_writer 비밀번호가 다르다. |

## 최초 적용

1. DB1 및 DB2의 기본 이관과 FDW 연결을 먼저 끝낸다. 이 디렉터리에서 python3 hub_snapshot.py를 한 번 실행한다. 원본에 읽기 전용으로 접속해 기존 발전소 ID, 시군구 통계와 경계를 보존한다. 제주 계통 요약과 선로 상태는 제외한다.
2. DB1에서 hub_timeseries.sql, DB2에서 hub_gis.sql을 각각 psql -1 -v ON_ERROR_STOP=1 로 실행한다. 각 파일에 ev_password, DB2에는 tiles_password도 공급한다. 명령줄이나 저장소에 비밀을 넣지 않는다. 운영 키는 호스트의 ~/energy-pipeline/db-next/hub.env 및 기존 .env에 있다.
3. ~/seri-data에 hub_seri.patch를 적용한다. .env의 EV_DB_HOST, EV_DB_PORT, EV_DB_NAME, EV_DB_USER는 gis-db, 5432, energy_gis, ev_writer다. EV_DB_PASSWORD는 DB2, EV_STATUS_PASSWORD는 DB1의 키다. 상태 호스트 기본값은 timeseries-db다.
4. 최초에는 seri-data의 /data/ev/ev_charger.parquet을 Polars로 읽고 ev.db.insert_to_db에 파일 수정 시각을 KST로 전달한다. 그 뒤 python3 hub_ev_snapshot.py로 누락된 과거 충전기 상세를 보존한다. 두 소비자 뷰는 가장 최근 스냅샷만 보여 준다. 늦게 들어온 파일로 최신 자료를 덮어쓰지 않는다.
5. 기존 백엔드 이미지의 /app/app/api/v1 에서 router.py, generation.py, map.py, weather.py를 /opt/energy-hub에 복사한 뒤 hub_backend.patch를 적용한다. DATABASE_URL은 postgresql+asyncpg와 hub_app, MARTIN_DATABASE_URL은 postgresql과 hub_tiles를 사용한다. 두 접속 대상은 gis-db 포트 5432의 energy_gis다. 운영 이미지 변경 시 마운트한 네 모듈을 새 버전과 대조한다.
6. 양쪽에서 docker compose config -q 를 실행한다. 별도 포트에서 소비자 응답을 먼저 검증한다. 각 배포 디렉터리에서 docker compose up -d --no-deps --no-build --pull never 명령으로 대상 서비스만 교체한다. EnergyHub 대상은 backend와 martin이고 seri-data 대상은 seri-data다. 새 컨테이너 준비 후 docker exec energy-hub-nginx nginx -t 및 docker exec energy-hub-nginx nginx -s reload로 이름을 다시 해석한다. 교체 시 순간적인 502가 발생할 수 있다.

## 점검과 범위

- 8088의 /api/v1/demand/current, /api/v1/generation/summary, /api/v1/map/choropleth, /api/v1/weather/stations, /tiles/landcover/16/56180/25270에서 200을 확인한다. /tiles/catalog 및 제거한 /api/v1/twin/jeju/flow는 404다. 낮은 확대율의 큰 토지피복 타일은 NAS 부하 중 시간 초과될 수 있다.
- DB1에서 충전기별 행 수가 최대 20인지, 5분 단위로 max(collected_at)이 전진하는지 확인한다. 초기 상태는 NAS 누적 CSV 끝부분 24 MiB를 읽어 2026-12-20 22시 25분부터 복원했다. 드물게 변경되는 충전기는 이보다 앞선 이력이 API에 없을 수 있다. 원본 CSV와 구 DB 이력은 보존한다. RESUME_SCHEDULE은 재시작 시 유가·기상·EV 일괄 재수집을 건너뛰고 기존 정시 작업과 EV 상태 수집부터 재개한다.
- DB2의 hub_api.ev_charger_latest 및 hub_tiles.ev_charger_latest 건수는 최신 파일의 고유 충전기 수와 같아야 한다. 2026-12-20 파일은 500,862건이고 이전 파일에만 있는 66,471건은 두 뷰에서 제외한다. 일일 갱신이 완료되기 전에 일부 지역만 포함된 파일을 적재하면 최신 집합도 해당 범위로 줄어들 수 있다.
- hub_api.pv_facility 119,558건과 power_plant 12,235건 및 시군구 통계는 기존 ID와 제주 지역 범위 보존용 스냅샷이다. 신규 인허가 원장은 별도로 facility.solar_permit에 있다. 이 둘을 합산하지 않는다. DB2의 도로, 토지피복, 변전소, 송전선은 새 원장을 직접 읽는다.
- 교체 전 파일은 호스트의 ~/energy-pipeline/db-next/hub-backup-20261221 아래에 보관한다. 복귀 시 해당 서비스의 원래 설정 및 소스를 복원하고 해당 서비스만 교체한다. 예전 seri-data의 DB 접속은 이미 실패하던 상태였으므로 원복 시 NAS 파일의 최신 시각을 별도로 확인한다. 기존 DB 삭제 및 복구 검증은 이 작업에 포함되지 않는다.
