# 3. 전력데이터

발전소와 시간별 발전량, 전력 시장 가격(SMP), 전국·제주 계통 수급입니다. 아래는 요약이고, 컬럼 전체와 질문 예시는 세부 페이지에 있습니다. 시각은 대부분 한국 시간의 구간 시작입니다.

## 한눈에

| 데이터              | 영문 이름                          | 기간                                  | 갱신           | 단위     |
| ---------------- | ------------------------------ | ----------------------------------- | ------------ | ------ |
| 발전소 목록           | `research.plants`              | 142기                                | 발전소가 추가될 때   |        |
| 시간별 발전량          | `research.generation`          | 2013-01-01 \~ 어제 (132계열 · 약 720만 행) | 발전사마다 다름     | kWh    |
| SMP 하루전시장 시간별    | `research.smp_hourly`          | 2001-05-01 \~ 2026-10-19            | 매일           | 원/kWh  |
| SMP 제주 실시간 15분   | `research.smp_realtime_jeju`   | 2024-03-01 \~ 2026-10-19 (중간 공백 있음) | 매일           | 원/kWh  |
| SMP 가중평균 (일·월·연) | `research.smp_weighted_avg`    | 2001 \~ 2026-10                     | 일별 매일, 월·연별 매월 | 원/kWh  |
| 전국 수요·공급 5분      | `research.demand_5min`         | 2014-01-01 \~ 현재                    | 10분마다        | MW     |
| 발전원별 발전 5분       | `research.gen_mix_5min`        | 2026-08-23 \~ 현재                    | 5분마다         | MW     |
| 제주 수요·공급 5분      | `research.jeju_supply_demand`  | 2021-01-01 \~ 현재                    | 10분마다        | MW     |
| 제주 시간별 수요        | `research.jeju_demand_hourly`  | 2021-01-01 \~ 2026-06-30            | 분기마다         | MW     |
| 제주 연료원별 거래량      | `research.jeju_generation_mix` | 2024년 한 해                           | 갱신 없음        | MWh    |

## 발전소와 발전량

* 발전소 142기는 태양광 86 · 석탄 12 · 풍력 12 · 연료전지 12 · LNG 복합 10 · 해양소수력 8 · 바이오매스 2입니다. 사업자는 `namdong` 64 · `nambu` 39 · `jungbu` 28 · `dongseo` 5 · `nongeochon` 4 · `seobu` 2입니다.
* `research.plants`의 주요 컬럼은 `plant_id`, `plant_name`, `unit_no`(호기마다 한 행), `operator`, `fuel_type`, `region`(`mainland` · `jeju`), `capacity_mw`, `lat` `lon`, `sido` `sigungu`, `data_quality`입니다.
* `research.generation`은 `timestamp`, `gen_kwh`와 발전소 식별·분류 컬럼이 함께 들어 있어서 목록과 따로 붙이지 않아도 됩니다.

**꼭 알아두세요**

* 믿을 수 없는 구간은 이미 빠져 있습니다. 품질 등급으로 한 번 더 거르지 마세요.
* 142기 중 10기가 발전량 뷰에서 빠져 132계열입니다. 발전소가 몇 기인지는 `plants`로 세세요.
* 품질 등급(`data_quality`)은 `정상` 37 · `미검증` 92 · `시간별무효` 11 · `전면무효` 2입니다. `미검증`은 검사하지 않았다는 뜻이지 나쁘다는 뜻이 아닙니다.
* `capacity_mw`는 142기 중 40기에만 값이 있어서 발전량을 설비용량으로 나누는 이용률 분석은 어렵습니다.
* 영흥 1·2호기(석탄)는 한쪽이 0일 때 다른 쪽에 두 호기의 합이 들어갑니다. 호기별 이용률은 틀리니 두 호기를 합쳐서 보세요.
* 영암태양광은 사업 전체를 합친 계열이라 빼면 2019년부터 2021년까지의 발전량이 사라집니다. 빼지 마세요.
* 풍력 시각은 구간 시작인지 끝인지 확정하지 못해 ±1시간 불확실합니다. 원본 헤더에 MWh라고 적혀 있어도 발전량 값은 kWh입니다.

## SMP 가격

단위는 원/kWh입니다.

* `research.smp_hourly`: `timestamp`, `region`, `price`. `region`은 2001-05-01부터 2009-12-31까지 `unified`(단일시장), 2010-01-01부터 `land`(육지)와 `jeju`(제주)입니다. 2009년 이전을 `land`나 `jeju`로 조회하면 결과가 비는 것이 정상입니다.
* `research.smp_realtime_jeju`: 15분 단위입니다. `price`에 음수가 정상적으로 나오니 이상값으로 거르지 마세요. `is_confirmed`가 `false`면 잠정치입니다. 2026-06-01부터 2026-08-18까지 79일은 원천이 확정 가격을 공표하지 않아 비어 있습니다(수집 장애가 아닙니다).
* `research.smp_weighted_avg`: `period_type`(`daily` · `monthly` · `yearly`), `period`, `region`, `price_type`(`smp` · `blmp`), `weighted_avg`. `blmp`(기저한계가격)는 2001년부터 2006년까지 육지 값만 있습니다.

## 전력수요와 수급

* `research.demand_5min`(전국, MW): `current_demand` 현재 수요, `supply_reserve` 공급예비력, `reserve_rate` 공급예비율(%), `operation_reserve`, `is_holiday`, `day_type`. **두 컬럼은 이름과 의미가 바뀌어 있습니다.** `current_supply`는 실제로 공급능력이고, `supply_capacity`는 실제로 그날의 최대예측수요입니다.
* `research.gen_mix_5min`(발전원별, MW): `solar_market` `solar_ppa` `solar_btm` `wind` `nuclear` `gas` `coal_total` `coal_domestic` `oil` `hydro` `pumped` `renewable_total` `ess`. `solar_ppa`와 `solar_btm`은 전력거래소 추정치입니다. 합계 컬럼(`coal_total`, `renewable_total`)과 그 안의 세부 컬럼을 함께 더하면 두 번 세어집니다. `ess`는 충전 중이면 음수입니다. 원천이 당일 자료만 줘서 2026-08-23 이전 구간은 없습니다.
* `research.jeju_supply_demand`: `supply_mw`(공급능력), `demand_mw`, `renewable_total_mw`, `solar_mw`, `wind_mw`.
* `research.jeju_demand_hourly`: `demand_mw`. 공공데이터포털 분기 파일이라 분기가 끝나고 열흘쯤 뒤에 올라오므로 최신 분기가 비어 보이는 것은 정상입니다.
* `research.jeju_generation_mix`: `fuel_type`, `gen_mwh`. 2024년 한 해뿐이고, `fuel_type` 값이 `plants`의 발전원 값과 달라서 그대로 이어 붙이면 안 됩니다.
* 5분 단위 자료는 행이 아주 많으니 발전량과 합칠 때는 기간을 좁혀 주세요.

## 세부 페이지

* [발전소와 발전량](generation.md): 발전원·사업자 표, 품질 등급, 주의할 발전소
* [SMP 가격](smp.md): 컬럼 표, 시장 구분, 가중평균 행수
* [전력수요와 수급](demand.md): 전국·제주 수급과 발전원별 발전의 컬럼 표
