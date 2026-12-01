# 전기사업허가 현황 기준 UI/DB 전환 PRD v1
## RPS 발전소현황 대체 + 시군구/용량구간별 비교 체계 구축

> 작성일: 2026-03-24
> 목적: 현재 프론트와 일부 집계에서 사용 중인 `RPS 발전소현황` 축을 `전기사업허가 현황` 축으로 교체하고, `pv_facility`와 동일 모집단 기준 비교가 가능하도록 DB/API/UI를 재구성한다.

---

## 1. 배경

현재 시스템에는 서로 다른 두 종류의 집계가 섞여 있다.

1. `pv_facility`
- data.go.kr 기반 개별 설비 데이터
- 전기사업허가 계열 상세 데이터
- 현재 DB 기준:
  - 전체 119,558건
  - 좌표 보유 114,840건
  - 정상가동 111,155건

2. `recloud RPS 발전소현황`
- 시군구별 집계 데이터
- 현재 적재 테이블: `rps_utilization`
- 현재 합계: 195,486개소

3. `recloud 전기사업허가 현황`
- 시군구별 허가/사업개시 집계 데이터
- 이번에 수집한 CSV 기준:
  - 허가 총계 270,936
  - 사업개시 총계 171,332

문제는 `pv_facility`와 `RPS 발전소현황`은 같은 모집단이 아니라는 점이다.
그런데 현재 UI와 일부 비교는 사실상 이 둘을 같은 축처럼 사용하고 있다.

---

## 2. 문제 정의

### 2.1 현재 문제

현재 프론트에서 "발전소현황"처럼 보이는 값은 사용자가 해석하기에
`pv_facility`와 같은 모집단처럼 보이지만, 실제로는 일부 화면/지도 집계가 `RPS` 축을 사용한다.

이 상태에서는 다음 비교가 모두 왜곡된다.

- `pv_facility` 개별 설비 수 vs 시군구 집계 수
- 시군구별 누락 설비 수 추정
- 용량구간별 커버리지 비교
- 실제 상세좌표 부족분 계산

### 2.2 목표

모든 비교의 기준축을 `전기사업허가 현황`으로 통일한다.

구체적으로는:
- UI의 집계 표현을 `발전소현황`이 아니라 `전기사업허가 현황`으로 교체
- 시군구 집계 기준 테이블을 `RPS`가 아니라 `recloud 전기사업허가 현황`으로 교체
- `pv_facility`와 같은 기준에서 시군구별/용량구간별 비교 가능하도록 뷰를 재구성

---

## 3. 왜 RPS 발전소개수가 사업개시보다 더 클 수 있는가

이 부분은 이상한 현상이 아니라 모집단 정의 차이로 설명된다.

### 3.1 관측된 수치

공통 시군구 코드 기준 합계:
- `recloud 전기사업허가 사업개시 총계`: 169,719
- `recloud RPS 발전소 개소수`: 195,486
- 차이: 25,767

### 3.2 해석

RPS 발전소개수가 사업개시보다 큰 주된 이유는 다음과 같다.

1. **모집단이 다르다**
- 전기사업허가 현황은 전기사업법상 허가/사업개시 축이다.
- RPS 발전소현황은 REC/RPS 설비확인 축이다.
- 따라서 동일 분모가 아니다.

2. **자가소비용/비사업용 설비 포함 가능성**
- RPS/설비확인 축에는 사업용 외 설비가 포함될 수 있다.
- 반면 전기사업허가 축은 본질적으로 허가/사업개시 신고 단위다.

3. **집계 단위 차이 가능성**
- RPS는 설비확인 단위, 허가 데이터는 허가/사업개시 단위라서 1:1 대응이 아닐 수 있다.
- 같은 부지/사업장도 시스템별로 분할 집계 방식이 다를 수 있다.

4. **기준 시점 차이**
- RPS 최신 집계 시점과 허가/사업개시 집계 시점이 완전히 일치하지 않을 수 있다.

즉 `RPS > 사업개시`는 충분히 발생 가능하며, 이것이 바로 `RPS`를 `pv_facility`의 직접 비교 기준으로 쓰면 안 되는 이유다.

---

## 4. 전환 원칙

### 4.1 기준축

앞으로 비교의 기준축은 아래처럼 고정한다.

1. 상세 설비 데이터 기준
- `pv_facility`

2. 시군구 총량 비교 기준
- `recloud 전기사업허가 현황`

3. 복원/누락 추정 기본축
- 우선 `사업개시` 기준
- 필요 시 보조적으로 `허가` 기준 병행

### 4.2 운영 원칙

- `RPS`는 즉시 삭제하지 않는다.
- 다만 메인 UI 기준지표에서는 내린다.
- `RPS`는 보조 검증 또는 참고용 레이어로만 유지한다.

---

## 5. DB 변경 설계

### 5.1 신규 테이블

신규 테이블: `recloud_license_status`

역할:
- recloud 전기사업허가 현황 CSV 원본 적재
- 수집 시점 이력 보존
- 최신 스냅샷/비교 뷰의 원천 테이블

권장 컬럼:
- `id` SERIAL PK
- `collected_at` DATE NOT NULL
- `sido_code` VARCHAR(5)
- `sido_name` VARCHAR(20)
- `query_code` VARCHAR(10)
- `query_name` VARCHAR(50)
- `query_type` VARCHAR(20)
- `source_code` VARCHAR(10)
- `source_name` VARCHAR(50)
- `area2_term` VARCHAR(50)
- `engy_1_tot` INTEGER
- `engy_2_tot` INTEGER
- `permit_cnt_1` INTEGER
- `report_cnt_1` INTEGER
- `permit_cnt_2` INTEGER
- `report_cnt_2` INTEGER
- `permit_cnt_3` INTEGER
- `report_cnt_3` INTEGER
- `permit_cnt_4` INTEGER
- `report_cnt_4` INTEGER
- `created_at` TIMESTAMPTZ DEFAULT NOW()

중요 포인트:
- `source_code`를 실제 행정코드 기준키로 본다.
- `query_code`는 API 호출 코드, `source_code`는 원래 시군구 코드다.
- 군위군 같은 코드보정 케이스를 안전하게 처리하기 위함이다.

### 5.2 신규 최신본 뷰

신규 뷰: `mv_recloud_license_latest`

역할:
- 가장 최근 `collected_at` 기준 1회분만 노출
- UI/API/비교 쿼리에서 직접 참조하는 최신 스냅샷

핵심 컬럼:
- `sig_cd` = `source_code`
- `sig_kor_nm`
- `permit_total` = `engy_1_tot`
- `report_total` = `engy_2_tot`
- `permit_cnt_1..4`
- `report_cnt_1..4`

### 5.3 신규 비교 뷰

신규 뷰: `mv_sigungu_permit_compare`

역할:
- `recloud 전기사업허가 현황`과 `pv_facility`를 동일 시군구/용량구간 기준으로 비교

포함 컬럼:
- 행정정보
  - `sig_cd`, `sig_kor_nm`

- recloud 기준
  - `permit_total`
  - `report_total`
  - `permit_cnt_1..4`
  - `report_cnt_1..4`

- pv_facility 기준
  - `pv_total`
  - `pv_active`
  - `pv_active_with_coord`
  - `pv_no_coord`
  - `pv_capacity_total_kw`

- pv_facility 용량구간별
  - `pv_total_bin_1..4`
  - `pv_active_bin_1..4`
  - `pv_active_coord_bin_1..4`

- 차이값
  - `missing_active_total = report_total - pv_active`
  - `missing_active_coord = report_total - pv_active_with_coord`
  - `missing_bin_1..4 = report_cnt_n - pv_active_bin_n`

### 5.4 용량구간 정의

recloud 구간과 동일하게 맞춘다.

- bin1: `< 100kW`
- bin2: `100kW <= x < 500kW`
- bin3: `500kW <= x < 1000kW`
- bin4: `>= 1000kW`

---

## 6. ETL 변경 설계

### 6.1 신규 적재 스크립트

신규 스크립트:
- `etl/load_recloud_license.py`

역할:
- `research/data/exports/recloud/recloud_license_latest.csv` 또는 timestamped CSV를 읽음
- `recloud_license_status`에 적재
- 최신 수집일 기준으로 뷰 refresh

### 6.2 적재 정책

1. 원본 CSV는 파일로 보존
2. DB는 수집일 단위 append 적재
3. `mv_recloud_license_latest`는 최신 수집일만 노출
4. `mv_sigungu_permit_compare`는 refresh 시 재계산

---

## 7. API 변경 설계

### 7.1 유지할 것

`/api/v1/stats/summary`의 기본 PV 집계는 계속 `pv_facility`에서 읽는다.
이 값 자체는 틀리지 않다.
다만 프론트에서의 의미 표기를 바꿔야 한다.

### 7.2 변경할 것

1. 시군구 코로플레스용 summary source
- 현재 `mv_sigungu_summary`는 `RPS` 컬럼을 포함한다.
- permit 기준 비교가 필요하면 `mv_sigungu_permit_compare` 또는 새 summary view를 사용한다.

2. 신규 비교 API 추가 권장
- 예: `/api/v1/stats/permit-compare`
- 시군구별 비교표/카드에 사용

응답 예시:
- `sig_cd`, `sig_kor_nm`
- `report_total`, `pv_active`, `pv_active_with_coord`
- `missing_active_total`, `missing_active_coord`
- `report_cnt_1..4`, `pv_active_bin_1..4`

---

## 8. 프론트 변경 설계

### 8.1 즉시 바꿀 것

현재 프론트의 총계 라벨은 아래처럼 바꾼다.

- `PV TOTAL` -> `총 전기사업허가 수`
- `ACTIVE` -> `정상가동 허가 수`
- `STOPPED` -> `가동중단 허가 수`
- `RETIRED` -> `폐기 허가 수`
- `NO COORD` -> `좌표 결측 허가 수`
- `CAPACITY` -> `총 허가 설비용량`

핵심은 데이터 소스가 아니라 **표현의 의미를 바로잡는 것**이다.

### 8.2 중기 변경

지도/비교 UI에서 `RPS`를 메인 지표에서 내린다.

대체 항목 예시:
- `사업개시 수`
- `허가 수`
- `정상가동 상세 보유 수`
- `누락 수`
- `용량구간별 커버리지`

### 8.3 유지 여부 판단

`RPS` 관련 지도 변수는 다음 중 하나로 처리한다.

1. 보조 변수로 유지
2. 고급 옵션으로 이동
3. 완전 제거

v1에서는 우선 보조 변수로 남기고 메인 해석축에서 제외한다.

---

## 9. 구현 순서

### Phase 1. 데이터 적재 기반
- `recloud_license_status` DDL 추가
- `etl/load_recloud_license.py` 작성
- `mv_recloud_license_latest` 생성

### Phase 2. 비교 뷰
- `mv_sigungu_permit_compare` 생성
- 시군구별 총량 차이/용량구간 차이 계산

### Phase 3. 프론트/백엔드 교체
- 프론트 라벨 교체
- 비교 API 추가
- 코로플레스/대시보드 일부 source 교체

### Phase 4. 검증
- 시군구 코드 매핑 검증
- 군위군/증평군/울릉군 등 특이 케이스 검증
- 용량구간 분포 검증

---

## 10. 검증 포인트

### 10.1 기본 검증
- 최신 permit CSV 행 수 확인
- `source_code` 기준 중복 여부 확인
- `admin_boundary.sig_cd`와 join 누락 지역 확인

### 10.2 수치 검증
- 전국 합계:
  - permit 총계
  - report 총계
  - pv_total
  - pv_active
  - pv_active_with_coord
- 용량구간별 전국 합계 검증

### 10.3 해석 검증
- `report_total >= pv_active`가 일반적이어야 함
- 지역별로 역전되는 곳은 코드/시점/중복 이슈 후보로 별도 점검

---

## 11. 기대 효과

1. `pv_facility`와 동일 모집단 축에서 비교 가능
2. "누락 설비 수" 계산이 현실적으로 바뀜
3. 시군구별뿐 아니라 용량구간별 부족분까지 정량화 가능
4. 프론트의 지표 해석 오류 제거
5. 연구용 reconstruction 파이프라인과 UI 지표가 같은 기준을 공유하게 됨

---

## 12. 오픈 이슈

1. `사업개시`를 메인 기준으로 할지, `허가`와 병행 표기할지
2. 군위군 코드보정 로직을 DB 적재 시점에 흡수할지, 뷰에서 처리할지
3. `RPS`를 완전 제거할지, 참고 지표로 남길지
4. `pv_facility.status='정상가동'`와 recloud `사업개시`의 시점 차이를 어떻게 명시할지

---

## 13. 현재 결론

메인 비교축은 다음처럼 고정한다.

- 상세 설비 데이터: `pv_facility`
- 시군구 총량 데이터: `recloud 전기사업허가 현황`
- 누락 추정 기준: 우선 `사업개시`
- `RPS`: 직접 비교 기준이 아니라 보조 검증 축
