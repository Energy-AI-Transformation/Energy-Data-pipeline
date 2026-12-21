CREATE EXTENSION btree_gist;
CREATE EXTENSION postgres_fdw;
CREATE SCHEMA catalog AUTHORIZATION timeseries_owner;
CREATE SCHEMA timeseries AUTHORIZATION timeseries_owner;
CREATE SCHEMA research AUTHORIZATION timeseries_owner;

SET ROLE timeseries_owner;
CREATE TABLE catalog.region (region text PRIMARY KEY);
INSERT INTO catalog.region VALUES ('national'), ('mainland'), ('jeju'), ('unified');

CREATE TABLE catalog.site (
    site_id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    site_name text NOT NULL,
    fuel_type text NOT NULL CHECK (fuel_type IN ('solar','wind','coal','combined','biomass','fuel_cell','hydro')),
    operator text NOT NULL,
    region text NOT NULL REFERENCES catalog.region CHECK (region IN ('mainland','jeju')),
    lat float8 CHECK (lat BETWEEN -90 AND 90),
    lon float8 CHECK (lon BETWEEN -180 AND 180),
    coord_quality text NOT NULL DEFAULT 'none' CHECK (coord_quality IN ('exact','site_approx','estimated','none')),
    address text, sido text, sigungu text,
    CHECK (num_nonnulls(lat,lon) = CASE WHEN coord_quality = 'none' THEN 0 ELSE 2 END)
);
CREATE TABLE catalog.unit (
    unit_id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    site_id int NOT NULL REFERENCES catalog.site,
    unit_no text NOT NULL CHECK (btrim(unit_no) <> ''),
    source_name text, is_aggregate boolean NOT NULL DEFAULT false,
    official_code text, install_angle float8, module_spec text, inverter_spec text, note text,
    UNIQUE (site_id, unit_no)
);
CREATE TABLE catalog.unit_collector_key (
    operator text, collector_key text, source_unit_no text,
    unit_id int NOT NULL REFERENCES catalog.unit,
    valid_from date, valid_to date,
    PRIMARY KEY (operator, collector_key, source_unit_no),
    CHECK (valid_from <= valid_to)
);
CREATE TABLE catalog.unit_capacity (
    unit_id int REFERENCES catalog.unit,
    valid_from date DEFAULT '-infinity', valid_to date,
    capacity_mw float8 NOT NULL CHECK (capacity_mw > 0 AND capacity_mw < 'Infinity'),
    capacity_basis text NOT NULL DEFAULT 'unknown' CHECK (capacity_basis IN ('gross','net','unknown')),
    note text,
    PRIMARY KEY (unit_id, valid_from),
    CHECK (valid_from <= valid_to),
    EXCLUDE USING gist (unit_id WITH =, daterange(valid_from,valid_to,'[]') WITH &&)
);
CREATE TABLE catalog.unit_data_quality (
    unit_id int REFERENCES catalog.unit,
    valid_period daterange CHECK (NOT isempty(valid_period)),
    granularity text CHECK (granularity IN ('hourly','daily','all')),
    quality text NOT NULL CHECK (quality IN ('valid','invalid','suspect')),
    reason text, note text,
    PRIMARY KEY (unit_id, granularity, valid_period),
    EXCLUDE USING gist (unit_id WITH =, granularity WITH =, valid_period WITH &&)
);
CREATE TABLE catalog.station (
    station_id int PRIMARY KEY, station_name text NOT NULL,
    network text NOT NULL CHECK (network IN ('asos','aws')),
    lat float8 CHECK (lat BETWEEN -90 AND 90), lon float8 CHECK (lon BETWEEN -180 AND 180),
    has_solar_sensor boolean, CHECK ((lat IS NULL) = (lon IS NULL))
);
CREATE TABLE catalog.heat_supply_branch (
    branch_id int PRIMARY KEY, branch_name text NOT NULL UNIQUE, address text,
    lat float8 CHECK (lat BETWEEN -90 AND 90), lon float8 CHECK (lon BETWEEN -180 AND 180),
    CHECK ((lat IS NULL) = (lon IS NULL))
);

CREATE TABLE timeseries.generation_1h (
    unit_id int REFERENCES catalog.unit, ts timestamp, gen_kwh float8,
    source text NOT NULL CHECK (btrim(source) <> ''), PRIMARY KEY (unit_id,ts)
);
CREATE TABLE timeseries.weather_asos_1h (
    station_id int REFERENCES catalog.station, ts timestamp,
    temperature float8, humidity float8, solar_radiation float8, PRIMARY KEY (station_id,ts)
);
CREATE INDEX ON timeseries.generation_1h (ts);
CREATE INDEX ON timeseries.weather_asos_1h (ts);
CREATE TABLE timeseries.weather_aws_1d (
    station_id int REFERENCES catalog.station, day date,
    ta real, wd real, ws real, rn_day real, rn_hr1 real, hm real, pa real, ps real, imputed text,
    PRIMARY KEY (station_id,day)
);
CREATE TABLE timeseries.demand_5min (
    ts timestamp PRIMARY KEY, current_demand float8, current_supply float8, supply_capacity float8,
    supply_reserve float8, reserve_rate float8, operation_reserve float8, is_holiday boolean, day_type int
);
CREATE TABLE timeseries.generation_mix_5min (
    ts timestamp PRIMARY KEY, solar_market float8, solar_ppa float8, solar_btm float8, wind float8,
    nuclear float8, gas float8, coal_total float8, coal_domestic float8, oil float8, hydro float8,
    pumped float8, renewable_total float8, renewable_new float8, renewable_renew float8, ess float8
);
CREATE TABLE timeseries.jeju_supply_demand_5min (
    ts timestamp PRIMARY KEY, supply_mw float8, demand_mw float8, renewable_total_mw float8,
    solar_mw float8, wind_mw float8
);
CREATE TABLE timeseries.jeju_demand_1h (ts timestamp PRIMARY KEY, demand_mw float8, source text);
CREATE TABLE timeseries.jeju_generation_mix_1h (
    ts timestamp, fuel_type text, gen_mwh float8, PRIMARY KEY (ts,fuel_type)
);
CREATE TABLE timeseries.smp_1h (
    region text REFERENCES catalog.region CHECK (region <> 'national'), ts timestamp, price float8,
    PRIMARY KEY (region,ts)
);
CREATE TABLE timeseries.smp_jeju_realtime_15min (ts timestamp PRIMARY KEY, price float8, is_confirmed boolean);
CREATE TABLE timeseries.smp_weighted_avg (
    region text REFERENCES catalog.region CHECK (region <> 'national'),
    period_type text CHECK (period_type IN ('daily','monthly','yearly')),
    price_type text CHECK (price_type IN ('smp','blmp')), period date, weighted_avg float8,
    PRIMARY KEY (region,period_type,price_type,period),
    CHECK (period_type = 'daily' OR extract(day FROM period) = 1),
    CHECK (period_type <> 'yearly' OR extract(month FROM period) = 1)
);
CREATE TABLE timeseries.heat_demand_1h (
    branch_id int REFERENCES catalog.heat_supply_branch, ts timestamp, heat_demand float8,
    wind_direction float8, wind_speed float8, rain_daily float8, rain_1h float8, humidity float8,
    temperature_chill float8, temperature float8, PRIMARY KEY (branch_id,ts)
);

COMMENT ON TABLE catalog.region IS '지역 코드 하나. 단위 없음, 합산 불가';
COMMENT ON TABLE catalog.site IS '부지와 발전원별 발전소 하나. 좌표 WGS84 도, 합산 불가';
COMMENT ON TABLE catalog.unit IS '발전소 소속 호기 또는 통합 계열 하나. 각도 도, 합산 불가';
COMMENT ON TABLE catalog.unit_collector_key IS '수집기 원천 식별자별 호기 연결 하나. 단위 없음, 합산 불가';
COMMENT ON TABLE catalog.unit_capacity IS '호기별 용량 유효기간 하나. 양끝 포함, 현재 종료일 NULL. MW, 기간 합산 불가';
COMMENT ON TABLE catalog.unit_data_quality IS '호기와 판정 단위별 품질 구간 하나. 단위 없음, 합산 불가';
COMMENT ON TABLE catalog.station IS '기상청 관측소 하나. 좌표 WGS84 도, 합산 불가';
COMMENT ON TABLE catalog.heat_supply_branch IS '열공급 지사 하나. 좌표 WGS84 도, 합산 불가';
COMMENT ON TABLE timeseries.generation_1h IS '호기별 1시간 발전량 kWh, 통합 계열 중복 제외 후 합산 가능';
COMMENT ON TABLE timeseries.weather_asos_1h IS 'ASOS 관측소별 1시간 기온 ℃, 습도 %, 일사 MJ/m². 일괄 합산 불가';
COMMENT ON TABLE timeseries.weather_aws_1d IS 'AWS 관측소별 1일 기온 ℃, 풍속 m/s, 강수 mm 등. 일괄 합산 불가';
COMMENT ON TABLE timeseries.demand_5min IS '전국 5분 수요 및 공급 MW, 예비율 %. 시간 합산 불가';
COMMENT ON TABLE timeseries.generation_mix_5min IS '전국 5분 발전원별 출력 MW. 시간 및 상하위 항목 중복 합산 불가';
COMMENT ON TABLE timeseries.jeju_supply_demand_5min IS '제주 5분 수급 MW. 시간 합산 불가';
COMMENT ON TABLE timeseries.jeju_demand_1h IS '제주 1시간 평균 수요 MW. 시간 합산 불가';
COMMENT ON TABLE timeseries.jeju_generation_mix_1h IS '제주 발전원별 1시간 전력량 MWh, 합산 가능';
COMMENT ON TABLE timeseries.smp_1h IS '지역별 1시간 SMP 원/kWh, 합산 불가';
COMMENT ON TABLE timeseries.smp_jeju_realtime_15min IS '제주 15분 실시간 SMP 원/kWh, 합산 불가';
COMMENT ON TABLE timeseries.smp_weighted_avg IS '지역·가격별 일/월/년 가중평균 원/kWh, 합산 불가';
COMMENT ON TABLE timeseries.heat_demand_1h IS '지사별 1시간 열수요. 원천 단위 미확인, 합산 불가';
COMMENT ON COLUMN timeseries.weather_aws_1d.day IS 'KST 구간 시작일';
COMMENT ON COLUMN timeseries.smp_weighted_avg.period IS 'KST 구간 시작일 (일·월·년 첫날)';

DO $$
DECLARE t text; step text;
BEGIN
    FOR t IN SELECT table_name FROM information_schema.columns
             WHERE table_schema='timeseries' AND column_name='ts'
    LOOP
        step := CASE substring(t FROM '[^_]+$')
            WHEN '1h' THEN '1 hour' WHEN '5min' THEN '5 minutes' WHEN '15min' THEN '15 minutes' END;
        EXECUTE format('ALTER TABLE timeseries.%I ADD CHECK (isfinite(ts) AND ts = date_bin(%L, ts, timestamp ''2000-01-01''))', t, step);
        EXECUTE format('COMMENT ON COLUMN timeseries.%I.ts IS %L', t, 'KST 구간 시작');
    END LOOP;
END $$;

CREATE VIEW research.unit AS
SELECT u.*, s.site_name, s.operator, s.fuel_type, s.region,
       s.site_name || ' ' || u.unit_no || CASE WHEN u.unit_no ~ '^[0-9]+$' THEN '호기' ELSE '' END AS unit_name,
       c.capacity_mw, c.capacity_basis, q.quality, q.reason
FROM catalog.unit u JOIN catalog.site s USING (site_id)
LEFT JOIN catalog.unit_capacity c ON c.unit_id=u.unit_id AND c.valid_to IS NULL
LEFT JOIN LATERAL (
    SELECT quality, reason FROM catalog.unit_data_quality
    WHERE unit_id=u.unit_id AND valid_period @> current_date AND granularity IN ('all','hourly')
    ORDER BY CASE quality WHEN 'invalid' THEN 1 WHEN 'suspect' THEN 2 ELSE 3 END, granularity
    LIMIT 1
) q ON true;
COMMENT ON VIEW research.unit IS '호기 하나. 현재 용량 MW, 현재 시간별 품질(NULL 미검증). 통합 계열 중복 합산 금지';

CREATE VIEW research.site AS
SELECT s.*, count(u.unit_id) AS unit_count, count(c.capacity_mw) AS capacity_count,
       sum(c.capacity_mw) AS capacity_mw
FROM catalog.site s LEFT JOIN catalog.unit u USING (site_id)
LEFT JOIN catalog.unit_capacity c ON c.unit_id=u.unit_id AND c.valid_to IS NULL
GROUP BY s.site_id;
COMMENT ON VIEW research.site IS '발전소 하나. 현재 용량이 알려진 호기만 합산(MW). 통합 계열 중복 주의';

CREATE VIEW research.generation_1h AS
SELECT g.unit_id, g.ts, g.gen_kwh, g.source, u.site_id, u.site_name, u.unit_no, u.unit_name,
       u.operator, u.fuel_type, u.region, u.is_aggregate
FROM timeseries.generation_1h g JOIN research.unit u USING (unit_id)
WHERE NOT EXISTS (
    SELECT FROM catalog.unit_data_quality q WHERE q.unit_id=g.unit_id
      AND q.quality='invalid' AND q.granularity IN ('all','hourly') AND q.valid_period @> g.ts::date
);
CREATE VIEW research.solar_generation_1h AS SELECT * FROM research.generation_1h WHERE fuel_type='solar';
CREATE VIEW research.wind_generation_1h AS SELECT * FROM research.generation_1h WHERE fuel_type='wind';
CREATE VIEW research.generation_1d AS
SELECT g.unit_id, g.ts::date AS day, sum(gen_kwh) AS gen_kwh, count(gen_kwh) AS hours_observed
FROM timeseries.generation_1h g
WHERE NOT EXISTS (
    SELECT FROM catalog.unit_data_quality q WHERE q.unit_id=g.unit_id
      AND q.quality='invalid' AND q.valid_period @> g.ts::date
      AND (q.granularity IN ('all','daily') OR NOT EXISTS (
          SELECT FROM catalog.unit_data_quality d WHERE d.unit_id=g.unit_id
            AND d.granularity='daily' AND d.quality='valid' AND d.valid_period @> g.ts::date
      ))
) GROUP BY 1,2;
CREATE VIEW research.generation_1mo AS
SELECT unit_id, date_trunc('month',day::timestamp)::date AS period, sum(gen_kwh) AS gen_kwh,
       sum(hours_observed) AS hours_observed FROM research.generation_1d GROUP BY 1,2;
COMMENT ON VIEW research.generation_1h IS '호기별 KST 구간 시작 1시간 유효 발전량 kWh, 무효 구간 제외 후 합산 가능';
COMMENT ON VIEW research.solar_generation_1h IS '태양광 호기별 KST 구간 시작 1시간 발전량 kWh, 합산 가능';
COMMENT ON VIEW research.wind_generation_1h IS '풍력 호기별 KST 구간 시작 1시간 발전량 kWh, 합산 가능';
COMMENT ON VIEW research.generation_1d IS '호기별 KST 일 발전량 kWh, 합산 가능. 관측 시간 수 확인';
COMMENT ON VIEW research.generation_1mo IS '호기별 KST 월 발전량 kWh, 합산 가능. 관측 시간 수 확인';

CREATE VIEW research.weather_asos_1h AS
SELECT w.*, s.station_name, s.has_solar_sensor FROM timeseries.weather_asos_1h w JOIN catalog.station s USING (station_id);
CREATE VIEW research.weather_aws_1d AS
SELECT w.*, s.station_name FROM timeseries.weather_aws_1d w JOIN catalog.station s USING (station_id);
CREATE VIEW research.heat_demand_1h AS
SELECT h.*, b.branch_name FROM timeseries.heat_demand_1h h JOIN catalog.heat_supply_branch b USING (branch_id);
CREATE VIEW research.demand_weather_1h AS
WITH d AS (
    SELECT date_trunc('hour',ts) AS ts, avg(current_demand) AS demand_avg, count(current_demand) AS samples,
           bool_or(is_holiday) AS is_holiday, max(day_type) AS day_type
    FROM timeseries.demand_5min GROUP BY 1 HAVING count(current_demand)=12
)
SELECT d.*, w.station_id, w.station_name, w.temperature, w.humidity
FROM d JOIN research.weather_asos_1h w USING (ts);
COMMENT ON VIEW research.demand_weather_1h IS '관측소별 KST 1시간 전국 평균 수요 MW, 기온 ℃, 습도 %. 수요는 관측소마다 반복되므로 합산 금지';
DO $$
DECLARE t record;
BEGIN
    FOR t IN SELECT relname, obj_description(oid) AS description FROM pg_class
             WHERE relnamespace='timeseries'::regnamespace AND relkind='r' AND relname <> 'generation_1h'
    LOOP
        IF to_regclass('research.'||t.relname) IS NULL THEN
            EXECUTE format('CREATE VIEW research.%I AS SELECT * FROM timeseries.%I', t.relname, t.relname);
        END IF;
        EXECUTE format('COMMENT ON VIEW research.%I IS %L', t.relname, 'KST 구간 시작. '||t.description);
    END LOOP;
END $$;

GRANT USAGE ON SCHEMA catalog, timeseries TO timeseries_writer, ml_ro;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA catalog, timeseries TO timeseries_writer;
REVOKE UPDATE ON catalog.site, catalog.unit FROM timeseries_writer;
GRANT UPDATE (site_name,fuel_type,operator,region,lat,lon,coord_quality,address,sido,sigungu)
    ON catalog.site TO timeseries_writer;
GRANT UPDATE (site_id,unit_no,source_name,is_aggregate,official_code,install_angle,module_spec,inverter_spec,note)
    ON catalog.unit TO timeseries_writer;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA catalog TO timeseries_writer;
GRANT SELECT ON ALL TABLES IN SCHEMA timeseries TO ml_ro;
GRANT USAGE ON SCHEMA catalog TO gis_reader, reconcile_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA catalog TO ml_ro, reconcile_ro;
GRANT SELECT ON catalog.site, catalog.unit TO gis_reader;
GRANT USAGE ON SCHEMA research TO research_ro, hub_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA research TO research_ro;
GRANT SELECT ON research.generation_1h, research.generation_1d, research.generation_1mo,
    research.solar_generation_1h, research.wind_generation_1h, research.smp_1h,
    research.smp_jeju_realtime_15min, research.smp_weighted_avg TO hub_ro;
RESET ROLE;
GRANT research_ro TO ml_ro;
