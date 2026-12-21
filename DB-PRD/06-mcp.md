# LibreChat과 MCP의 DB1·DB2 조회 경로

LibreChat은 내부 HTTP로 `energy-mcp:8000/mcp`를 호출한다. MCP는 `pgbouncer:5432/energy_timeseries`에 `demo_ro`로 연결한다. PgBouncer만 서비스 네트워크와 DB 전용 네트워크 양쪽에 참여하며, DB1의 `timeseries-db:5432`로 세션을 전달한다. 기존 서비스 네트워크 이름 `pv-pipeline-network`는 유지한다. 이 네트워크는 채팅과 MongoDB에도 쓰인다.

| 용도 | 연결과 권한 |
|---|---|
| 시계열·발전소·기상 | DB1의 `mcp` 뷰. 기존 SQL의 테이블 접두사 `research.`를 `mcp.`로 변경한다. |
| 변전소·송전선 | DB1의 `mcp.substations`, `mcp.power_lines`에서 기존 `gis` 외부 서버로 DB2 공개 뷰를 조회한다. 송전선 길이는 DB2의 PostGIS가 km로 계산한다. |
| 예보 | DB1의 `research.forecast`, `forecast_regions`, `forecast_elements`, `forecast_months` 함수 이름과 인자는 유지한다. |
| 국제유가 | `mcp.oil_hourly`에서 NAS CSV를 정규화한 캔들을 조회한다. |
| 비공개 범위 | 한전 배전망 여유용량, NAS 원본 유가 테이블, DB1 기본 테이블에 직접 접근할 수 없다. |

기존 연구용 뷰와 별도로 공개 뷰 17개에만 SELECT를 부여한다. 호기 키 `plant_id`는 DB1의 `unit_id`이며 이름은 `unit_name`을 따른다. 발전량은 `research.generation_1h`에 적용된 품질 구간 판정을 그대로 따른다. 품질 구간이 여러 개일 수 있으므로 `hourly_valid_from`을 추가 필터로 쓰지 않는다. SMP 육지의 코드 `land`는 MCP 카탈로그와 일치하도록 DB1의 `mainland`에서 변환한다.

## 배포

DB1·DB2 초기 구축과 NAS 연결을 마친 뒤 저장소 루트에서 실행한다. 두 SQL 파일은 다시 적용해도 계정의 비밀번호를 변경하지 않는다.

```bash
docker exec -i gis-db psql -X -v ON_ERROR_STOP=1 -U postgres -d energy_gis < ops/sql/next/mcp_gis.sql
docker exec -i timeseries-db psql -X -v ON_ERROR_STOP=1 -U postgres -d energy_timeseries < ops/sql/next/mcp.sql
docker exec -it timeseries-db psql -X -U postgres -d energy_timeseries -c '\password demo_ro'
```

DB1 전용 비밀번호를 URL에 넣을 수 있는 임의의 16진수로 발급하고 `~/librechat/.env`의 `DEMO_RO_PW`에만 배포한다. 파일 권한은 0600으로 둔다. 배포 전 이전 Compose 파일과 환경 파일을 별도의 비공개 위치에 백업한다. 기존 사용자의 계정·채팅은 MongoDB에 남는다.

`llm/librechat/compose.yml`과 동일한 버전의 MCP 이미지를 사용한다. 기본 태그는 `latest`이며, 로컬 검증 이미지의 경우 배포 환경 파일의 `ENERGY_MCP_TAG`에 해당 태그를 지정한다. 2026-12-21 운영 전환 태그는 `local-db1`이다. 다음 정식 이미지가 이 변경을 포함한 것을 확인한 뒤 고정을 해제한다.

```bash
install -m 600 llm/librechat/compose.yml ~/librechat/compose.yml
cd ~/librechat
docker compose config --quiet
docker compose up -d --no-deps --pull never pgbouncer energy-mcp
```

LibreChat은 시작할 때 `/app/skill/collect-weather-nas/SKILL.md`를 메모리에 읽는다. 운영 전환일에는 실행 중인 컨테이너와 저장소의 ASOS 참조를 `mcp.weather_asos`로 맞추고 활성 연결이 없을 때 LibreChat만 재시작했다. 다음 기동에서도 같은 [스킬](../llm/librechat/skills/collect-weather-nas/SKILL.md)을 쓰도록 LibreChat 이미지도 빌드하고 배포 환경에 `ENERGY_LIBRECHAT_TAG=local-db1`을 지정했다. 실행 중인 컨테이너와 새 이미지에서 스킬과 설정 파일의 SHA-256이 각각 일치했다.

## 확인과 복구

`llm/mcp-server`에서 DB1 전용 테스트 DSN을 `ENERGY_MCP_TEST_DSN`으로 설정하고 `pytest tests/test_guide_vs_db.py`를 실행한다. 스키마 공개 범위와 안내문의 일치 여부를 검사한다. 운영 컨테이너에서는 아래 명령으로 연결과 DB2 조회를 확인한다.

```bash
docker exec -i energy-mcp python - <<'PY'
from energy_mcp import server
with server._readonly_cursor(server._require_dsn(), 30) as cur:
    cur.execute("SELECT current_database(), current_user, current_setting('transaction_read_only')")
    assert cur.fetchone() == ('energy_timeseries', 'demo_ro', 'on')
    cur.execute("SELECT count(*) FROM information_schema.views WHERE table_schema='mcp'")
    assert cur.fetchone() == (17,)
    cur.execute('SELECT (SELECT count(*) FROM mcp.substations), (SELECT count(*) FROM mcp.power_lines)')
    print(cur.fetchone())
PY
```

장애 시 기존 DB가 살아 있는 동안에만 이전 비공개 환경 파일과 Compose 파일 및 이전 이미지를 함께 복구한 뒤 두 컨테이너를 다시 만든다. DB를 제거한 뒤에는 별도 백업과 복구 검증이 필요하다. 서버가 자동으로 이전 DB를 조회하는 경로는 없다.
