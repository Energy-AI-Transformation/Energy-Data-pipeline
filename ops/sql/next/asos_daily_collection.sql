SET LOCAL ROLE timeseries_owner;
CREATE TABLE catalog.asos_daily_collection (
    source_day date PRIMARY KEY CHECK (isfinite(source_day)),
    collected_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE catalog.asos_daily_collection IS 'ASOS 일일 보완 적재 완료일. 최신 정시 관측과 독립적인 복구 커서';
INSERT INTO catalog.asos_daily_collection(source_day)
SELECT max(ts)::date FROM timeseries.weather_asos_1h HAVING max(ts) IS NOT NULL;
GRANT SELECT,INSERT,UPDATE ON catalog.asos_daily_collection TO timeseries_writer;
RESET ROLE;
