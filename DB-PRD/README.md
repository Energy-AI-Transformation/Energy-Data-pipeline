# DB 전면 개편 기획 (DB-PRD)

2026-12-03 결정: 지금의 DB 3개(pv, demand, energy-hub)를 고쳐 쓰지 않고, **새 DB 2개를 만들어 옮긴다.** (선배와 상의 완료)

같은 날 추가: 한국형 PV 파운데이션 모델용 **문서·이미지 DB(DB3)** 를 새로 기획한다. 옮길 옛 자료는 없다.

**2026-12-21 운영 현황**  [신규 DB 실행 및 검증](05-migration-runbook.md) 참조. DB1~3의 스키마, 계정, 양방향 읽기 전용 FDW를 별도 프로젝트에 생성했다. DB1 초도 복사를 검증했다. DB2는 12월 21일 GIS 13개 대상의 이관 건수 대조를 마쳤다. AI Hub 71348 검증용 SAR 134장은 NAS 기반 SeaweedFS에 개별 저장하고 DB3에 객체 키, 메타데이터와 라벨을 적재했다. Prefect 운영 배포 20개는 DB1 설정을 사용한다. 공간 정보는 DB2에서 조회한다. 기존 세 DB는 복구와 대조용으로 보존한다. 아래 외부 포트는 전환 후 목표다.

## 한눈에

| | DB1 — 시계열 | DB2 — 공간(GIS) | DB3 — 문서·이미지 |
|---|---|---|---|
| 질문 | 언제, 얼마였나 | 어디에, 무엇이 있나 | 무엇이라고 쓰여 있나, 어떻게 생겼나 |
| 담는 것 | 우리가 수집하는 발전소 목록 + 발전량·수요·SMP·기상 | 행정경계·토지피복·도로, 전력망, PV 인허가 설비, OSM 발전소 | 법령·정책 문서, 설비 이미지 메타데이터·라벨 |
| 이름 (제안) | `timeseries-db` / `energy_timeseries` | `gis-db` / `energy_gis` | `document-db` / `energy_document` |
| 저장 위치 | `/mnt/iscsi` (LUN 300G) | `/mnt/iscsi` | `/mnt/iscsi`, NAS `/mnt/iscsi/pv-images/` 아래 ZIP과 SeaweedFS |
| 크기 | 약 3~5G | 약 18G | DB 수 GB + 원본 이미지 약 80G |
| 외부 포트 | `5438` (A6000 용) | 없음 | `5439` (DB3), SeaweedFS S3는 현재 루프백 9000 |

DB1 과 DB2 는 FDW 로 이어진다. DB2 는 DB1 의 발전소 목록을 읽고, DB1 의 연구원 창구(`research`)는 DB2 의 공간 자료를 보여 준다. DB3 는 FDW 없이 번호만 적는다. 세 DB 사이의 번호는 매일 대조 작업 하나가 확인한다 ([03](03-db2-design.md) 5절).

**2026-12-03 검토 반영**: 기획서 검토(32건)를 반영했다. 같은 사실을 두 곳에 두던 것(현재 용량, 발전원·운영사, 설비↔발전소 연결, 학습 사용 여부)은 한 곳으로 모았다. 이 부분은 **추천안**이라 문서에 "추천안"으로 표시했다.

## 문서

| 파일 | 내용 |
|---|---|
| [00-current-state.md](00-current-state.md) | 지금 DB 구조 실측과 위험 요소 |
| [01-terminology.md](01-terminology.md) | 설계 용어 정리 (fact/dimension, grain, SCD 등) |
| [011-db-diagram.md](011-db-diagram.md) | DB 구조 그림 (Mermaid) + 포트 |
| [012-industry-practice.md](012-industry-practice.md) | 실무 사례: 발전원별 발전량을 어떻게 저장하나 |
| [02-db1-design.md](02-db1-design.md) | DB1 설계 |
| [021-site-grouping.md](021-site-grouping.md) | 발전소 묶음표 (호기 141 → 발전소 66), 확인 결과 |
| [021-site-coordinates.csv](021-site-coordinates.csv) | 좌표 없는 호기 53행과 틀린 부산 5행의 좌표 |
| [022-weather-nationwide.md](022-weather-nationwide.md) | 전국 AWS 정시자료 수집과 DB1 기상 스키마 확장 검토 |
| [03-db2-design.md](03-db2-design.md) | DB2 설계 |
| [04-db3-design.md](04-db3-design.md) | DB3 설계: 문서·이미지 (한국형 PV 파운데이션 모델용) |
| [041-db3-image-schema.md](041-db3-image-schema.md) | DB3 이미지 스키마: 샘플(남부발전, AI Hub) 분석 |
| [042-gk2a-solar-raster.md](042-gk2a-solar-raster.md) | 천리안 2A 일사량 격자·원본 저장 및 DB별 연결 설계 |
| [05-migration-runbook.md](05-migration-runbook.md) | 초기 구축, 검증, Prefect 운영 전환과 복구 |
| [06-mcp.md](06-mcp.md) | LibreChat과 PgBouncer의 DB1·DB2 읽기 경로 |
| [07-bridge.md](07-bridge.md) | 제주 브릿지 API와 기존 시설 ID 호환 범위 |

## 원칙

0. **발전원별로 테이블을 나누지 않는다.** 발전량은 한 테이블에 저장하고, 태양광·풍력은 창구(뷰)에서만 나눠 보여 준다. 값 테이블은 같은 DB 의 모태 테이블(`catalog`)을 외래키로 바로 가리킨다.
1. **목록과 값을 나눈다.** 목록(`catalog`)은 작고 잘 안 바뀌고, 값(`timeseries`)은 시간마다 쌓인다.
2. **테이블 이름에 시간 단위를 붙인다.** `generation_1h`, `demand_5min`.
3. **시각은 한국 시간, 구간 시작 하나로.** 원본이 다르면 적재할 때 고친다. 뷰에서 예외 처리하지 않는다.
4. **테이블마다 "한 행 = 무엇, 단위, 더해도 되나"를 적고 테스트로 검사한다.**
5. **옛 DB 는 이주 검증이 끝날 때까지 손대지 않는다.** 삭제는 실행 직전 대상 목록을 다시 확인한다.

## 정해야 할 것 (모음)

- 이름 확정 (컨테이너·DB·스키마·테이블)
- 발전소 묶음표 남은 확인 2개 (021 "남은 확인 사항": 행원 혼입 원인, 하동 대송리 분리 확인)
- 용량 gross/net, 제주·열수요 단위 (풍력 시간 규칙은 12-03 확정)
- DB2 전력망·바탕 지도 갱신 주체, Energy-hub 백엔드 처리
- EV 충전 이력 보관 후 제외 여부
- 전환 시간대
