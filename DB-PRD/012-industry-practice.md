# 01-2. 실무 사례 — 발전원별 발전량을 어떻게 저장하나 (2026-12-03 조사)

## 결론

실무는 거의 다 **한 테이블(A안)**: 발전량 테이블 하나 + 발전원은 설비 목록의 속성.
- 넓은 표(발전원마다 컬럼, C안)는 **배포용 파일** 형식이다.
- 발전원별 테이블(B안)은 **그 발전원만의 측정값이 있을 때만**, 공통 테이블은 그대로 두고 **덧붙인다**.

→ DB1 설계(`catalog.unit.fuel_type` + `timeseries.generation_1h`)는 관행과 맞다.

## 사례 (링크 직접 확인)

| 출처 | 구조 | 시사점 |
|---|---|---|
| [EIA API v2 — Hourly Generation by Energy Source](https://api.eia.gov/v2/electricity/rto/fuel-type-data/) | A. 지역·`fueltype` 이 필터, 값 컬럼은 `value` 하나 | 미국 공식 통계도 연료 유형 = 필터 |
| [ENTSO-E Actual Generation per Production Type](https://krose.github.io/entsoeapi/reference/gen_per_prod_type.html) | A. `psr_type` 이 속성 | 유럽 계통운영자도 같은 구조 (공식 문서는 400 오류, 서드파티로 확인) |
| [Ember electricity data](https://ember-energy.org/data/yearly-electricity-data/) | A 변형. "지역·월·발전원 당 한 행" | 발전원은 행, 측정 항목만 컬럼 |
| [OPSD Time series](https://data.open-power-system-data.org/time_series/) | C (wide) 배포 + long 형식도 같이 제공 | wide 는 읽기용 배포 형식 |
| [PyPSA powerplantmatching](https://github.com/PyPSA/powerplantmatching) | 설비 목록 하나에 `Fueltype`·`Technology` | `catalog.unit` 과 같은 모양. 수력 전용 속성은 빈칸 허용 컬럼 |
| [Kimball — Heterogeneous Products](https://www.kimballgroup.com/?p=19409) | 공통 사실 테이블 1개 + 유형별 추가 테이블 | 분리 기준 = 유형 고유 측정값이 많을 때 |
| [TimescaleDB — wide vs narrow](https://www.tigerdata.com/learn/designing-your-database-schema-wide-vs-narrow-postgres-tables) | 상황별 | 테이블을 쪼개면 조회마다 JOIN/UNION 비용 |
| [Databricks Genie best practices](https://docs.databricks.com/aws/en/genie/best-practices) | text-to-SQL 지침 | AI 에게는 테이블 5개 이하, 미리 조인한 뷰 + 좋은 설명 |

확인 실패로 뺀 것: Electricity Maps, EIA-923 상세, KPX EPSIS, ENTSO-E 공식 가이드.

## 우리 설계에 반영

1. **저장**: `timeseries.generation_1h` 하나에 모든 발전원 (그대로).
2. **창구**: `research.generation_1h` (호기·발전소·발전원까지 조인)를 기본으로. 발전원별 뷰(`research.solar_generation_1h`, `research.wind_generation_1h`)는 얇은 필터 뷰로 **2~4개까지만**, 각각 COMMENT.
3. **발전원별 테이블을 만드는 때** — 공통 테이블은 두고 덧붙인다:
   - 그 발전원만의 측정값: PV 일사량·모듈 온도·인버터 출력, 풍력 SCADA(풍속·피치·가용률), 화력 연료 투입량
   - 시간 단위가 다를 때: 1분·10분 SCADA 를 1시간 테이블에 섞지 않는다
   - 키가 더 잘게 내려갈 때: 인버터·터빈 단위
   - 예: `timeseries.solar_inverter_5min`, `timeseries.wind_scada_10min`
4. **하지 않을 것**: 발전량 자체를 발전원별 테이블로 쪼개기(B), 발전원별 컬럼(C). 넓은 표가 필요하면 내보낼 때 pivot.
