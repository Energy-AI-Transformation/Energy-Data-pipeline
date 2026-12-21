# 04-1. DB3 이미지 스키마

- 상태: 초안 (2026-12-03). 남부발전 결함 데이터 zip 1개와 AI Hub 71348 검증용 라벨 전체를 열어 보고 짰다.
- [04-db3-design.md](04-db3-design.md) 4-7, 4-8 의 `image.image`, `image.label` 을 이 문서가 대신한다.

## 1. 샘플에서 확인한 것

### 남부발전 태양광 결함 데이터

[남부발전 데이터 개방 페이지](https://www.kospo.co.kr/kospo/913/subview.do) 에서 `Jeju Tosan-1(1)_IR.zip` (8.8MB, 사진 9장)을 받았다. 신청은 필요 없다.

| 항목 | 값 | 스키마에 주는 뜻 |
|---|---|---|
| 묶음 단위 | zip 1개 = 발전소 1곳의 비행 1회. 이름에 발전소가 들어 있다 (`Jeju Tosan-1(1)`, `Hadong5(2)`, `Eumseong1`) | 비행(survey) 단위가 있다 |
| 라벨 | 폴더 이름: `비정상`, `패널 외` (그리고 `정상`) | 사진 단위 분류만 있다. 영역 좌표는 없다 |
| 파일 이름 | `DJI_20251107112308_0001_T.JPG`. `_T` 는 열화상 | 열화상과 RGB 짝을 `capture_key` (`DJI_20251107112308_0001`) 로 잇는다 |
| 원시 온도 | APP3 구간 655,382 바이트 = 640×512×2 바이트. DJI R-JPEG 이다 | 화소별 온도를 뽑을 수 있다. `is_radiometric` 컬럼 |
| EXIF·XMP | 촬영 시각(현지, UTC), GPS 33.3259/126.7798, 이륙점 기준 고도 47.5m, 짐벌 -89.9°, 기체 DJI M3T | 위치·시각·고도를 컬럼으로 둔다 |

같은 페이지의 `25년도 발전기 운영 라벨링 데이터.csv` 는 화력 발전기 운전 상태 표다. 태양광 이미지와 관계없어 넣지 않는다.

### AI Hub 71348 태양광 발전 현황 및 적지 분석

검증용(Validation) 라벨·메타데이터 zip 10개를 받았다. 2026-12-20에 검증용 SAR 134장도 NAS에서 확인했다. 2026-12-21 NAS 원본 ZIP 31개와 영상 64,202장의 이름·체크섬 대조를 마쳤다.

| 묶음 | 사진 수 | 라벨 | 영역 종류 |
|---|---|---|---|
| 발전현황 12cm 항공·드론 | 2,301 | Solar panel 7,072개 | polygon. area = Ground, Building |
| 발전현황 25cm 항공 | 2,362 | Solar panel 4,592개 | polygon. area = Building, Ground, Water |
| 발전현황 1m SAR 위성 | 134 | Solar panel 156개 | box. area = Land, Water |
| 적지분석 25cm Roof | 1,121 | Roof 6,002, Structure 374, Top 81 | polygon |
| 적지분석 25cm Top | 1,215 | Top 2,311, Structure 3,887, Roof 1,356 | polygon |

- 라벨 JSON: `objects[]` 에 `class_name`, `area`, `annotation_type` (polygon 또는 box), `points` (화소 좌표를 `[x1, y1, x2, y2, …]` 로 펼친 목록).
- 메타 JSON 의 `image_info`: 시군구 이름과 코드(`trget_ar_code` 41820), 촬영 연도, 해상도(12cm·25cm·1m), 영상 제공처(국토지리정보원, 한국항공촬영, SIIS).
- **메타 JSON 의 `ref_data` 에 발전소 이름·주소·용량·설치 유형이 있다.** 예: `광호태양광발전소1호`, `경기도 가평군 청평면 상천리 409번지`, 99.2kW, 지상설치형. 적지분석 묶음은 건물 주소만 있다.
- **GPS 좌표는 없다.** 위치는 주소와 시군구 코드뿐이다.

### 두 출처의 차이가 스키마에 주는 뜻

- 남부발전은 비행 하나가 발전소 하나다. AI Hub 는 사진마다 다른 발전소다.
- 그래서 "이 사진이 어느 설비를 찍었나"는 비행이 아니라 **사진에 붙인다.** 같은 설비를 여러 사진이 가리키므로, 설비 정보는 별도 테이블(`image.subject`)에 한 번만 둔다.
- AI Hub `ref_data` 의 주소와 용량은 DB2 `facility.solar_permit` 의 주소·용량과 맞대 연결할 수 있다.

## 2. 두 가지 모양을 비교했다

| | A. 사진 테이블 하나 + JSON | B. 설비 · 비행 · 사진 · 라벨 (채택) |
|---|---|---|
| 모양 | `image.image` 에 모든 정보, 출처별 차이는 JSON | `image.subject`, `image.survey`, `image.image`, `image.label` |
| 설비 연결 | 사진마다 반복. 같은 설비를 사진마다 다시 매칭 | 설비 1행에 한 번. 사진은 번호로 가리킴 |
| 열화상·RGB 짝 | JSON 안에서 찾음 | `capture_key` 로 바로 조인 |
| 다각형·상자 라벨 | JSON 에 섞임 | `image.label` 한 행 = 객체 하나 |

B 를 고른 이유: 설비 정보와 DB1·DB2 연결의 주인이 `image.subject` 하나다. 비행 정보의 주인은 `image.survey` 하나다.

## 3. 테이블

### 3-1. `image.subject` — 사진에 찍힌 설비나 건물

| 컬럼 | 뜻 | 예 |
|---|---|---|
| subject_id | 번호 | |
| subject_type | 종류 | solar_plant / building |
| name_raw | 원본 이름 | 광호태양광발전소1호 |
| address_raw | 원본 주소 | 경기도 가평군 청평면 상천리 409번지 |
| sigungu_code | 시군구 코드, 지금 체계로 바꾼 값 ([03](03-db2-design.md) 6-1) | 41820 |
| sigungu_code_raw | 원본 시군구 코드 | 41820 |
| capacity_kw | 원본 용량 | 99.2 |
| install_type | 설치 유형 | ground / building / floating |
| solar_permit_facility_id | DB2 인허가 설비 번호 (있으면) | |
| site_id | DB1 `catalog.site` 번호. **인허가 설비 번호가 없을 때만** 채운다 | |
| link_method | 연결 방법 | name_match / address_match / gps_nearest / manual |

같은 설비를 여러 데이터셋이 찍었으면 한 행을 같이 가리킨다.

- CHECK: `solar_permit_facility_id` 와 `site_id` 는 **둘 중 하나까지만** 채운다 (검토 #15). 설비 번호를 알면 발전소는 DB2 `solar_permit.site_id` 에서 따라온다. 같은 사실을 두 DB 에 적으면 어긋날 수 있다.
- 남부발전 발전소처럼 인허가 목록에서 못 찾은 우리 발전소만 `site_id` 를 직접 적는다.

### 3-2. `image.survey` — 비행 한 번 또는 데이터셋의 묶음 하나

| 컬럼 | 뜻 | 예 |
|---|---|---|
| survey_id | 번호 | |
| dataset_id | 출처 (→ `source.dataset`) | |
| survey_name | 원본 묶음 이름 | `Jeju Tosan-1(1)` / `VL_발전현황_12cm` |
| captured_on | 촬영일 (연도만 알면 그 해 1월 1일, `captured_precision` 으로 구분) | 2025-11-07 |
| captured_precision | 날짜 정밀도 | day / year |
| platform | 촬영 장비 | DJI M3T / 항공기 / SAR 위성 |
| image_provider | 영상 제공처 | 국토지리정보원 |
| split | 원본의 학습·검증 구분 | train / validation |

### 3-3. `image.image` — 사진 한 장

| 컬럼 | 뜻 | 예 |
|---|---|---|
| image_id | 번호 | |
| survey_id | 비행·묶음 (→ survey) | |
| subject_id | 찍힌 설비 (→ subject, 없으면 NULL) | |
| source_file_name | 원본 파일 이름 | `S2021SAB00038201` |
| storage_root, file_path | SeaweedFS 버킷 이름과 객체 키 | pv-images, `kospo_defect/Jeju Tosan-1(1)/비정상/DJI_..._T.JPG` |
| file_sha256 | 개별 영상의 SHA-256. 동일 내용 탐지와 무결성 검증 | |
| capture_key | 같은 순간 사진 묶음 키 | `DJI_20251107112308_0001` |
| modality | 종류 | infrared / rgb / aerial / sar |
| width_px, height_px | 크기 | 640, 512 |
| ground_resolution_m | 지상 해상도 | 0.12 / 0.25 / 1.0 / 드론은 계산값 |
| is_radiometric | 화소별 온도 포함 여부 | true |
| captured_at | 촬영 시각. DB1 과 같이 타임존 없는 KST (모르면 NULL). 원본이 UTC 만 주면 +9 해서 넣는다 | 2025-11-07 11:23:08 |
| lat, lon | 촬영 위치 WGS84 (모르면 NULL) | 33.3259, 126.7798 |
| altitude_rel_m | 이륙점 기준 고도 | 47.5 |
| gimbal_pitch_deg | 카메라 기울기 (-90 = 수직) | -89.9 |
| metadata | 나머지 EXIF·XMP 나 메타 JSON 원본 | |
| license_type_override | 이 사진만 출처 기본값과 다를 때 (보통 비움, [04-db3-design.md](04-db3-design.md) 5절) | |

- 유일키: `(storage_root, file_path)`, `(survey_id, source_file_name)`. AI Hub 원본에서 서로 다른 이름의 동일 SHA-256 영상 24쌍을 확인하여 SHA-256은 일반 인덱스로 변경했다. 원본 이름과 라벨을 모두 보존한다. IR/RGB 짝은 `(survey_id, capture_key, modality)` 도 유일하다 (capture_key 가 있을 때).
- 학습 사용 여부는 저장하지 않는다. `image.usage` 뷰가 라이선스 규칙으로 계산한다.

### 3-4. `image.label` — 라벨 한 개 (객체 하나 또는 사진 전체 분류 하나)

| 컬럼 | 뜻 | 예 |
|---|---|---|
| label_id | 번호 | |
| image_id | 사진 | |
| label_class | 통일한 분류 | 아래 표 |
| label_class_raw | 원본 표기 | `Solar panel`, `비정상` |
| region_type | 영역 종류 | image (사진 전체) / polygon / box |
| region_points | 화소 좌표 `[x1, y1, x2, y2, …]` (image 면 NULL) | |
| attributes | 원본 부가 속성 (JSON) | `{"area": "Building"}` |
| label_source | 누가 붙였나 | dataset_original / model / manual |

`label_class` 통일표 (지금 확인한 값만):

| label_class | 원본 | 출처 |
|---|---|---|
| solar_panel | Solar panel | AI Hub 71348 발전현황 |
| roof | Roof | AI Hub 71348 적지분석 |
| rooftop_structure | Structure | AI Hub 71348 적지분석 |
| rooftop_top | Top | AI Hub 71348 적지분석 |
| panel_normal | 정상 | 남부발전 |
| panel_defect | 비정상 | 남부발전 |
| not_panel | 패널 외 | 남부발전 |

AI Hub 71923 결함진단 라벨은 승인 후 형식을 보고 이 표에 더한다.

## 4. 연결 그림

```
source.dataset ─< image.survey ─< image.image ─< image.label
                                        │  └─ capture_key 로 열화상 ↔ RGB 짝
                                        └─> image.subject ─┬─ site_id ··········· DB1 catalog.site (번호만, 매일 대조)
                                                           └─ solar_permit_… ··· DB2 facility.solar_permit (번호만)
 image.captured_at ··· DB1 timeseries (같은 시각의 발전량·일사량)
```

## 5. 적재 방식

### 5-1. 원본 저장과 이미지 검색

**2026-12-03 기획 결정**

- 원본은 S3 호환 객체 저장소의 `pv-images` 버킷에 둔다. 문서 원본은 `pv-documents`를 쓴다. DB3의 `storage_root`와 `file_path`는 버킷 이름과 객체 키다. [DB3 설계](04-db3-design.md)의 PostgreSQL 16은 설비, 촬영 묶음, 이미지 메타데이터, 라벨을 관리한다. pgvector는 임베딩 검색을 위한 확장이다.
- A6000은 DB3에서 사진을 고르고 S3 API로 파일을 읽는다. 객체 저장소 데이터 위치로 NAS iSCSI `/mnt/iscsi/object-store/`가 제안됐다. S3 API는 LAN 9000, 관리 화면은 로컬 9001, 계정은 적재용과 학습용 읽기 계정을 분리하는 안이다. MinIO, SeaweedFS, Garage 등 엔진은 도입 전 비교 대상이다.
- 11월 위성영상 보관 검토안(제안 1 NAS 배열 파일, 제안 2 Parquet·SQLite 카탈로그, 제안 3 MinIO·COG)은 GK2A와 Himawari를 다룬다. AI Hub 71348 이미지 저장소 엔진을 정한 문서로 해석하지 않는다.

**2026-12-20 SeaweedFS 채택과 운영 상태**

- NAS `/mnt/iscsi/pv-images/.seaweedfs/`에 객체와 인덱스를 함께 둔다. `pv-images` 버킷에는 71348 검증용 SAR 134장으로 초기 검증했고, 2026-12-21 전체 64,202장 적재기를 실행했다. [운영 절차](05-migration-runbook.md#seaweedfs-이미지-저장소)를 따른다.

- 원본 이미지, 라벨, 다운로드 중인 tar와 분할 파일, 압축 해제 작업은 모두 NAS iSCSI의 `/mnt/iscsi/pv-images/` 아래에 둔다. 로컬 디스크와 /tmp에는 원본을 쓰지 않는다. 마운트가 없거나 읽기 전용이면 수집을 중단한다.
- DB3에는 메타데이터, 출처, 이미지별 SHA-256과 라벨 좌표를 둔다. 프로젝트의 `data/pv_image/aihub_71348/`에는 학습·검증용 메타데이터 ZIP 각 5개, SHA256SUMS와 sar_manifest.csv가 있다. 사진 선택과 이용 조건 판정은 DB3에서 한다.
- 한 번 받는 정적 자료다. Prefect에 반복 일정을 만들지 않는다. S3는 호스트의 `127.0.0.1:9000`에서만 서비스한다. A6000에 계정이나 네트워크 접근을 제공하지 않았다.

### 5-2. 경로 규약

`s3://<storage_root>/<file_path>`가 개별 영상이다. 예를 들어 `s3://pv-images/aihub_71348/Validation/sar/S2021SAD44510118.tif`를 읽는다. ZIP은 `/mnt/iscsi/pv-images/<metadata.archive_path>`에서 별도로 보존한다. AI Hub 71348은 `aihub_71348/` 아래 Training, Validation, Other 디렉터리로 나눈다. ZIP 내부 파일은 `metadata.archive_member`의 이름으로 읽는다. 선두 슬래시는 ZIP 항목명의 일부다. 디스크 경로로 쓰지 않는다. `file_sha256`은 개별 영상의 해시이며 초기 11개 ZIP 해시는 Validation/SHA256SUMS, 추가분은 SHA256SUMS.downloaded에서 확인한다.

### 5-3. 처리 단계

1. 71348은 NAS 전용 수집기를 사용한다. iSCSI 마운트 확인 후 NAS의 .partial 디렉터리에 ZIP을 직접 조립한다. 로컬로 대체하지 않는다.
2. 압축 무결성, 메타·라벨과 원본 파일명의 일치, 해시를 확인한다. 검증용 SAR은 압축을 풀지 않고 읽는다.
3. `ops/sql/next/register_71348.sql`로 DB3에 출처를 등록한다. `uv run --offline --script ops/sql/next/load_aihub_71348.py`로 NAS ZIP에서 영상을 메모리로 읽어 병렬 업로드한다. 객체의 SHA-256 읽기 대조를 마친 묶음마다 DB3에 원본 이름, 메타데이터, 라벨을 트랜잭션으로 등록한다. 동일 객체 경로와 묶음별 원본 이름의 중복을 금지한다. 승인 이력과 사용 조건은 분리한다. 약관 검토 전 학습·검색 허용 값은 모두 거짓이다.
4. 이름과 주소가 불완전한 설비는 성급히 합치지 않는다. SAR의 설비 원문은 metadata.ref_data에 보존한다. 설비와 인허가 연결은 후속 검증 대상이다.

### 5-4. 출처별 파서가 읽는 것

| 출처 | survey | subject | image | label |
|---|---|---|---|---|
| 남부발전 | zip 이름 1개 = 1행. 촬영일은 사진 EXIF 최소값 | zip 이름의 발전소 (`Hadong5` → 하동). 이름 대응표를 손으로 만든다 (약 60곳) | 파일마다. EXIF·XMP 에서 시각, GPS, 고도, 짐벌. `_T`/`_V` 를 떼어 `capture_key` | 폴더 이름 1개 = 사진 전체 분류 1행 |
| AI Hub 71348 | zip 1개 = 1행 (묶음 이름, 해상도, Training/Validation) | 메타 JSON `ref_data` 의 이름·주소·용량·설치 유형. 같은 이름+주소는 한 행 | 원천 `.tif` 와 라벨 `.json` 은 이름이 1:1 로 같다 (SAR 134개로 확인). 위치는 없다 | 라벨 JSON `objects[]` 하나 = 1행. polygon·box 좌표는 그대로 |
| AI Hub 71923 | 승인 후 확인 | | | |

확인한 AI Hub 71348 검증 SAR 표본에는 지리 좌표(GeoTIFF 태그)가 없다. 64,202개 메타데이터 기준 12cm 영상 20,709장은 1024×1024, 나머지 43,493장은 512×512다. 그래서 사진 위치는 `subject` 주소를 지오코딩해서만 얻는다.

### 5-5. 설비 연결 (5단계)

1. `subject.address_raw` 를 지오코딩한다. 인허가 설비 지오코딩에 쓴 `pipeline/fetch_data/pv_facility/geocode.py` 와 같은 캐시를 쓴다.
2. DB2 `facility.solar_permit` 중 **100m 안**이고 **용량 차이 10% 안**인 설비를 고른다.
3. 후보가 하나면 연결한다 (`link_method = address_match`). 둘 이상이거나 없으면 비워 두고 목록으로 뽑는다.
4. 남부발전 비행은 GPS 가 있으므로 사진 위치의 중앙값으로 같은 방법을 쓴다 (`gps_nearest`). DB1 `catalog.site` 도 같은 방법으로 붙인다.

### 5-6. 코드 위치 (제안)

`pipeline/fetch_data/pv_image/`
- `download.py`: 남부발전 링크 목록 받기, AI Hub 는 `aihubshell` 호출
- `manifest_kospo.py`, `manifest_aihub_71348.py`: 출처별 파서. 매니페스트 4개를 쓴다
- `load.py`: 매니페스트를 DB3 에 넣는다 (DB3 생긴 뒤)

## 6. 받을 자료와 상태 (71348은 2026-12-20 확인)

| 출처 | 양 | 상태 |
|---|---|---|
| 남부발전 결함 데이터 | zip 약 120개, 크기를 읽은 것만 7.1GB (52개는 크기 미확인). 사진 26,202장 | 바로 받을 수 있음 |
| AI Hub 71348 현황·적지 분석 | 라벨·메타 약 70MB, 원천 이미지 약 57GB (학습 53GB + 검증 4GB) | 12월 3일 승인 기록. 검증용 라벨·메타 각 7,133개, 학습용 각 57,069개. 원천 31개 ZIP 다운로드 완료 |
| AI Hub 71923 결함진단 멀티모달 (태양광만) | 라벨 약 27MB, 원천 약 13GB | 신청함, 아직 승인 전 (다운로드 거부) |
| AI Hub 514 산업시설 열화상 | 원천 ZIP 21개 약 1,927GB, 라벨 ZIP 21개 약 320MB | 2026-12-21 계정 승인 필요. 파일 0/42개 |

71348 다운로드는 [NAS 전용 수집기](../ops/scripts/download_aihub_71348.py)가 맡는다. 저장소 루트 `.env`에서 `ai_hub`를 읽고 인증 요청에만 사용한다.

## 7. 정해야 할 것

1. ~~원본 이미지 위치~~ → NAS 전용. 12월 20일 SeaweedFS로 확정. 원본 ZIP과 개별 객체를 같은 NAS에 보관한다.
2. 열화상 원시 온도를 미리 뽑아 둘지, 학습할 때 뽑을지.
3. ~~AI Hub 설비 연결 방법~~ → 주소 지오코딩 + 100m·용량 10% 조건 (5-5절).
4. AI Hub 514는 [별도 NAS 공유 폴더](05-migration-runbook.md#ai-hub-514-산업시설-열화상-cctv)에 수집한다. DB3의 infrared와 rgb는 사용 가능하다. image.subject는 발전소·건물만, image.label은 태양광·옥상 분류만 허용한다. 승인 후 라벨을 확인하기 전까지 변전소와 부품 분류를 임의 매핑하지 않는다.
