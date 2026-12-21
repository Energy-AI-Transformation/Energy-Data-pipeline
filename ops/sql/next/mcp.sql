-- DB1 energy_timeseries, after mcp_gis.sql on DB2. Set the login password separately with \password.
BEGIN;
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'demo_ro') THEN
        CREATE ROLE demo_ro LOGIN;
    END IF;
END $$;
ALTER ROLE demo_ro SET log_statement = 'all';
ALTER ROLE demo_ro SET default_transaction_read_only = on;
ALTER ROLE demo_ro SET search_path = pg_catalog, mcp;
GRANT CONNECT ON DATABASE energy_timeseries TO demo_ro;
CREATE SCHEMA IF NOT EXISTS mcp AUTHORIZATION timeseries_owner;
GRANT USAGE ON SCHEMA mcp, research TO demo_ro;
GRANT EXECUTE ON FUNCTION research.forecast(text,text,text,text,text,text,text),
    research.forecast_regions(text,text,text), research.forecast_elements(text),
    research.forecast_months(text,text,text,text,text) TO demo_ro;

-- Only the normalized candles are published. The NAS file_fdw raw table stays private.
CREATE OR REPLACE VIEW mcp.oil_hourly AS
SELECT ts AS "timestamp", symbol, open, high, low, close, volume, trades FROM research.oil_1h;

SET LOCAL ROLE timeseries_owner;
CREATE FOREIGN TABLE IF NOT EXISTS from_gis.mcp_power_lines (
    id integer, name text, power_type text, voltage text, sido text, length_km numeric
) SERVER gis OPTIONS (schema_name 'power_grid', table_name 'mcp_power_lines');
CREATE OR REPLACE VIEW mcp.power_lines AS SELECT * FROM from_gis.mcp_power_lines;
CREATE OR REPLACE VIEW mcp.substations AS
SELECT id, name, name_en, voltage, sub_type, operator, sido, lon, lat FROM research.substation;

-- plant_id is the unit identifier. Keep the existing labels for the chat catalog.
-- The hour-by-hour exclusion policy is implemented once in research.generation_1h.
CREATE OR REPLACE VIEW mcp.plants AS
SELECT u.unit_id AS plant_id, u.unit_name AS plant_name, u.unit_no, u.operator, u.fuel_type,
       u.region, u.capacity_mw, s.lat, s.lon, u.is_aggregate,
       CASE WHEN q.invalid_all THEN '전면무효'
            WHEN q.invalid_hourly THEN '시간별무효'
            WHEN u.quality='valid' THEN '정상' ELSE '미검증' END AS data_quality,
       q.hourly_valid_from, q.daily_valid_from, q.daily_valid_to, q.data_quality_note,
       s.sido, s.sigungu, s.address
FROM research.unit u JOIN catalog.site s USING (site_id)
LEFT JOIN (
    SELECT unit_id,
           bool_or(granularity='all' AND quality='invalid' AND lower_inf(valid_period)
                   AND upper_inf(valid_period)) AS invalid_all,
           bool_or(granularity IN ('all','hourly') AND quality='invalid') AS invalid_hourly,
           min(coalesce(lower(valid_period), DATE '1900-01-01'))
               FILTER (WHERE granularity IN ('all','hourly') AND quality='valid') AS hourly_valid_from,
           min(coalesce(lower(valid_period), DATE '1900-01-01'))
               FILTER (WHERE granularity IN ('all','daily') AND quality='valid') AS daily_valid_from,
           max(coalesce(upper(valid_period)-1, DATE '2999-12-31'))
               FILTER (WHERE granularity IN ('all','daily') AND quality='valid') AS daily_valid_to,
           string_agg(DISTINCT note, ' / ') AS data_quality_note
    FROM catalog.unit_data_quality GROUP BY unit_id
) q USING (unit_id);
CREATE OR REPLACE VIEW mcp.generation AS
SELECT g.unit_id AS plant_id, g.unit_name AS plant_name, g.unit_no, g.operator, g.fuel_type,
       g.ts AS "timestamp", g.gen_kwh, g.is_aggregate, p.data_quality, p.hourly_valid_from
FROM research.generation_1h g JOIN mcp.plants p ON p.plant_id=g.unit_id;

CREATE OR REPLACE VIEW mcp.smp_hourly AS
SELECT ts AS "timestamp", CASE region WHEN 'mainland' THEN 'land' ELSE region END AS region,
       price FROM research.smp_1h;
CREATE OR REPLACE VIEW mcp.smp_realtime_jeju AS
SELECT ts AS "timestamp", 'jeju'::text AS region, price, is_confirmed FROM research.smp_jeju_realtime_15min;
CREATE OR REPLACE VIEW mcp.smp_weighted_avg AS
SELECT period_type, period, CASE region WHEN 'mainland' THEN 'land' ELSE region END AS region,
       price_type, weighted_avg FROM research.smp_weighted_avg;
CREATE OR REPLACE VIEW mcp.weather_asos AS
SELECT ts AS "timestamp", station_name, temperature, humidity, solar_radiation, has_solar_sensor
FROM research.weather_asos_1h;
CREATE OR REPLACE VIEW mcp.aws_obs_daily AS
SELECT w.day AS date, w.station_id, w.station_name, upper(s.network) AS station_type,
       w.ta, w.wd, w.ws, w.rn_day, w.rn_hr1, w.hm, w.pa, w.ps, w.imputed
FROM research.weather_aws_1d w JOIN catalog.station s USING(station_id);
CREATE OR REPLACE VIEW mcp.demand_5min AS
SELECT ts AS "timestamp", current_demand, current_supply, supply_capacity, supply_reserve,
       reserve_rate, operation_reserve, is_holiday, day_type FROM research.demand_5min;
CREATE OR REPLACE VIEW mcp.gen_mix_5min AS
SELECT ts AS "timestamp", solar_market, solar_ppa, solar_btm, wind, nuclear, gas, coal_total,
       coal_domestic, oil, hydro, pumped, renewable_total, renewable_new, renewable_renew, ess
FROM research.generation_mix_5min;
CREATE OR REPLACE VIEW mcp.jeju_demand_hourly AS
SELECT ts AS "timestamp", demand_mw, source FROM research.jeju_demand_1h;
CREATE OR REPLACE VIEW mcp.jeju_generation_mix AS
SELECT ts AS "timestamp", fuel_type, gen_mwh FROM research.jeju_generation_mix_1h;
CREATE OR REPLACE VIEW mcp.jeju_supply_demand AS
SELECT ts AS "timestamp", supply_mw, demand_mw, renewable_total_mw, solar_mw, wind_mw
FROM research.jeju_supply_demand_5min;
CREATE OR REPLACE VIEW mcp.heat_demand AS
SELECT ts AS "timestamp", branch_name AS branch, heat_demand, temperature, temperature_chill,
       humidity, wind_direction, wind_speed, rain_1h, rain_daily FROM research.heat_demand_1h;
CREATE OR REPLACE VIEW mcp.heat_demand_location AS
SELECT branch_name AS name, address, lat AS latitude, lon AS longitude FROM catalog.heat_supply_branch;
RESET ROLE;
GRANT SELECT ON mcp.plants, mcp.generation, mcp.smp_hourly, mcp.smp_realtime_jeju,
    mcp.smp_weighted_avg, mcp.weather_asos, mcp.aws_obs_daily, mcp.demand_5min, mcp.gen_mix_5min,
    mcp.jeju_demand_hourly, mcp.jeju_generation_mix, mcp.jeju_supply_demand,
    mcp.heat_demand, mcp.heat_demand_location, mcp.oil_hourly, mcp.power_lines, mcp.substations
TO demo_ro;
COMMIT;
