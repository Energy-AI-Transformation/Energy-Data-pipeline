-- Run as postgres on DB1 and on DB2, after hub_api snapshots are available.
-- A new login is passwordless (cannot authenticate via SCRAM) until provisioned
-- separately with \password jeju_bridge_ro. Use distinct secrets per server.
\set ON_ERROR_STOP on
SELECT current_database() = 'energy_timeseries' AS db1,
       current_database() = 'energy_gis' AS db2 \gset
BEGIN;
DO $$
BEGIN
    IF current_database() NOT IN ('energy_timeseries','energy_gis') THEN
        RAISE EXCEPTION 'Expected DB1 or DB2';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='jeju_bridge_ro') THEN
        CREATE ROLE jeju_bridge_ro LOGIN CONNECTION LIMIT 12;
    END IF;
END $$;
ALTER ROLE jeju_bridge_ro SET default_transaction_read_only = on;
ALTER ROLE jeju_bridge_ro SET statement_timeout = '10s';
GRANT CONNECT ON DATABASE :"DBNAME" TO jeju_bridge_ro;

\if :db1
CREATE SCHEMA IF NOT EXISTS jeju_bridge AUTHORIZATION timeseries_owner;
SET LOCAL ROLE timeseries_owner;

CREATE OR REPLACE VIEW jeju_bridge.jeju_supply_demand AS
SELECT ts, demand_mw, supply_mw, wind_mw, solar_mw, renewable_total_mw
FROM timeseries.jeju_supply_demand_5min;

CREATE OR REPLACE VIEW jeju_bridge.plants WITH (security_barrier=true) AS
SELECT u.unit_id AS plant_id, u.source_name AS plant_name, u.unit_no,
       u.operator, u.fuel_type, u.region, u.capacity_mw, s.lat, s.lon, u.is_aggregate,
       CASE u.quality WHEN 'valid' THEN '정상' WHEN 'invalid' THEN '시간별무효'
            ELSE '미검증' END AS data_quality,
       lower(q.valid_period) AS hourly_valid_from, lower(q.valid_period) AS daily_valid_from,
       upper(q.valid_period) - 1 AS daily_valid_to, coalesce(u.reason, u.note) AS data_quality_note,
       s.sido, s.sigungu, s.address
FROM research.unit u JOIN catalog.site s USING (site_id)
LEFT JOIN catalog.unit_data_quality q ON q.unit_id=u.unit_id AND q.quality='valid'
    AND q.granularity='all' AND q.valid_period @> current_date
-- Only these two legacy plant IDs were published by the v1 API.
WHERE (u.unit_id=3 AND u.fuel_type='solar') OR (u.unit_id=51 AND u.fuel_type='wind');

-- DB1 research.generation_1h has already applied the valid periods and the
-- source's interval-start correction. No additional hour shift in the bridge.
-- Keep ORDER BY ts DESC LIMIT 1 indexable for each unit.
CREATE OR REPLACE VIEW jeju_bridge.generation AS
SELECT unit_id AS plant_id, ts AS timestamp, gen_kwh
FROM research.generation_1h
WHERE unit_id IN (SELECT plant_id FROM jeju_bridge.plants);

GRANT SELECT ON jeju_bridge.jeju_supply_demand, jeju_bridge.plants,
                jeju_bridge.generation TO jeju_bridge_ro;
\elif :db2
CREATE SCHEMA IF NOT EXISTS jeju_bridge AUTHORIZATION gis_owner;
SET LOCAL ROLE gis_owner;

-- Preserve entire lines, including HVDC portions outside the bounding box.
CREATE OR REPLACE VIEW jeju_bridge.power_line WITH (security_barrier=true) AS
SELECT * FROM power_grid.transmission_line WHERE geom IS NOT NULL
AND (sido='제주특별자치도' OR ST_Intersects(geom,ST_MakeEnvelope(126,33,127,33.7,4326)));
CREATE OR REPLACE VIEW jeju_bridge.substation WITH (security_barrier=true) AS
SELECT * FROM power_grid.substation WHERE ST_Intersects(geom,ST_MakeEnvelope(126,33,127,33.7,4326));
-- hub_api retains the v1 feature IDs and PV geometry coverage.
CREATE OR REPLACE VIEW jeju_bridge.power_plant WITH (security_barrier=true) AS
SELECT * FROM hub_api.power_plant WHERE ST_Intersects(geom,ST_MakeEnvelope(126,33,127,33.7,4326));
CREATE OR REPLACE VIEW jeju_bridge.pv_facility WITH (security_barrier=true) AS
SELECT * FROM hub_api.pv_facility WHERE ST_Intersects(geom,ST_MakeEnvelope(126,33,127,33.7,4326));
CREATE OR REPLACE VIEW jeju_bridge.kepco_grid WITH (security_barrier=true) AS
SELECT * FROM restricted.distribution_spare_capacity WHERE addr_do='제주특별자치도';

GRANT SELECT ON jeju_bridge.power_line, jeju_bridge.substation, jeju_bridge.power_plant,
                jeju_bridge.pv_facility, jeju_bridge.kepco_grid TO jeju_bridge_ro;
\endif
GRANT USAGE ON SCHEMA jeju_bridge TO jeju_bridge_ro;
COMMIT;
