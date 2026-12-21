-- Run with psql -1, supplying ev_password via stdin. Raw history stays on NAS.
CREATE ROLE ev_writer LOGIN PASSWORD :'ev_password';
GRANT CONNECT,TEMP ON DATABASE energy_timeseries TO ev_writer;
CREATE SCHEMA hub_api AUTHORIZATION timeseries_owner;
SET ROLE timeseries_owner;
CREATE TABLE timeseries.ev_charger_status (
    busiid text, statid text, chgerid text, stat text, statupddt timestamp,
    lasttsdt timestamp, lasttedt timestamp, nowtsdt timestamp, collected_at timestamptz NOT NULL,
    PRIMARY KEY (statid,chgerid,statupddt)
);
CREATE INDEX ON timeseries.ev_charger_status (statid,chgerid,collected_at DESC);
COMMENT ON TABLE timeseries.ev_charger_status IS 'EnergyHub 충전기별 최근 20개 상태 변경. 전체 원본은 NAS CSV에 보존';
GRANT USAGE ON SCHEMA timeseries TO ev_writer;
GRANT SELECT,INSERT,DELETE ON timeseries.ev_charger_status TO ev_writer;

CREATE VIEW hub_api.ev_charger_status AS SELECT * FROM timeseries.ev_charger_status;
CREATE VIEW hub_api.demand_5min AS
SELECT ts AS timestamp,current_demand,current_supply,supply_capacity,supply_reserve,
       reserve_rate,operation_reserve,is_holiday,day_type FROM timeseries.demand_5min;
CREATE VIEW hub_api.jeju_supply_demand AS SELECT * FROM timeseries.jeju_supply_demand_5min;
CREATE VIEW hub_api.heat_demand AS
SELECT ts AS timestamp,branch_name AS branch,branch_name AS station_name,heat_demand,
       heat_demand AS heat_demand_val,wind_direction,wind_speed,humidity,temperature
FROM research.heat_demand_1h;
CREATE VIEW hub_api.weather_station AS
SELECT branch_id AS id,branch_name AS name,address,lat,lon FROM catalog.heat_supply_branch;
CREATE VIEW hub_api.plants AS
SELECT site_id AS plant_id,site_name AS plant_name,operator,fuel_type,address,capacity_mw,lat,lon
FROM research.site WHERE operator IN ('nambu','namdong') AND fuel_type='solar';
CREATE VIEW hub_api.v_generation_hourly AS
SELECT ts AS timestamp,site_name AS plant_name,
       CASE WHEN operator='nambu' AND fuel_type='wind' THEN 'hangyoung' ELSE operator END AS operator,
       fuel_type,gen_kwh
FROM research.generation_1h WHERE fuel_type IN ('solar','wind');
CREATE VIEW hub_api.solar_latest AS
WITH last_per_unit AS MATERIALIZED (
 SELECT u.operator,g.ts,g.gen_kwh FROM research.unit u
 CROSS JOIN LATERAL (
   SELECT ts,gen_kwh FROM timeseries.generation_1h h
   WHERE h.unit_id=u.unit_id
   ORDER BY ts DESC LIMIT 1
 ) g WHERE u.operator IN ('nambu','namdong') AND u.fuel_type='solar' AND NOT EXISTS (
       SELECT FROM catalog.unit_data_quality q WHERE q.unit_id=u.unit_id
       AND q.quality='invalid' AND q.granularity IN ('all','hourly') AND q.valid_period @> g.ts::date)
)
SELECT operator,ts AS latest_ts,sum(gen_kwh)/1000 AS total_mw
FROM (SELECT *,max(ts) OVER (PARTITION BY operator) latest FROM last_per_unit) t
WHERE ts=latest GROUP BY operator,ts;
CREATE VIEW hub_api.heat_latest AS
SELECT b.branch_name AS branch,h.ts AS timestamp,h.temperature,h.humidity,h.wind_speed,h.wind_direction
FROM catalog.heat_supply_branch b CROSS JOIN LATERAL (
 SELECT * FROM timeseries.heat_demand_1h WHERE branch_id=b.branch_id ORDER BY ts DESC LIMIT 1
) h;
GRANT USAGE ON SCHEMA hub_api TO gis_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA hub_api TO gis_reader;
