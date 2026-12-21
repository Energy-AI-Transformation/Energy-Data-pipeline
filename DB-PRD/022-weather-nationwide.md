# 전국 기상 관측 DB1 확장 검토

2026-12-21 운영 DB와 실제 API 응답을 확인하고 전국 AWS 시간자료 수집을 등록했다.

## ASOS 인증 복구

- 공공데이터포털 ASOS 시간자료 API에서 HTTP 200 및 정상 응답 코드 확인.
- Prefect `daily-weather-collection`을 즉시 실행했다. 2026-12-13~20 기간, 95개 지점의 18,240행을 복구했다. DB1에서 날짜별 2,280행 및 최종 시각 2026-12-20 23:00을 확인했다.
- 기존 09시 수집 일정과 `timeseries.weather_asos_1h` 적재를 유지한다.

## AWS 전국 요청

| API허브 서비스 | 요청 | 실측 결과 |
|---|---|---|
| `awsh.php` 정시자료 | `tm=202612211600&stn=0` | HTTP 200, 725개 고유 코드, 중복 없음 |
| `awsh.php` 기온 시간통계 | `var=TA&tm=202612211600&stn=0` | HTTP 200, 730행 |
| `stn_inf.php` 지점정보 | `inf=AWS` 또는 `SFC`, `stn=0` | HTTP 403 |
| `sfc_aws_day.php` 일통계 | 전일 최고기온, `stn=0` | HTTP 403 |

기상청 API허브의 기존 `KMA_AUTH_KEY`로 확인했다. 정시자료는 시간당 전국을 한 번 요청할 수 있다. 관측 시각과 STN이 모든 행에 포함되어 있으므로 지점번호 목록을 API 입력으로 반복 전달할 필요가 없다.

전국 정시 응답 725개에는 기존 ASOS 지점 95개, 기존 AWS 지점 85개, 미등록 코드 545개가 포함됐다. 성남 572도 미등록 코드에 해당한다. 응답에는 지점명과 좌표가 없다. AWS 관측소 수와 정시 API 전체 응답 수를 구분하며, 지점번호 범위만으로 관측망을 추정하지 않는다. 지점정보 조회 권한을 확보하거나 기상자료개방포털의 공식 지점정보 CSV를 받아 관측망, 지점명, WGS84 좌표, 관측 시작·종료일을 대조한다.

**2026-12-21 18:53 재확인:** 지점정보 활용 승인 후 SFC와 AWS 요청이 모두 HTTP 200으로 정상 응답했다. 17시 기준 SFC 97개, AWS 746개(위 SFC 97개 포함), 정시자료 725개 코드를 확인했다. 정시자료의 모든 코드가 지점정보 목록에 존재한다. DB1 기존 마스터와 비교하면 활성 목록에 신규 코드 563개가 있으며, 기존 코드 5개는 해당 시점의 목록에 없다. 과거 관측이 있는 지점은 보존한다. 2022-11-30 SFC 지점정보도 HTTP 200이며 96개 고유 코드가 반환됐다. 단기·초단기예보·실황 격자 API는 아직 HTTP 403이다.

- [AWS 정시자료 및 시간통계 명세](https://apihub.kma.go.kr/apiList.do?seqApi=2&seqApiSub=239)
- [지상관측 지점정보 API](https://apihub.kma.go.kr/apiList.do?seqApi=2&seqApiSub=317)
- [관측지점정보 다운로드](https://data.kma.go.kr/tmeta/stn/selectStnList.do)

## 현재 DB1 스키마

PostgreSQL 16의 `energy_timeseries`에서 조회했다.

| 테이블 | PK | FK | 데이터 |
|---|---|---|---|
| `catalog.station` | `station_id` | — | ASOS 95 + AWS 93 = 188개. 현재 좌표는 모두 NULL |
| `timeseries.weather_asos_1h` | `(station_id, ts)` | `station_id → catalog.station` | 정시 기온·습도·일사량 |
| `timeseries.weather_aws_1d` | `(station_id, day)` | `station_id → catalog.station` | 2015-01-01~2026-06-15의 기존 377,822행. ASOS 14개 및 AWS 93개 지점 |

`catalog.station.network`는 현재 `asos`, `aws`만 허용한다. 지점번호를 PK로 유지하되 전국 목록에서 코드 충돌, 재사용, 관측망 변경을 대조한다. ASOS/AWS 자료를 같은 지점 ID로 연결할 수 있고, 관측소마다 서로 다른 센서의 결측 여부가 있을 수 있다.

## 신규 시간자료 스키마

전국 정시자료의 시간 해상도를 확보하기 위해 기존 일자료와 별도로 `timeseries.weather_aws_1h`를 추가했다. 이름의 AWS는 API 출처를 나타낸다. 관측망은 지점 마스터에 기록한다. 시간 단위로 연 635만 행 정도(725지점 기준)가 예상된다.

```sql
CREATE TABLE timeseries.weather_aws_1h (
    station_id integer REFERENCES catalog.station (station_id),
    ts timestamp,
    ta real, wd real, ws real,
    rn_day real, rn_hr1 real,
    hm real, pa real, ps real,
    PRIMARY KEY (station_id, ts),
    CHECK (isfinite(ts) AND ts = date_trunc('hour', ts))
);
CREATE INDEX ON timeseries.weather_aws_1h (ts, station_id);
```

| 컬럼 | 의미 |
|---|---|
| `station_id` | 기상청 STN. 마스터의 지점번호 |
| `ts` | KST 정시 관측 시각. 발전·수요의 구간 시작과 의미가 다르므로 원본 시각 유지 |
| `ta` | 정시 기온 °C |
| `wd`, `ws` | 풍향 °, 풍속 m/s. 정시 기준 10분 평균 |
| `rn_day` | 정시까지 당일 누적강수량 mm |
| `rn_hr1` | 직전 1시간 강수량 mm |
| `hm` | 상대습도 % |
| `pa`, `ps` | 현지기압, 해면기압 hPa |

응답의 `-99.0` 등 음의 결측 코드는 NULL로 표준화한다. 1993~1995년 표본에서 기온·풍향의 888.8과 풍속의 88.8도 반복적으로 발견되어 결측으로 처리한다. 정상 습도 88.8과 기압 999.9는 보존한다. 정상적인 음의 기온은 보존한다. `rn_day`를 시간별로 합산하지 않는다. 시간별 기온과 과거 60분 평균·최고·최저는 서로 다른 통계값이므로 필요하면 명시적인 별도 컬럼으로 추가한다. 기존 `weather_aws_1d`의 `ta` 등 일 대표값 산정 규칙은 확인되지 않았다. 새로운 일 평균·최대·최소를 만들 때 집계 정의를 별도 명시하고 구 일자료는 보존한다.

관측 지점의 이전 이력이 필요한 경우 `catalog.station_location_history`에 `station_id` FK, `valid_from` 날짜, `valid_to` 날짜, 지점명, 위·경도, 해발고도를 저장한다. PK는 `(station_id, valid_from)`으로 정하고 유효기간 중첩을 금지한다. 날짜 구간을 명확히 반개구간으로 변환한 뒤 관측 시각에 맞는 좌표를 조회한다. 초기 적재는 공식 메타데이터의 유효기간 정밀도를 확인하고 적용한다.

## 과거 범위와 수집 운영

기상청 공식 [AWS 안내](https://apihub.kma.go.kr/apiList.do?seqApi=2&seqApiSub=239)는 1997년 1월부터 제공한다고 설명한다. 실제 정시 API를 조회한 결과 1993-01-01 00시와 1992년 월별 표본은 빈 응답, 1993-01-01 01시는 123개 지점의 응답이 있었다. 첫 24시간은 3,272행이고 모든 코드가 당일 또는 현재 지점정보 목록에 존재했다. 최초 검증에는 1993-01-01 01시부터 사용했다. 사용자 요청에 따라 운영 백필 시작점을 2018-01-01 00시로 변경했다. 1992년의 모든 시간을 전수 검사하지는 않았다.

`catalog.aws_hourly_collection`은 `ts timestamp`를 PK로 갖고 `row_count int`, `collected_at timestamptz`를 기록한다. 관측값과 완료 기록을 한 트랜잭션으로 적재한다. 유효한 빈 시간은 0행으로 기록하고 실패한 배치 뒤로 건너뛰지 않는다. `research.weather_aws_1h`에는 관측소 현재·최근 기준정보가 포함된다. DB1 시각은 `timestamp without time zone`으로 KST의 연·월·일·정시를 표현하며 분과 초는 00으로 제한한다. 전체 시간순 조회는 `ORDER BY ts, station_id`를 사용한다.

[스키마 변경](../ops/sql/next/weather_aws_1h.sql) 및 [Prefect 수집기](../pipeline/prefect_flows/aws_flow.py)를 적용했다. 등록된 배포 `aws-nationwide-hourly`는 매시 20분 실행하고 최신 정시가 될 때까지 정기 실행당 최대 2,000시간을 처리한다. 수동 백필은 남은 일일 한도 안에서 최대 10,000시간을 요청할 수 있다. 최신 정시 조회에 24회를 배정하고 과거 자료는 가장 오래된 미완료 시각부터 요청한다. HTTP 연결 8개와 24시간 묶음을 이용한다. 각 묶음은 응답 시각과 지점코드를 확인한 후 시간순으로 커밋한다. 동시에 실행될 때는 DB의 advisory lock으로 쓰기를 직렬화한다. 일반회원 일일 20,000회 호출 한도와 기존 성남 기온 수집을 고려해 이 배포의 정시 조회 완료 건수는 하루 최대 10,000시간으로 제한했다. 인증·호출 제한 응답은 현재 배치를 중단하고 다음 일정에서 재개한다. 운영 대상 기간은 2018년부터 약 7.9만 시간이며, 현재 속도 기준 약 8~9일 규모의 백필이다. [API허브 이용 한도](https://apihub.kma.go.kr/apiInfo.do)와 [대용량 API 신청](https://apihub.kma.go.kr/notice.do?seqNotice=23)을 참고한다.

AWS용 인증키는 호스트의 `~/energy-pipeline/db-next/kma-auth-key` 파일(0600)에 보관하고 AWS 컨테이너에만 읽기 전용으로 전달한다. `writer.pgpass`와 DB1 전용망을 이용한다. 이미지 `energy-data-pipeline:aws-2018-20261221`는 기존 수집 이미지에 새 흐름을 포함해 빌드했다. 다른 배포의 일정은 유지한다.


1. 지점정보를 받아 정시 API에서 관측된 코드와 대조한다. 좌표와 관측망을 확인한 코드의 마스터를 먼저 등록한다.
2. 매시간 이미 확정된 정시를 지정해 `awsh.php?stn=0`을 호출한다. 시간대별 요청에는 제한된 비동기 동시성을 적용한다. 응답 헤더와 시각, 중복 STN, 정상적인 결측 코드 및 미등록 코드를 검증한다.
3. `(station_id, ts)` 충돌 시 갱신하는 트랜잭션으로 적재한다. 공식 지점정보가 아직 없는 행은 원본으로 보존하고 메타데이터를 확인한 후 재처리한다. 이미 적재된 시각에서도 지점별 누락과 정정을 확인한다.
4. 외부 수집 서버를 사용할 경우 DB1에 제한된 전용 쓰기 역할로 연결한다. DB1은 현재 호스트 루프백 5438 및 Docker 전용망을 사용하므로 실제 수집 서버의 위치에 맞춰 사설 연결을 구성한다. 읽기에는 연구용 뷰를 제공한다.
5. 월별·연도별 백필은 일별 요청 수와 API 허용량을 확인해 단계적으로 진행한다. 725지점의 시간자료는 하루 약 17,400행이다. 분 단위 자료는 하루 약 104만 행이므로 수집 주기를 확정할 때 별도로 계산한다.

기존 ASOS 지점명의 CSV 연결을 보존한다. 현재 지점정보를 먼저 등록하고, 과거 시간자료에서 새로 나타난 번호는 해당 시점의 지점정보를 조회해 추가한다. 지점 이동의 전 기간 유효좌표 이력은 별도 작업이며 연구 뷰는 현재·최근 확인 좌표를 보여 준다.

### 최초 과거 범위 검증

2026-12-21 첫 Prefect 실행에서 1993-01-01 01:00~1993-01-17 16:00의 400시간, 52,980행을 DB1에 연속 적재했다. 시각 누락, FK 미등록 및 완료 로그와 행 수의 불일치는 각 0건이다. DB1의 정시 제약과 FK 검증, 파이프라인 테스트 294건을 통과했다.

2018-01-01 00시부터 재개하도록 기존 Prefect 배포를 수정했다. 검증용 1993년 52,980행은 보존하고 새 백필은 2018년부터 진행한다. AWS 정시자료에는 일사량이 없으며 기존 DB1 ASOS 시간자료의 solar_radiation과 지점번호·관측시각으로 연결할 수 있다.

## 최신 정시의 공동 수집

`hourly-weather-live`는 매시 15분 KST에 현재 및 직전 정시의 전국 ASOS·AWS, 발전소별 GK2A를 비동기로 수집한다. ASOS는 [기상청 지상 정시조회](https://apihub.kma.go.kr/apiList.do?apiSeq=2)의 JSON 응답 TA·HM·SI를 사용하고 기존 일일 보완 수집을 유지한다. `catalog.asos_daily_collection`은 일일 보완의 완료 날짜를 기록한다. AWS 정시 완료표에서 가장 오래된 미완료 시간을 찾아 과거 백필을 이어가므로 최신 관측이 먼저 들어와도 중간 기간을 건너뛰지 않는다.
