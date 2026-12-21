SET LOCAL ROLE timeseries_owner;
CREATE TABLE timeseries.solar_irradiance_1h (
    site_id int REFERENCES catalog.site,
    ts timestamp,
    source_at timestamptz NOT NULL,
    ghi_mj_m2 real CHECK (ghi_mj_m2 >= 0 AND ghi_mj_m2 NOT IN ('NaN','Infinity','-Infinity')),
    source_kind text NOT NULL CHECK (source_kind IN ('point','raster')),
    raster_id bigint,
    PRIMARY KEY (site_id,ts),
    CHECK (isfinite(ts) AND ts=date_trunc('hour',ts)
           AND ts=(source_at AT TIME ZONE 'Asia/Seoul')),
    CHECK ((source_kind='raster') = (raster_id IS NOT NULL))
);
CREATE INDEX solar_irradiance_1h_ts_idx ON timeseries.solar_irradiance_1h (ts,site_id);
COMMENT ON TABLE timeseries.solar_irradiance_1h IS 'GK2A AI-DSR 발전소별 1시간 누적 전천일사량 MJ/m². 정시 원본 라벨 기준';
COMMENT ON COLUMN timeseries.solar_irradiance_1h.ts IS 'KST 정시 원본 자료시각. 누적 시간창 검증 전 구간 시작으로 해석하지 않음';
COMMENT ON COLUMN timeseries.solar_irradiance_1h.source_at IS '원본 UTC 기준시각';
COMMENT ON COLUMN timeseries.solar_irradiance_1h.raster_id IS 'DB3 원본 raster 파일 논리 ID. 지점 API 적재는 NULL';

CREATE TABLE catalog.solar_point_day (
    site_id int REFERENCES catalog.site,
    source_day date,
    lat float8 NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lon float8 NOT NULL CHECK (lon BETWEEN -180 AND 180),
    raw_path text NOT NULL CHECK (raw_path <> ''),
    response_sha256 text NOT NULL CHECK (response_sha256 ~ '^[0-9a-f]{64}$'),
    null_count int NOT NULL CHECK (null_count BETWEEN 0 AND 24),
    collected_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (site_id,source_day)
);
COMMENT ON TABLE catalog.solar_point_day IS 'GK2A 지점 API UTC 하루 24시각 완료 기록. NAS 응답 경로와 해시, 요청 좌표 보존';
CREATE VIEW research.solar_irradiance_1h AS
SELECT g.*,s.site_name,s.lat,s.lon,s.coord_quality,ghi_mj_m2::float8*1000000/3600 AS ghi_mean_w_m2
FROM timeseries.solar_irradiance_1h g JOIN catalog.site s USING(site_id);
COMMENT ON VIEW research.solar_irradiance_1h IS '발전소별 정시 일사량과 1시간 평균 복사강도 W/m²';
CREATE VIEW research.unit_solar_irradiance_1h AS
SELECT u.unit_id,u.unit_no,u.unit_name,g.*
FROM research.solar_irradiance_1h g JOIN research.unit u USING(site_id);
COMMENT ON VIEW research.unit_solar_irradiance_1h IS '호기별 일사량 조회. 동일 발전소 여러 호기에서 값 반복, 합산 금지';
GRANT SELECT,INSERT,UPDATE ON timeseries.solar_irradiance_1h,catalog.solar_point_day TO timeseries_writer;
GRANT SELECT ON timeseries.solar_irradiance_1h TO ml_ro;
GRANT SELECT ON research.solar_irradiance_1h,research.unit_solar_irradiance_1h TO research_ro;
RESET ROLE;
