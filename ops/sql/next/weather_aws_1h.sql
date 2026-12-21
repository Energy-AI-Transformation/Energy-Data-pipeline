SET LOCAL ROLE timeseries_owner;
CREATE TABLE timeseries.weather_aws_1h (
    station_id int REFERENCES catalog.station, ts timestamp,
    ta real, wd real, ws real, rn_day real, rn_hr1 real, hm real, pa real, ps real,
    PRIMARY KEY (station_id, ts),
    CHECK (isfinite(ts) AND ts = date_trunc('hour', ts))
);
CREATE INDEX weather_aws_1h_ts_idx ON timeseries.weather_aws_1h (ts, station_id);
COMMENT ON TABLE timeseries.weather_aws_1h IS '기상청 AWS 정시 API 전국 관측소별 1시간 자료. ASOS 포함. 합산 불가';
COMMENT ON COLUMN timeseries.weather_aws_1h.ts IS 'KST 정시 관측 시각. 년월일 시, 분·초는 00';
COMMENT ON COLUMN timeseries.weather_aws_1h.ta IS '정시 기온 섭씨';
COMMENT ON COLUMN timeseries.weather_aws_1h.wd IS '정시 10분 평균 풍향 도';
COMMENT ON COLUMN timeseries.weather_aws_1h.ws IS '정시 10분 평균 풍속 m/s';
COMMENT ON COLUMN timeseries.weather_aws_1h.rn_day IS '정시까지 일 누적강수 mm, 시간별 합산 금지';
COMMENT ON COLUMN timeseries.weather_aws_1h.rn_hr1 IS '직전 1시간 강수 mm';
COMMENT ON COLUMN timeseries.weather_aws_1h.hm IS '정시 상대습도 %';
COMMENT ON COLUMN timeseries.weather_aws_1h.pa IS '정시 현지기압 hPa';
COMMENT ON COLUMN timeseries.weather_aws_1h.ps IS '정시 해면기압 hPa';

CREATE TABLE catalog.aws_hourly_collection (
    ts timestamp PRIMARY KEY CHECK (isfinite(ts) AND ts = date_trunc('hour', ts)),
    row_count int NOT NULL CHECK (row_count >= 0),
    collected_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE catalog.aws_hourly_collection IS 'AWS 정시별 요청과 적재 완료 기록. 빈 원천 응답은 0행으로 기록';
CREATE VIEW research.weather_aws_1h AS
SELECT w.*,s.station_name,s.network,s.lat,s.lon
FROM timeseries.weather_aws_1h w JOIN catalog.station s USING(station_id);
COMMENT ON VIEW research.weather_aws_1h IS 'KST 정시 AWS 관측값 및 관측소의 현재·최근 확인 기준정보';
GRANT SELECT,INSERT,UPDATE ON timeseries.weather_aws_1h,catalog.aws_hourly_collection TO timeseries_writer;
GRANT SELECT ON timeseries.weather_aws_1h TO ml_ro;
GRANT SELECT ON research.weather_aws_1h TO research_ro;
RESET ROLE;
