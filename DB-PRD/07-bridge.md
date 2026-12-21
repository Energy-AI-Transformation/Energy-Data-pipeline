# 제주 데이터 브릿지 전환

`~/energy-digital-twin/bridge`의 Rust 서비스가 `127.0.0.1:8091`로 기존 HTTP/WS v1 API를 제공한다. DB 연결은 `energy-db-next_default` 네트워크 안에서만 이루어진다. 수급·발전량·공간 정보는 아래 뷰를 통해 조회한다.

| 환경 변수 | DB | 읽기 전용 뷰 | 원천 |
|---|---|---|---|
| DEMAND_DATABASE_URL | DB1 energy_timeseries | jeju_bridge.jeju_supply_demand | timeseries.jeju_supply_demand_5min |
| PV_DATABASE_URL | DB1 energy_timeseries | jeju_bridge.plants, generation | research.unit, catalog.site, catalog.unit_data_quality, research.generation_1h |
| HUB_DATABASE_URL | DB2 energy_gis | jeju_bridge.power_line, substation | power_grid.transmission_line, substation |
| HUB_DATABASE_URL | DB2 energy_gis | jeju_bridge.power_plant, pv_facility | hub_api.power_plant, pv_facility |
| HUB_DATABASE_URL | DB2 energy_gis | jeju_bridge.kepco_grid | restricted.distribution_spare_capacity 중 제주 행 |

## 호환 범위

- 수급·발전량의 원천 시각은 KST다. 발전량 구간 시작 보정은 DB1에서 처리한다.
- v1 발전량 공개 범위는 기존 호기 3(남제주 태양광), 51(한경풍력)이다. 호기 번호는 DB1에서도 동일하다. DB1에서 제주로 추가 식별된 태양광 1595, 1616, 1633, 1634, 1636, 1640, 1641은 공개 목록에 추가하지 않았다. 과거 품질 제외 구간과 앱 시설 매핑을 먼저 확인해야 한다.
- 발전소 기준정보는 DB1의 호기명·좌표·품질 판정을 따른다. 열린 유효기간 경계는 null이다. 원천 이름과 `source_table`은 새 DB·뷰로 갱신했다.
- GIS의 `hub:<facility_kind>:<id>` 키와 HVDC 전체 경로를 유지한다. 2026-12-21 기준 제주 범위에서 `facility.solar_permit`의 좌표가 있는 인허가 자료는 71건으로, 기존 시설 1,791건과 구성이 다르다. 두 자료를 섞지 않는다. 발전소와 태양광 시설은 DB2 `hub_api`가 보존한 스냅샷이며 실시간 갱신 대상이 아니다.

## 적용과 검증

1. DB2의 `hub_api` 스냅샷을 먼저 준비한다. DB2에서 [주소 조회 인덱스](../ops/sql/next/bridge_address_index.sql)를 별도 트랜잭션 없이 실행한다. `pg_index.indisvalid`가 참인지 확인한다.
2. DB1과 DB2에서 각각 관리자 psql로 [전용 뷰와 로그인](../ops/sql/next/bridge.sql)을 적용한다. 각 서버에서 `\password jeju_bridge_ro`로 서로 다른 암호를 설정한다. 앱 계정에는 뷰 SELECT만 부여한다. 암호와 실제 URL을 저장소에 기록하지 않는다.
3. 브릿지 디렉터리의 `.env.example`을 참조해 권한 0600의 `.env`를 준비한다. Compose 환경에서 DB1은 `timeseries-db:5432`, DB2는 `gis-db:5432`를 사용한다. 호스트에서 통합 테스트할 때만 컨테이너의 내부 IP를 쓴다.
4. 기존 환경 파일과 Compose 설정, 이미지 태그를 비공개 위치에 보존한다. 브릿지 README에 따라 빌드하고 일반 Rust 테스트와 실제 DB 테스트를 수행한다. 임시 포트에서 기존과 같은 관측 시각의 상태, 하루 타임라인, 두 호기 시간별 값, GeoJSON 키·좌표·속성, 주소 조회, 두 WS 첫 상태를 확인한다.
5. 확인한 이미지로 브릿지만 `docker compose up -d --no-build --pull never bridge` 하고 동일한 검사를 수행한다. 장애 시 보존한 Compose 설정과 환경 파일을 복원하고 기존 이미지로 브릿지만 재기동한다. 이전 DB를 중단한 뒤에는 해당 DB를 먼저 복구해야 이 방법을 쓸 수 있다.

## 2026-12-21 운영 검증

격리된 새 컨테이너와 기존 서비스를 비교한 뒤 `jeju-data-bridge:db-next-20261221`로 교체했다. 일반 검사 11개와 실제 DB 검사 3개가 통과했다. 양쪽 DB에서 호기 3의 음수 관측이 없어 실제 DB 검사에서 0 이하 관측을 사용했다.

- 같은 수급 시각의 값과 2026-09-29 타임라인 288건이 일치했다. 발전량은 두 호기의 최신 관측과 각 24시간 이력을 비교했다.
- 선로 54개, 변전소 13개, 발전소 890개, 태양광 시설 1,791개의 ID·전체 좌표와 속성이 일치했다. 원천 표기 변경은 비교에서 제외했다.
- 구 브릿지 주소 조회가 503을 반환해 DB2 응답 두 행을 구 Hub의 같은 ID와 직접 대조했다. DB2는 제주 부분 인덱스를 사용했고 전환 후 해당 응답은 약 0.05초가 걸렸다.
- 운영 포트에서 상태, 수급, 타임라인, 시설, 발전량, 주소 조회와 수급·발전량 WS 초기 수신을 확인하고 임시 컨테이너를 종료했다. GPU 서버는 변경하지 않았다.
