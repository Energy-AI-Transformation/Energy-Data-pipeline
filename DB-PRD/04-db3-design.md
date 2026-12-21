# 04. DB3 설계 — 문서·이미지

- 상태: 초안 (2026-12-03)
- 이름은 모두 제안이다. 이름 규칙은 [02-db1-design.md](02-db1-design.md) 5-6절을 따른다. 줄임말을 쓰지 않고, 스키마는 분야, 테이블은 그 안의 물건이다.

## 1. 한 줄 요약

**DB3 는 "어떤 문서·이미지가, 어디서 왔고, 어느 발전소·지역과 관련 있고, 학습에 써도 되는가"를 기록한다.**

12월 3일 기획은 원본 파일을 S3 호환 객체 저장소에 두고 DB3에는 버킷·객체 키, 해시, 라벨과 메타데이터를 저장하는 방식이다. 12월 20일 SeaweedFS를 채택했다. 검증용 SAR의 S3 객체와 NAS 원본 ZIP의 연결은 [041의 경로 규약](041-db3-image-schema.md#5-2-경로-규약)을 따른다.

| | 이름 (제안) |
|---|---|
| 컨테이너 | `document-db` |
| DB | `energy_document` |
| 저장 위치 (DB) | `/mnt/iscsi` (DB1·DB2 와 같은 LUN, 300G) |
| PostgreSQL | 16 + `pgvector` (문장 검색용 임베딩) |
| 포트 | `5439` (LAN, A6000·연구원 읽기용). 같은 서버 안에서는 컨테이너 이름으로 접속 |
| 원본 파일 | NAS의 SeaweedFS `pv-images` 버킷, 원본 ZIP 별도 보존. 문서용 `pv-documents`는 계획 단계 |
| 결정 | **DB1 과 따로 둔다** (2026-12-03). 임베딩 검색 부하가 시계열 조회와 섞이지 않게 |

## 2. DB1, DB2 와의 관계

| DB | 질문 | 예 |
|---|---|---|
| DB1 시계열 | 언제, 얼마였나 | 발전량, SMP |
| DB2 공간 | 어디에, 무엇이 있나 | 인허가 설비 26.5만 건, 전력망 |
| **DB3 문서·이미지** | **무엇이라고 쓰여 있나, 어떻게 생겼나** | 법령, 조례, 정책 보고서, 결함 이미지 |

DB3 의 문서는 발전소·설비·지역을 가리킨다. DB 가 달라서 외래키는 걸 수 없다. DB2 와 같은 방식으로 지킨다.

- 연결은 번호로 적는다: DB1 `catalog.site.site_id`, DB2 `facility.solar_permit.facility_id`, 시군구 코드 ([03](03-db2-design.md) 6-1 체계).
- **설비 ↔ 발전소 연결은 DB2 가 주인이다** (`solar_permit.site_id`). DB3 는 설비 번호를 알면 발전소 번호를 따로 적지 않는다.
- 매일 대조는 DB1·DB2 와 같은 작업 하나가 한다 ([03](03-db2-design.md) 5절). DB3 에는 FDW 를 만들지 않는다.

```
 DB1 catalog.site ◀─┐
 DB2 facility.solar_permit ◀─┼── document.document_link (번호만, 매일 대조)
 시군구 코드 ◀─────────┘
```

## 3. 스키마

| 스키마 | 담는 것 |
|---|---|
| `source` | 출처 목록. 기관, 데이터셋, 수집 실행 기록 |
| `document` | 텍스트 문서와 그 조각(chunk), 발전소·지역 연결 |
| `image` | 이미지 메타데이터와 라벨 |

## 4. 테이블

### 4-1. `source.publisher` — 발행 기관

| 컬럼 | 뜻 | 예 |
|---|---|---|
| publisher_id | 번호 | 1 |
| publisher_name | 기관 이름 | 법제처 |
| homepage_url | 기관 주소 | https://www.law.go.kr |

### 4-2. `source.dataset` — 출처 단위

API 하나, 게시판 하나, 이미지 데이터셋 하나가 한 행이다. [PV-FM-PRD/01-sources.md](../PV-FM-PRD/01-sources.md) 의 표 한 줄과 맞먹는다.

| 컬럼 | 뜻 | 예 |
|---|---|---|
| dataset_id | 번호 | 3 |
| publisher_id | 기관 | 남부발전 |
| dataset_name | 이름 | 태양광 결함 진단 AI 학습용 데이터 |
| access_method | 받는 방법 | open_api / file_download / browser_scrape / application |
| access_status | 접근 상태 | ready / applied / approved / blocked |
| license_type | **기본** 라이선스. 문서·이미지는 따로 적지 않으면 이 값을 따른다 | 아래 5절 |
| url | 주소 | |

### 4-3. `source.collection_run` — 수집 실행 기록

| 컬럼 | 뜻 |
|---|---|
| run_id | 번호 |
| dataset_id | 어느 출처 |
| started_at, finished_at | 시각 (`timestamptz`. 운영 기록이라 타임존을 붙인다) |
| item_count | 받은 건수 |
| status | success / partial / failed |

### 4-4. `document.document` — 문서 한 건

| 컬럼 | 뜻 | 예 |
|---|---|---|
| document_id | 번호 | 1001 |
| dataset_id | 출처 | 법령 Open API |
| document_type | 종류 | law / ordinance / administrative_rule / standard_metadata / environmental_assessment / permit / policy_plan / research_report / press_release / market_rule |
| title | 제목 | 전기사업법 |
| source_document_key | 출처가 쓰는 고유 번호 | 법령 ID, 자치법규 ID, 게시물 번호 |
| published_at | 발행일 | |
| effective_from, effective_to | 시행 기간. 법령·규칙 개정판 구분 | 2026-09-15 ~ |
| supersedes_document_id | 이전 판 | 1000 |
| original_url | 원문 주소 | |
| storage_root, file_path | 버킷 이름, 객체 키 | pv-documents, law/전기사업법/20260915.xml |
| file_format | 형식 | pdf / hwp / hwpx / html / xml |
| file_sha256 | 파일 해시 (UNIQUE). 같은 파일 중복 방지 | |
| parse_quality | 본문 추출 품질 | good / table_broken / failed |
| license_type_override | 이 문서만 출처 기본값과 다를 때 (보통 비움) | kogl_type3 |
| contains_personal_info | 개인 이름·지번 포함 여부 | true |
| pseudonymized | 가명 처리를 마쳤나 | false |

- 유일키: `(dataset_id, source_document_key, effective_from)`, `file_sha256`.
- **학습·검색 사용 여부는 컬럼으로 저장하지 않는다** (검토 #21). 라이선스와 개인정보 값에서 매번 계산하는 뷰 `document.usage` 가 판정한다 (5절). 저장해 두면 규칙이나 라이선스를 고쳐도 옛 판정이 남는다.

**같은 법령의 개정판은 별도 행이다.** `effective_from` 과 `supersedes_document_id` 로 순서를 잇는다. 전력시장운영규칙 96개 판도 이 방식으로 넣는다.

### 4-5. `document.chunk` — 문서 조각

검색과 학습은 문서 전체가 아니라 조각 단위로 한다.

| 컬럼 | 뜻 | 예 |
|---|---|---|
| chunk_id | 번호 | |
| document_id | 어느 문서 (→ document) | 1001 |
| chunk_order | 문서 안 순서 | 12 |
| section_path | 위치 | 제7조 제1항 제2호 / 2장 3절 |
| chunk_text | 본문 | |
| token_count | 길이 | |

- 유일키 `(document_id, chunk_order)`.
- 법령은 조·항·호 단위로 자른다. 보고서는 장·절 단위로 자른다.

### 4-5-1. `document.chunk_embedding` — 조각 임베딩 (검토 #19)

임베딩 모델과 차원이 아직 정해지지 않았다. 모델을 바꾸거나 둘을 비교할 수도 있다. 그래서 조각 테이블에 벡터 컬럼을 두지 않고 따로 뗀다.

| 컬럼 | 뜻 | 예 |
|---|---|---|
| chunk_id | 조각 (→ chunk) | |
| model_name | 임베딩 모델 | bge-m3 |
| embedding | 벡터 `vector(n)` | |

- 기본키 `(chunk_id, model_name)`.
- `vector(n)` 의 n 은 모델마다 다르다. 모델을 정하면 그 모델용 테이블(`chunk_embedding_bge_m3` 처럼)을 만들거나, 한 테이블에 모델별 부분 HNSW 인덱스를 건다. 모델을 정하기 전에는 이 테이블을 만들지 않는다.

### 4-6. `document.document_link` — 문서가 가리키는 대상

한 행 = 문서 하나가 대상 하나를 가리킨다. 대상 종류마다 컬럼을 따로 두고, **한 행에 하나만** 채운다 (검토 #18). "종류 + 번호" 두 컬럼으로 모든 대상을 받는 방식은 오타나 없는 종류를 DB 가 막지 못해서 쓰지 않는다.

| 컬럼 | 뜻 | 예 |
|---|---|---|
| document_link_id | 번호 | |
| document_id | 문서 (→ document) | |
| site_id | DB1 발전소 | 12 |
| solar_permit_facility_id | DB2 인허가 설비 | |
| sigungu_code | 시군구 코드 ([03](03-db2-design.md) 6-1 체계) | 51110 |
| fuel_type | 발전원 (정책 문서가 발전원 전체를 다룰 때) | solar |
| link_method | 어떻게 연결했나 | manual / name_match / address_match |

- CHECK: `site_id`, `solar_permit_facility_id`, `sigungu_code`, `fuel_type` 중 정확히 하나만 값이 있다.
- 예: 춘천시 이격거리 조례는 `sigungu_code = 51110` 을 가리킨다. 환경영향평가서는 `solar_permit_facility_id` 를 가리킨다.

### 4-7. `image` 스키마

[041-db3-image-schema.md](041-db3-image-schema.md) 에 있다 (`image.subject`, `image.survey`, `image.image`, `image.label`). 첫 초안은 샘플 분석 뒤 그 문서로 대체했다.

## 5. 라이선스 규칙

라이선스는 **출처(`source.dataset.license_type`)에 기본값 하나**를 적고, 다른 문서·이미지만 `license_type_override` 를 채운다. 실제 라이선스 = override 가 있으면 그것, 없으면 출처 기본값이다.

학습·검색 사용 여부는 아래 표를 담은 규칙 테이블 `source.license_rule` 과 뷰 `document.usage`, `image.usage` 가 정한다. 컬럼으로 저장하지 않는다.

| license_type | 뜻 | use_for_training | use_for_retrieval |
|---|---|---|---|
| public_law | 법령, 조례, 고시 (저작권 보호 대상 아님) | O | O |
| kogl_type1 | 공공누리 1유형 (출처 표시) | O | O |
| kogl_type2 | 공공누리 2유형 (상업 이용 금지) | 연구용만 O | O |
| kogl_type3, kogl_type4 | 변경 금지 | **X** (가공이 변경에 해당할 수 있음) | O |
| article_24_2 | 저작권법 제24조의2 자유이용 (보도자료) | O. 사진 제외 | O |
| unrestricted | 공공데이터포털 "이용허락범위 제한 없음" | O | O |
| application_terms | AI Hub 같은 신청형. 약관 확인 전 | 약관 확인 후 결정 | 약관 확인 후 결정 |
| third_party_copyright | 사업자·협회·제조사 저작물 (EIASS 평가서, KEC 해설) | **X** | 메타데이터만 |
| paid_standard | KS, IEC 원문 | **X** | **X**. 번호와 제목만 |
| unknown | 확인 못 함 | **X** | **X** |

`contains_personal_info = true` 이고 `pseudonymized = false` 인 문서는 뷰에서 학습 X 로 나온다.

## 6. 계정 (검토 #14)

| 계정 | 권한 | 쓰는 곳 |
|---|---|---|
| `document_owner` | 테이블 소유, DDL | 마이그레이션만 |
| `document_writer` | source·document·image 쓰기 | 수집·적재 스크립트 |
| `document_ro` | 전부 읽기 | 학습 서버(A6000, 포트 5439), 연구원 |
| `reconcile_ro` | 연결 번호 컬럼만 읽기 | 매일 대조 작업 |

## 7. 처리 흐름

1. **수집**: 출처별 수집기가 원본을 객체 저장소에 올린다. `source.collection_run` 에 기록한다.
2. **등록**: 파일 해시를 계산한다. 같은 해시가 있으면 건너뛴다. `document.document` 나 `image.image` 에 한 행을 넣는다.
3. **본문 추출**:
   - PDF 와 HWPX 를 먼저 쓴다. 같은 게시물에 PDF 가 있으면 HWP 대신 PDF 를 받는다.
   - 구형 HWP 는 표가 깨지기 쉽다. 추출 결과에 `parse_quality` 를 남긴다.
   - 법령은 API 의 XML 을 그대로 쓴다.
4. **개인정보 처리**: 사업자 이름, 지번을 찾아 가린다.
5. **자르기**: 법령은 조·항·호, 보고서는 장·절 단위.
6. **임베딩**: `document.chunk_embedding` 에 넣는다 (모델을 정한 뒤).
7. **연결**: 시군구, 설비, 발전소를 `document.document_link` 에 적는다.
8. **대조**: 매일 대조 작업이 DB1, DB2 번호와 맞는지 확인한다 ([03](03-db2-design.md) 5절).

## 8. 크기 추정

| 항목 | 추정 | 근거 |
|---|---|---|
| 텍스트 원본 | 수십~수백 MB | 법령·정책 문서 분량 (조사 보고서 추정) |
| 조각 + 임베딩 | 수 GB | 조각 수십만 개 × 벡터 1,024~1,536차원 |
| 이미지 (남부 + AI Hub 71348·71923) | 약 80GB | 2.6만 장 이상. 041 6절 실측 |
| 이미지 (AI Hub 514 열화상 CCTV) | 원천 약 1,927GB | 별도 NAS CIFS 공유 폴더를 사용한다 (9절) |
| 정사영상 | TB 단위 | 보안 승인 후에만 |

DB 자체는 수 GB 수준이다. 큰 것은 객체 저장소의 원본 파일이다.

## 9. 정해야 할 것

1. ~~DB3 를 따로 둘지~~ → **따로 둔다** (2026-12-03).
2. ~~원본 파일 위치~~ → NAS 원본 전용. S3 API 계획과 현재 상태는 [041의 5절](041-db3-image-schema.md)에 기록한다.
3. **임베딩 모델.** 한국어 성능과 서버 GPU 상태를 같이 봐야 한다. 지금 서버 GPU 는 커널 문제로 꺼져 있다.
4. **API 키 신청 주체.** 법령 Open API 는 서버 IP 등록이 필요하고, AI Hub 는 내국인 본인 신청이다.
5. **AI Hub 514(산업시설 열화상 CCTV)** — 2026-12-21 수집 결정. 검증용 원천 222GB에 학습용 원천 1,705GB가 더 필요하다. [별도 NAS 수집기](05-migration-runbook.md#ai-hub-514-산업시설-열화상-cctv)를 구성했다. 다운로드는 계정 승인 대기 중이다.
