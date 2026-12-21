# 01. 용어 정리 (reframe)

> 운영자 구상(DB1 = 마스터 + 발전원별, DB2 = GIS + FDW)을 전문 용어로 다시 부른다. 링크는 모두 열어 확인했다.

## 0. 이 구상이 푸는 문제는 무엇인가

| 후보 | 용어 | 구별 신호 |
|---|---|---|
| A. 발전원마다 속성이 달라 NULL 컬럼이 쌓인다 | supertype/subtype (CTI vs STI) | `plants` 의 PV 전용 컬럼이 풍력·화력 행에서 빔 |
| B. 단위가 다른 값이 섞여 집계가 틀린다 | grain 불일치, fact/dimension 혼합 | ADR 0001 이중계상, P8 1시간 밀림, 영암 중복 |
| C. 같은 발전소가 여러 곳에 따로 있어 어긋난다 | MDM / golden record | 좌표가 plants·power_plant·pv_facility·wind_plant_location 에 따로 |

**"잘못된 조회"의 실제 원인은 B·C 이고, A(모태 + 발전원별 테이블)는 C 를 푸는 수단이다.** A 만으로는 B 가 남는다.

## 1. 용어 (설계를 많이 바꾸는 순)

| # | 용어 | 뜻 | 구상의 어느 부분 | 출처 |
|---|---|---|---|---|
| 1 | **Grain** | fact 한 행이 무엇인지. 다른 grain 을 한 테이블에 섞지 않는다 | "수요·SMP 는 전국 단위라 별도 테이블" | [Kimball: Grain](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/grain/) |
| 2 | **Fact / Dimension** | 측정값은 fact, 설명 정보는 dimension, fact 가 dimension 을 FK 로 참조 | 모태 테이블 = dimension, 발전량 = fact (현 plants/generation 이 이미 이 모양) | [Kimball: Fact table structure](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/fact-table-structure/) |
| 3 | **Class Table Inheritance** vs Single Table Inheritance | CTI 는 클래스마다 테이블, STI 는 한 테이블 | "모태 + PV·풍력 FK" = CTI, 현 plants = STI | [CTI](https://martinfowler.com/eaaCatalog/classTableInheritance.html), [STI](https://martinfowler.com/eaaCatalog/singleTableInheritance.html) |
| 4 | PG `INHERITS` (CTI 와 다름) | 부모 FK 가 자식 행을 못 봄 | 모태 테이블을 이걸로 만들면 FK 가 깨짐 → 쓰지 않는다 | [PG14 ddl-inherit](https://www.postgresql.org/docs/14/ddl-inherit.html) |
| 5 | **postgres_fdw 한계** | foreign table 에 PK/UNIQUE/FK 불가, 제약은 강제 안 됨, JOIN pushdown 은 같은 서버일 때만 | "DB2 위치가 FDW 로 DB1 에 연결" → **DB 를 넘는 FK 불가** | [CREATE FOREIGN TABLE](https://www.postgresql.org/docs/14/sql-createforeigntable.html), [postgres_fdw](https://www.postgresql.org/docs/14/postgres-fdw.html) |
| 6 | **MDM / golden record** | 흩어진 사본을 기준 레코드 하나로 | 모태 테이블 = golden record. hub 의 위치 사본들을 여기로 매칭 | [Wikipedia: MDM](https://en.wikipedia.org/wiki/Master_data_management) |
| 7 | **SCD Type 2 / valid time** | 속성이 바뀌면 새 행 + 유효기간. `tsrange` + `EXCLUDE` 로 겹침 금지 | 설비용량 증설·폐지 → 과거 이용률이 조용히 틀림 | [Kimball Type 2](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/type-2/), [PG range 제약](https://www.postgresql.org/docs/14/rangetypes.html) |
| 8 | **Semantic layer / data contract** | 지표 정의를 한 곳에, 컬럼·타입·제약을 보장 | "잘못된 조회 방지"를 실제로 하는 층. 현 `research` 뷰 + `test_guide_vs_db` 가 소박한 형태 | [dbt SL](https://docs.getdbt.com/docs/use-dbt-semantic-layer/dbt-sl), [model contracts](https://docs.getdbt.com/docs/mesh/govern/model-contracts) |
| 9 | **Conformed dimension** | 여러 fact 가 같은 축(지역·시간)을 공유 | region 값 불일치(mainland vs land), KST 구간시작 통일 | [Kimball: Conformed](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/conformed-dimension/) |
| 10 | Polymorphic association (피할 것) | `(target_type, target_id)` 로 여러 테이블 가리킴 → FK 불가 | 위치가 "PV 또는 풍력 테이블"을 가리키면 함정. 항상 모태 `plant_id` 를 가리킨다 | [GitLab](https://docs.gitlab.com/development/database/polymorphic_associations/) |
| 11 | geometry vs geography / SRID | 4326 geometry 거리는 "도", geography 는 m | DB2 발전소 위치 저장형 | [PostGIS workshop](https://postgis.net/workshops/postgis-intro/geography.html) |
| 12 | 파티셔닝 / hypertable | 테이블이 메모리를 넘을 때 이득 | generation 7.9M·pv 2.2GB → **이번 범위 아님** | [PG14 partitioning](https://www.postgresql.org/docs/14/ddl-partitioning.html) |

## 2. 같은 문제를 푼 이웃 분야

- **유럽 발전소 레지스트리** ([OPSD](https://data.open-power-system-data.org/conventional_power_plants/), [powerplantmatching](https://github.com/PyPSA/powerplantmatching)): 여러 목록 병합, net/gross 용량 분리, 가동·폐지 연도, 발전소/호기 묶음. 시계열 fact 는 없음.
- **전력계통 표준 CIM** ([GeneratingUnit](https://zepben.github.io/evolve/docs/cim/cim100/TC57CIM/IEC61970/Base/Generation/Production/GeneratingUnit), [Location](https://zepben.github.io/evolve/docs/cim/cim100/TC57CIM/IEC61968/Common/Location)): GeneratingUnit 아래 Solar/Wind/Hydro/Thermal 하위 타입 = 구상과 같은 CTI. Location 이 설비와 분리된 별도 클래스. 전부 옮기면 과설계.
- **dbt semantic layer**: LLM 이 원본 대신 관리된 지표를 쓰게 함 = LibreChat+MCP 상황. 도입은 불필요, research 뷰 + COMMENT + 테스트로 대체.

## 3. 구상에 없지만 챙길 것

1. DB 를 넘는 FK 불가 → 정기 대조 쿼리·테스트로 무결성 확인.
2. **ADR 0003 과 충돌**: 위치를 DB2 로 옮기면 DB2 장애가 연구원 발전량 조회까지 깨뜨린다. → 기준 좌표 점은 DB1 `plants` 에, 폴리곤·상세 공간은 DB2 에, DB2 는 FDW 로 DB1 을 읽는다.
3. 설비용량 시간 변화(SCD2), net/gross.
4. 단위 계약(컬럼명 `gen_kwh` 식 + COMMENT).
5. 시간 규약: 원본 저장 + 보정은 뷰 한 곳.
6. ~~DB 별 owner~~ → DB1·DB2·DB3 모두 이 파이프라인이 운영 ([03](03-db2-design.md) 8절).
7. 백업·복구 시점이 두 DB 에서 어긋남 → 복구 후 대조.
8. FDW 주소는 컨테이너 이름으로.

## 4. 구상 다시 쓰기

> DB 를 **시계열 DB(DB1)** 와 **공간 DB(DB2)** 로 나눈다.
>
> DB1 에는 발전소 **dimension(golden record)** `plants` 를 두고 `source_key + unit_no` 를 유일키로 쓴다. 발전원별 속성은 **Class Table Inheritance** 로 하위 테이블(`plant_solar(plant_id PK·FK)` 등)에 두되, 하위 속성이 실제로 생긴 발전원만 만든다. 설비용량은 **SCD Type 2**(tsrange + 겹침 금지)로 관리한다.
>
> 발전량은 grain (설비, KST 1시간 구간시작, kWh) 인 **fact**. 수요·계통 발전 구성(계통, 5분, MW), SMP(지역, 1시간/15분, 원/kWh)는 **grain 이 다른 별도 fact** 이고 지역·시간은 **conformed dimension** 으로 맞춘다.
>
> DB2 는 PostGIS 공간 DB. 발전소 기준 좌표는 DB1 `plants` 에 두고 DB2 는 **postgres_fdw** 로 읽어 `geometry(Point, 4326)` 로 연산한다. DB 를 넘는 FK 는 없으므로 정기 대조로 무결성을 확인하고, hub 의 위치 사본은 `plants` 에 매칭해 정리한다(MDM).
>
> "잘못된 조회 방지"는 DB 분리가 아니라 **semantic layer**(research 뷰, 보정은 한 곳)와 **data contract**(grain·단위·합산 가능 여부 COMMENT + `test_guide_vs_db`)에서 나온다.
