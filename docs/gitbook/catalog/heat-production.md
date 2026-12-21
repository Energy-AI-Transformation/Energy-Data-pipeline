# 지역난방 생산실적

한국지역난방공사의 지사·열공급시설·열원시설별 시간대별 생산실적이다. 기존 열수요는 지사별 자료로 관리하며 KDH 생산실적은 별도 시설 키로 관리한다.

| 항목 | 내용 |
| --- | --- |
| 조회 뷰 | `research.kdh_production_1h` |
| 갱신 일정 | 매일 13:00, 한국시간 |
| 원천 API | 재난안전데이터 공유플랫폼 `DSSP-IF-20392` |
| 최초 DB1 적재 | 2026-12-20~21, 19개 지사, 277개 시설, 11,429행 |
| 적재 키 | 시설 ID·생산항목·실적일·실적시간 |
| 수량 단위 | 항목별 원천 단위 확인 중 |

| 컬럼 | 뜻 |
| --- | --- |
| `branch_code`, `branch_name` | KDH 원천 지사 코드와 이름 |
| `supply_code`, `supply_name` | 원천 열공급시설 코드와 이름 |
| `source_facility_code`, `facility_name` | 원천 열원시설 코드와 이름 |
| `facility_id` | DB1 시설 PK |
| `item_code`, `item_name` | 열·냉수·전기·기타 생산항목 |
| `performance_date` | 실적일 (date) |
| `performance_hour` | 원천 실적시간 코드 1~24 |
| `amount` | 원천 생산량 (numeric) |
| `source_created`, `source_modified` | 원천 생성·수정일시 문자열 |

시설 명칭은 중복될 수 있어 지사·열공급·열원시설 원천 코드 조합으로 식별한다. 실적 시간창과 항목별 단위를 확인하기 전에는 시간대 변환 및 합산을 보류한다. 0과 음수도 보존한다.

2026-12-02~16의 기존 이관 자료 90,204행은 원천 시설 코드 확인 후 별도로 적재한다. NAS에 저장한 API 원본 스냅샷은 중단 시 재전송에 사용한다. [수집기 안내](../../../pipeline/fetch_data/heat/README.md)를 참조한다.
