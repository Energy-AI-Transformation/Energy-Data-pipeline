# 천리안 2A 표면도달일사량 저장 설계 검토

2026-12-21 기상청 AI-DSR 자료 명세와 기존 DB1·DB2·DB3, NAS 용량을 대조했다. 지점 조회 API는 활용 신청 후 HTTP 200 응답과 2019-07-25 자료 제공을 확인했다. NetCDF 다운로드, 격자 CSV, 파일 목록은 HTTP 403 상태다. 정시 지점 자료 수집을 DB1에 적용하고 원본 응답은 기상 NAS에 저장한다. 전체 격자 저장과 DB2 격자 매핑·DB3 원본 파일 카탈로그는 실제 NetCDF를 확보한 후 확정한다.

## 자료와 수집 범위

| 항목 | 내용 |
|---|---|
| 원천 | 기상청 천리안위성 2A호 AI 기반 표면도달일사량(AI-DSR) |
| 범위 | 한반도 및 주변 영역, 2km 간격, 900 × 900 격자 |
| 값 | 1시간 누적 전천일사량(MJ/m²), CNN 산출물 |
| 보유 시작 | 2019-07-25 00:00 UTC |
| 주기 | 첨부 명세는 2023-06-26 05 UTC까지 1시간, 이후 30분 간격. 웹 개요에는 정시 기준 10분 간격 기재 |
| 원본 권장 형식 | NetCDF4 |
| 원본 이름 예 | `gk2a_ami_le2_ai-dsr_ko020lc_202608092200.nc` |

먼저 지점 조회 API의 정시 자료를 수집하여 기존 DB1 발전량·AWS 시간자료와 시간 해상도를 맞춘다. 30분 또는 10분 간격 파일은 1시간 누적값의 시간창이 중첩될 수 있다. 실제 시간창 정의를 확인하기 전에는 이 값들을 합산하지 않는다.

참고 자료

- [기상청 천리안 2A 지점 조회 API](https://apihub.kma.go.kr/specialApiList.do)
- [AI-DSR 산출물 소개](https://apihub.kma.go.kr/getAttachFile.do?fileName=ai_dsr_info.pdf)
- [기상청 일사량 격자 조회와 다운로드 API](https://apihub.kma.go.kr/apiList.do?seqApi=971&seqApiSub=983)
- [격자 투영법](https://apihub.kma.go.kr/getAttachFile.do?fileName=ai_dsr_map_info.pdf)
- [천리안 2A 신규 파일 목록·다운로드 API](https://apihub.kma.go.kr/apiList.do?seqApi=6&seqApiSub=271)

## 운영 수집 대상과 좌표

DB1의 `catalog.site`와 `research.unit`을 기준으로 태양광 발전소 42곳, 호기 85기를 선택했다. 과거 88기 기준에서 풍력과 기타 발전원을 제외하고 현재 태양광 전체를 조회한다. DB2 FDW의 발전소 66곳 좌표는 DB1과 일치하며 태양광 위치는 공식 확인 3곳, 부지 추정 대표점 28곳, 추정 좌표 11곳이다. Orca 병렬 검토로 두 투영법을 비교해 발전소별 후보 좌표와 우선 검토 대상을 정리했다.

- [호기별 태양광 대상 85기](042-gk2a-solar-targets.csv)
- [전체 발전소 위치 및 잠정 격자 검토표](042-gk2a-grid-candidates.csv)

태양광 42곳 중 18곳은 위치 확인 우선 대상이며 10곳은 잠정 격자경계에서 100m 이내에 있다. 실제 원본 격자 기준과 발전소 위치가 확인될 때까지 현재 대표점을 요청 좌표로 사용하고 날짜별 요청 좌표를 보관한다. 지점 API의 반환 좌표는 요청 위치에 대한 표기이며 실제 격자 인덱스는 제공하지 않는다. 동일 후보 격자로 추정되는 발전소도 각각 요청한다.

## 전체 격자 저장 방식

정시를 포함하는 2019-07-25~2026-12-21 기간은 약 64,955개 시각이다. 900 × 900개의 float32 값만 계산한 크기는 다음과 같다.

| 파일 선택 | 시각 수 추정 | 비압축 일사 배열 크기 |
|---|---:|---:|
| 정시만 | 64,955 | 196 GiB |
| 2023-06-26 이후 30분 간격 가정 | 95,536 | 288 GiB |
| 2023-06-26 이후 10분 간격 가정 | 217,860 | 657 GiB |

NetCDF 압축, 결측 분포, 좌표 배열 및 부가 변수가 실제 파일 용량을 결정한다. 파일 목록의 바이트 수와 표본 파일을 확인한 후 대상 기간을 확정한다. 정시 전체 격자를 SQL 행으로 펼치면 약 526억 행이므로 원본 배열 형식을 보존한다.

2026-12-21의 저장 장치 여유 공간은 이미지용 iSCSI 약 181 GiB, 기존 기상 NAS 공유 폴더 약 3.1 TiB다. AI Hub 영상 적재의 잔여 용량까지 감안하면 현재 iSCSI에서 전체 위성 격자 보관 여유를 확정할 수 없다.

| 방식 | 장단점 |
|---|---|
| **기상 NAS의 원본 NetCDF + DB3 파일 카탈로그** | 현 저장 공간을 활용한다. 날짜별 원본을 그대로 보존하며 다운로드 복구와 출처 확인이 간단하다. 초기 권장 |
| SeaweedFS의 전용 raster 버킷 | 기존 S3 읽기 인터페이스로 학습 파일을 쉽게 제공한다. 충분한 추가 스토리지 확보 후 선택 |
| 월 단위 Zarr 파생 배열 | 장기간 시공간 패치 학습의 접근을 줄인다. 반복 학습 시 표본으로 NetCDF와 읽기 속도, 추가 용량을 비교한 후 결정 |

원본은 기상 NAS 전용 경로를 활용하는 안으로 검토한다. 예시 상대 경로 `satellite/gk2a/ai-dsr/ko/2019/07/25/gk2a_ami_le2_ai-dsr_ko020lc_201907250000.nc`. UTC 원본 파일명은 그대로 보존하고 로컬 디스크에 원본이나 다운로드 임시 파일을 만들지 않는다. 기존 71348 사진의 SeaweedFS 객체와 라벨 카탈로그는 그대로 사용한다. 신규 raster 파일을 객체 저장소로 관리하기로 확정할 경우 동일한 논리 키를 S3에서 참조한다.

## DB별 역할과 권장 키

### DB3 원본 파일 카탈로그

기존 `source.dataset`, `source.collection_run`을 재사용한다. 원본 관측 격자는 별도 `raster.asset`에 등록한다. 일반 사진의 `image.image`에 있는 촬영 묶음과 패널 라벨 규약을 그대로 적용하지 않는다.

| 필드 | 타입 및 제약 |
|---|---|
| raster_id | bigint identity PK |
| dataset_id | int FK → source.dataset |
| product_code | text, 예: ai-dsr |
| grid_code | text, DB2 격자 정의의 논리 ID |
| source_at | timestamptz, 원본 UTC 기준시각 |
| storage_root, file_path | text, UNIQUE 쌍. NAS 공유명 또는 S3 버킷과 상대 키 |
| file_sha256 | text, 64자리 SHA-256 검증 |
| bytes | bigint, 양수 |
| metadata | jsonb, 원본 파일명·NetCDF 변수 속성·투영법·시간창·결측·스케일 정보 |

`UNIQUE(dataset_id, product_code, grid_code, source_at)`으로 중복 다운로드를 방지한다. 원본 파일이 확정되고 해시를 확인한 뒤 메타데이터를 등록한다. 같은 키의 내용이 변경된 경우 원본과 개정 자료의 식별 정책을 먼저 정한다. 기존 문서 writer·reader 권한을 raster 스키마에도 필요한 범위만 추가한다.

### DB2 공간 격자와 발전소 매핑

`map.weather_grid_definition`은 격자 정의 한 건을 관리한다. PK는 `grid_code`이며, 해상도, nx·ny, 투영법(WKT 또는 PROJ 정의), 행·열 방향, 좌표 원점, 격자 버전 및 영역을 기록한다. 81만 격자의 폴리곤을 모두 만들 필요는 없다.

`map.site_weather_grid`는 `(site_id, grid_code)`를 PK로 두고 `grid_code`를 격자 정의에 FK로 연결한다. `site_id`는 DB1의 site 번호이며 기존 `from_timeseries.site_geom` FDW로 대조한다. ix·iy는 integer, 1~900 범위를 검사한다. 매핑에 사용한 원본 발전소 좌표와 계산 방법을 함께 보존하고 좌표가 정정되면 재계산한다.

공식 도면의 Lambert Conformal 투영 기준은 중심 경도 126°E, 중심 위도 38°N, 표준위선 30°N·60°N 및 지구반경 6371.00877km다. 도면의 네 모서리 좌표를 PostGIS에서 시험했다.

- 도면에 명시된 구면 반경 모델로 변환하면 모서리에서 약 1.7~2.7km의 동서 차이와 최대 약 2.4km의 남북 차이가 있었다.
- WGS84 타원체 LCC로 변환하면 모서리 좌표는 명시된 ±899,000m에 0.06m 이내로 일치했다.
- 기존 DB1 발전소 66개를 두 후보로 대조한 결과 23개(태양광 42개 중 16개)의 격자 번호가 달랐다. WGS84 후보는 66개 발전소에 고유 격자 51개, 태양광 42개에 40개를 할당했다.

이 결과는 도면과 PostGIS 수치 대조이며 확정 매핑은 아니다. 실제 NetCDF의 좌표변수, grid_mapping, 투영 파라미터와 모서리·행 방향을 확인해야 한다. 발전소 좌표를 단순 위경도 2km 간격으로 반올림하지 않는다.

### DB1 발전소별 시간 일사량

운영 테이블은 `timeseries.solar_irradiance_1h`다. `ops/sql/next/solar_irradiance_1h.sql`과 DB1 부트스트랩에 반영했다.

| 필드 | 타입 및 제약 |
|---|---|
| site_id | int FK → catalog.site |
| ts | timestamp without time zone, KST 정시 |
| ghi_mj_m2 | real, 누적 일사량. 원본 결측은 NULL |
| source_at | timestamptz, 원본 기준시각 |
| raster_id | bigint, DB3 raster.asset의 논리 참조 |
| source_kind | text, `point` 또는 `raster`, `point`면 raster_id는 NULL |

PK는 `(site_id, ts)`다. 같은 시간·발전소의 호기가 여러 개여도 일사량은 site 단위로 한 번만 저장한다. 1시간 누적 전천일사량의 시간 평균 복사 전력은 연구 뷰에서 `ghi_mj_m2 * 1000000 / 3600` W/m²로 계산한다. 원본 시간창과 시각 라벨의 의미를 확인해 DB1의 발전량 구간 시작 규칙에 정렬한다. 원본 관측시각은 별도 보관하며 임의로 1시간을 이동하지 않는다.

`catalog.solar_point_day`의 PK `(site_id, source_day)`로 UTC 날짜별 24시각 적재 이력을 관리한다. 실제 요청 위도·경도, NAS 상대 경로, 응답 SHA-256 및 결측 건수를 보존한다. `research.solar_irradiance_1h`는 site 단위, `research.unit_solar_irradiance_1h`는 호기 단위 조회를 제공한다. 정시 전체 기간의 태양광 발전소 42개에는 약 273만 행이 필요하다. 인허가 시설 전부를 시간별로 복제하면 자료량이 크게 늘므로 동일 격자의 원본 배열을 필요할 때 추출한다.

## 지점 API 운영 수집

Prefect `GK2A solar hourly collection/gk2a-solar-hourly`에서 2019-07-25 UTC부터 과거 날짜순으로 수집한다. `pipeline/prefect_flows/solar_irradiance_flow.py`는 한 지점에 `tm1=YYYYMMDD0000`, `tm2=YYYYMMDD2300`, `int=60`으로 24개 정시 값을 요청한다. 응답의 UTC 원본 시각과 KST 시각의 관계, 요청 좌표, 단위와 값 개수를 검사한다. API는 값의 소수 첫째 자리까지 반환하며 `nan`은 NULL, 야간 0은 유효한 값으로 적재한다.

6개 비동기 연결로 조회한 후 날짜별 응답 원문을 기상 NAS `satellite/gk2a/ai-dsr/points/YYYY/MM/YYYYMMDD.json`에 기록하고 DB1의 행과 이력을 한 트랜잭션으로 완료한다. 일부 요청이 실패하면 성공한 응답을 NAS에 보존하여 재시도할 때 재사용한다. Prefect는 일시적 실패 시 60초 후 최대 2회 자동 재시도한다. UTC 날짜 순서, `(site_id,ts)` PK, 수집 이력과 세션 잠금으로 반복 실행 시 중복을 방지한다. NAS 마운트가 확인되지 않으면 수집을 중단한다.

매시간 45분에 최대 3일(42곳 기준 일일 약 3,024회)을 처리해 동일 인증키로 운영 중인 AWS 전국 정시자료 수집과 한도를 배분한다. 2026-12-21 첫 수집에서 2019-07-25 UTC의 1,008행 및 NAS 응답 42건 적재에 성공했다. 전체 과거 기간은 이 호출량 기준 약 38일이 소요된다.

발전량 예측에서는 예측 발행시각 이후의 일사량 실측 자료가 특징량에 들어가지 않도록 가용 시점을 관리한다. 원본의 누적 시간창을 확인하기 전에는 KST 변환 외에 자료 시각을 이동하지 않는다.

## 전체 격자 수집기 운영안

1. 승인 후 신규 파일 목록 API에서 날짜별 실제 파일명, 제공 주기, 용량을 읽는다. 정시 표본 중 낮, 밤, 과거(2019년 시작 및 2023년 변경 경계)를 확인한다.
2. 원본 NetCDF 헤더의 시간, 좌표 배열·CF 속성, 단위, scale_factor/add_offset, 결측값, 데이터 타입을 검증한다. 실제 압축 저장 용량을 산정하고 저장 경로를 결정한다.
3. Prefect에서 날짜·시각순 대상 목록을 만들고 제한된 동시성으로 NAS에 비동기 다운로드한다. 임시 파일도 NAS에 기록한다. 유효 NetCDF와 SHA-256 확인 후 이름을 확정한다.
4. 파일별 DB3 카탈로그를 갱신한다. DB2의 발전소 매핑으로 해당 격자값을 추출한 뒤 DB1 시간순 배치로 적재한다. 파일과 DB3·DB1 작업 순서를 기록하여 중단 후 이미 검증된 파일을 다시 요청하지 않고 재개한다.
5. 일일 호출 및 다운로드 용량 한도를 고려한다. 기상청 일반회원 한도는 20,000회·5GB/일이다. 이미 운영 중인 AWS 수집과 동일 키의 용량을 공유한다. 정시 파일 크기가 3MB라면 다운로드만 약 1,600개/일 규모이므로 과거 대량 적재에 [대용량 API 신청](https://apihub.kma.go.kr/notice.do?seqNotice=23)을 검토한다.

전체 격자 API의 실제 권한과 파일을 확인한 뒤 DB2 매핑 및 DB3 원본 카탈로그 스키마·저장 경로를 확정한다.

## 최신 정시 수집

`hourly-weather-live` 배포는 매시 15분 KST에 현재 및 직전 정시의 태양광 발전소 지점 값을 조회한다. 원본 응답은 NAS `satellite/gk2a/ai-dsr/live/YYYY/MM/YYYYMMDDHHMM.json`에 보존한다. DB1 시간값의 PK로 이미 적재한 지점을 확인한다. 일 단위 과거 수집 이력 `catalog.solar_point_day`는 완전한 UTC 날짜를 검증한 경우에만 갱신하므로 과거 백필은 계속 진행된다.
