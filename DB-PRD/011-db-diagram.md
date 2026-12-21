# 01-1. DB 구조 그림

> 전체 배치와 포트는 전환 목표다. [현재 구축 상태](05-migration-runbook.md)와 구분한다. 설명은 [02-db1-design.md](02-db1-design.md), [03-db2-design.md](03-db2-design.md).

## 1. 전체 배치 — 누가 어디에 붙나

```mermaid
flowchart LR
    subgraph Writers["쓰는 쪽"]
        PF["Prefect 수집기<br/>(timeseries_writer)"]
        PVF["태양광 인허가 적재<br/>(gis_writer)"]
    end

    subgraph Host["서버 (도커 네트워크)"]
        subgraph DB1["DB1 · timeseries-db / energy_timeseries<br/>시계열"]
            REF["catalog<br/>목록"]
            TS["timeseries<br/>값"]
            R1["research<br/>창구(뷰)"]
        end
        subgraph DB2["DB2 · gis-db / energy_gis<br/>PostGIS"]
            BASE["map<br/>바탕 지도"]
            GRID["power_grid<br/>전력망"]
            FAC["facility<br/>설비 대장"]
            PRIV["restricted<br/>배전망 접속 여유용량"]
            LINK["from_timeseries<br/>DB1 목록 빌려옴"]
        end
        subgraph DB3["DB3 · document-db / energy_document<br/>문서·이미지 (pgvector)"]
            DOC["document<br/>문서·조각"]
            IMGS["image<br/>설비·비행·사진·라벨"]
        end
        HUB["Energy-hub 백엔드<br/>(지도 화면)"]
        MCP["LibreChat · MCP<br/>(research_ro)"]
    end

    ML["A6000 서버<br/>(ml_ro)"]

    PF --> REF
    PF --> TS
    PVF --> FAC
    REF -- "FDW (gis_reader, 읽기만)" --> LINK
    BASE -. "FDW" .-> R1
    GRID -. "FDW" .-> R1
    FAC -. "FDW" .-> R1
    REF --> R1
    TS --> R1
    MCP --> R1
    HUB -- "도커 네트워크 안 (포트 공개 불필요)" --> DB2
    HUB -. "발전량이 필요하면" .-> R1
    ML -- "LAN, 공개 포트" --> DB1
    IMGS -. "번호만 (매일 대조)" .-> REF
    IMGS -. "번호만" .-> FAC
```

## 2. DB1 — 시계열

```mermaid
erDiagram
    catalog_region ||--o{ catalog_site : "지역"
    catalog_site ||--o{ catalog_unit : "발전소 → 호기"
    catalog_unit ||--o{ catalog_unit_capacity : "용량 이력"
    catalog_unit ||--o{ catalog_unit_data_quality : "품질 구간"
    catalog_unit ||--o{ catalog_unit_collector_key : "수집기 이름"
    catalog_unit ||--o{ timeseries_generation_1h : "발전량"
    catalog_station ||--o{ timeseries_weather_asos_1h : "기상(시간)"
    catalog_station ||--o{ timeseries_weather_aws_1d : "기상(일)"
    catalog_region ||--o{ timeseries_smp_1h : "SMP"
    catalog_region ||--o{ timeseries_smp_weighted_avg : "SMP 평균"
    catalog_heat_supply_branch ||--o{ timeseries_heat_demand_1h : "열수요"

    catalog_region {
        text region PK "national/mainland/jeju/unified"
    }
    catalog_site {
        int site_id PK
        text site_name "부지 + 발전원"
        text fuel_type "CHECK 허용값, 호기는 이걸 따름"
        text operator
        text region FK
        float lat
        float lon
        text coord_quality "exact/site_approx/estimated/none"
    }
    catalog_unit {
        int unit_id PK
        int site_id FK
        text unit_no "호기 표기, UNIQUE(site_id, unit_no)"
        text source_name "표시 이름 unit_name은 research.unit에서 생성"
        bool is_aggregate
        text note
    }
    catalog_unit_collector_key {
        text operator "UK(operator,collector_key,source_unit_no)"
        text collector_key "수집기용, 옛 이름 포함"
        text source_unit_no
        int unit_id FK
    }
    catalog_unit_capacity {
        int unit_id FK
        date valid_from
        date valid_to "겹침 금지"
        float capacity_mw
        text capacity_basis "gross/net/unknown"
    }
    catalog_unit_data_quality {
        int unit_id FK
        daterange valid_period "EXCLUDE 겹침 금지"
        text granularity "hourly/daily/all"
        text quality "valid/invalid/suspect"
        text reason
        text note
    }
    catalog_station {
        int station_id PK
        text station_name
        text network "asos/aws"
        bool has_solar_sensor
    }
    catalog_heat_supply_branch {
        int branch_id PK
        text branch_name
    }
    timeseries_generation_1h {
        int unit_id PK
        timestamp ts PK "KST 구간시작"
        float gen_kwh "kWh, 합산 O"
        text source "api/file/backfill"
    }
    timeseries_weather_asos_1h {
        int station_id PK
        timestamp ts PK
        float temperature
        float solar_radiation
    }
    timeseries_weather_aws_1d {
        int station_id PK
        date day PK
    }
    timeseries_smp_1h {
        text region PK
        timestamp ts PK
        float price "원/kWh, 합산 X"
    }
    timeseries_smp_weighted_avg {
        text region PK
        text period_type PK
        text price_type PK
        date period PK
        float weighted_avg
    }
    timeseries_heat_demand_1h {
        int branch_id PK
        timestamp ts PK
    }
```

목록에 묶이지 않는 전국·제주 값 테이블 (키 = 시각 하나):

```mermaid
erDiagram
    timeseries_demand_5min {
        timestamp ts PK
        float current_demand "MW, 합산 X"
        float supply_capacity
    }
    timeseries_generation_mix_5min {
        timestamp ts PK
        float solar_market "MW"
        float nuclear
    }
    timeseries_jeju_supply_demand_5min {
        timestamp ts PK
        float demand_mw
        float solar_mw
    }
    timeseries_smp_jeju_realtime_15min {
        timestamp ts PK
        float price
    }
    timeseries_jeju_demand_1h {
        timestamp ts PK
    }
    timeseries_jeju_generation_mix_1h {
        timestamp ts PK
        text fuel_type PK
        float gen_mwh
    }
```

## 3. DB2 — 공간

```mermaid
erDiagram
    from_timeseries_site ||--o{ from_timeseries_unit : "DB1 에서 FDW"
    from_timeseries_site |o--o{ facility_solar_permit : "site_id 참조, 이관 후 매일 대조"
    facility_solar_permit ||--o{ facility_solar_permit_source_row : "원본 행 묶음"
    map_sigungu_boundary ||--o{ facility_solar_permit_stats_recloud : "시군구"

    from_timeseries_site {
        int site_id
        text fuel_type
        float lat
        float lon
    }
    from_timeseries_unit {
        int unit_id
        int site_id
        text unit_no
    }
    facility_solar_permit {
        int facility_id PK
        text permit_key UK
        text name
        float capacity_kw
        geometry geom "Point 4326"
        text coord_quality "exact/near/parent/failed/none"
        int site_id "DB1 발전소, 대부분 NULL"
    }
    facility_solar_permit_source_row {
        int facility_id FK
        text source_file
        int source_row
    }
    facility_solar_permit_stats_recloud {
        text sigungu_code
        int capacity_band "1~4"
        int license_count
    }
    facility_power_plant_osm {
        bigint osm_id PK
        geometry geom
    }
    facility_ev_charger_location {
        text station_id PK
        text charger_id PK
        geometry geom "위치만"
    }
    map_sigungu_boundary {
        text sigungu_code PK
        geometry geom "MultiPolygon"
    }
    map_land_cover {
        geometry geom "16G"
    }
    map_road {
        geometry geom "LineString"
    }
    power_grid_substation {
        int id PK
        geometry geom "Point"
    }
    power_grid_transmission_line {
        int id PK
        geometry geom "LineString"
    }
    power_grid_transmission_line_endpoint {
        bigint cluster_id PK
        geometry geom "Point 4326"
    }
    restricted_distribution_spare_capacity {
        int id PK "비공개 자료"
    }
    restricted_distribution_spare_capacity_location {
        int id PK "비공개 자료"
        geometry geom "Point 4326"
    }
    map_sigungu_code_history {
        text sigungu_code_raw PK
        text sigungu_code FK
    }
    map_grid_500m {
        int cell_id PK
        geometry geom "4326 + 5179"
    }
```

## 4. DB3 — 문서·이미지

설명은 [04-db3-design.md](04-db3-design.md), [041-db3-image-schema.md](041-db3-image-schema.md). 원본 이미지는 NAS에 두고 DB3에는 경로와 해시, 메타데이터와 라벨을 적는다.

```mermaid
erDiagram
    source_license_rule ||--o{ source_dataset : "기본 이용 규칙"
    source_publisher ||--o{ source_dataset : "발행 기관"
    source_dataset ||--o{ source_collection_run : "수집 기록"
    source_dataset ||--o{ document_document : "문서"
    document_document ||--o{ document_chunk : "조각"
    document_chunk ||--o{ document_chunk_embedding : "모델별 벡터"
    document_document ||--o{ document_document_link : "가리키는 대상"
    document_document |o--o{ document_document : "이전 판 (supersedes)"
    source_dataset ||--o{ image_survey : "비행·묶음"
    image_survey ||--o{ image_image : "사진"
    image_subject |o--o{ image_image : "찍힌 설비"
    image_image ||--o{ image_label : "라벨"

    source_license_rule {
        text license_type PK
        bool use_for_training
        bool use_for_retrieval
    }
    source_publisher {
        int publisher_id PK
        text publisher_name
    }
    source_dataset {
        int dataset_id PK
        int publisher_id FK
        text access_method
        text license_type
    }
    source_collection_run {
        int run_id PK
        int dataset_id FK
        text status
    }
    document_document {
        int document_id PK
        int dataset_id FK
        text document_type "law/ordinance/report…"
        date effective_from "개정판 구분"
        int supersedes_document_id FK
        text storage_root
        text file_path "상대경로"
        text file_sha256 "UNIQUE"
        text license_type_override "보통 비움"
        bool contains_personal_info
    }
    document_chunk {
        int chunk_id PK
        int document_id FK
        text section_path "제7조 제1항"
        int chunk_order "UK(document_id, chunk_order)"
    }
    document_chunk_embedding {
        int chunk_id PK
        text model_name PK
        vector embedding "모델 정한 뒤"
    }
    document_document_link {
        int document_id FK
        int site_id "DB1, 넷 중 하나만"
        int solar_permit_facility_id "DB2"
        text sigungu_code
        text fuel_type
    }
    image_subject {
        int subject_id PK
        text name_raw
        text address_raw
        float capacity_kw
        int solar_permit_facility_id "DB2, FK 아님"
        int site_id "DB1, 설비 번호 없을 때만"
    }
    image_survey {
        int survey_id PK
        int dataset_id FK
        text survey_name "Jeju Tosan-1(1)"
        date captured_on
        text platform
    }
    image_image {
        int image_id PK
        int survey_id FK
        int subject_id FK
        text storage_root
        text file_path "상대경로"
        text file_sha256 "INDEX"
        text capture_key "IR↔RGB 짝"
        text modality
        bool is_radiometric
        timestamp captured_at "KST"
        float lat
        float lon
    }
    image_label {
        int label_id PK
        int image_id FK
        text label_class "solar_panel/panel_defect…"
        text label_class_raw
        text region_type "image/polygon/box"
        jsonb region_points
    }
```

DB 밖과의 연결 (외래키 아님, 번호만 적고 매일 대조):

```mermaid
flowchart LR
    subgraph DB3["DB3 · document-db / energy_document"]
        SUB["image.subject"]
        IMG["image.image"]
        LNK["document.document_link"]
    end
    subgraph DB1["DB1 · timeseries-db"]
        SITE["catalog.site"]
        TS["timeseries<br/>발전량·일사량"]
    end
    subgraph DB2["DB2 · gis-db"]
        PERMIT["facility.solar_permit"]
        SGG["map.sigungu_boundary"]
    end
    FILES[("NAS · SeaweedFS<br/>pv-images")]
    A6000["A6000 학습 서버"]

    SUB -. "site_id" .-> SITE
    SUB -. "solar_permit_facility_id" .-> PERMIT
    LNK -. "site / solar_permit / sigungu" .-> SITE
    LNK -.-> PERMIT
    LNK -.-> SGG
    IMG -. "captured_at 같은 시각" .-> TS
    IMG -- "storage_root + file_path" --> FILES
    A6000 -- "SQL 로 사진 고르기 (5439)" --> IMG
    A6000 -. "S3 읽기 · 원격 연결 예정" .-> FILES
```

## 5. 포트 — 밖으로 열어야 하나

| 누가 | 어디서 | 붙는 방법 | 공개 포트 |
|---|---|---|---|
| Prefect 수집기·매일 대조 | 같은 서버, 도커 | 컨테이너 이름 `timeseries-db:5432` / `gis-db:5432` / `document-db:5432` | 불필요 |
| DB1 ↔ DB2 FDW | 같은 서버, 도커 | 컨테이너 이름 | 불필요 |
| LibreChat · MCP | 같은 서버, 도커 | `timeseries-db:5432` | 불필요 |
| **Energy-hub 백엔드·martin(지도 타일)** | 같은 서버, 도커 `src_energy-hub-net` | `gis-db:5432`, 발전량이 필요하면 `timeseries-db:5432` (`hub_ro`). 두 DB 를 이 네트워크에 붙임 | **DB 포트 불필요** — 밖으로 열린 건 웹 입구 nginx `8088` 하나 |
| A6000 (ml_ro) | LAN | `서버IP:5438` (5436 은 옛 pv DB, 5437 은 옛 energy-hub-db 가 쓰므로 새 번호) | 필요 (DB1) |
| A6000 학습 — 사진 고르기 | LAN | DB3 `서버IP:5439` (`document_ro`) | 필요 (DB3) |
| A6000 학습 — 파일 읽기 | LAN | SeaweedFS S3, 원본은 NAS | 현재 127.0.0.1:9000, LAN 미개방 |
| 관리자 (psql, DBeaver) | 이 서버 | `127.0.0.1` 또는 `docker exec` | 선택 |

**결정 (2026-12-03)**: Energy-hub 는 다른 서버로 옮기지 않는다. → **DB2 는 외부 포트 없음.** 밖으로 열린 DB 포트는 DB1(5438)과 DB3(5439)가 목표다. 2026-12-20 현재 두 포트 모두 로컬 전용이다. 모두 A6000 학습용이다 (2026-12-03 결정).
