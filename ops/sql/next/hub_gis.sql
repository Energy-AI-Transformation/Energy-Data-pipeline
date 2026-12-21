-- Run with psql -1 after hub_snapshot.py and hub_timeseries.sql.
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE ROLE ev_writer LOGIN PASSWORD :'ev_password';
CREATE ROLE hub_tiles LOGIN PASSWORD :'tiles_password';
GRANT CONNECT,TEMP ON DATABASE energy_gis TO ev_writer;
GRANT CONNECT ON DATABASE energy_gis TO hub_tiles;
ALTER ROLE hub_tiles SET default_transaction_read_only = on;
ALTER ROLE hub_app IN DATABASE energy_gis SET search_path = hub_api,public;
ALTER ROLE hub_app IN DATABASE energy_gis SET default_transaction_read_only = on;
CREATE SCHEMA hub_tiles AUTHORIZATION gis_owner;
SET ROLE gis_owner;
IMPORT FOREIGN SCHEMA hub_api FROM SERVER timeseries INTO from_timeseries;
CREATE VIEW hub_api.solar_latest AS SELECT * FROM from_timeseries.solar_latest;
CREATE VIEW hub_api.heat_latest AS SELECT * FROM from_timeseries.heat_latest;
CREATE VIEW hub_api.demand_5min AS SELECT * FROM from_timeseries.demand_5min;
CREATE VIEW hub_api.jeju_supply_demand AS SELECT * FROM from_timeseries.jeju_supply_demand;
CREATE VIEW hub_api.heat_demand AS SELECT * FROM from_timeseries.heat_demand;
CREATE VIEW hub_api.plants AS SELECT * FROM from_timeseries.plants;
CREATE VIEW hub_api.v_generation_hourly AS SELECT * FROM from_timeseries.v_generation_hourly;
CREATE VIEW hub_api.ev_charger_status AS SELECT * FROM from_timeseries.ev_charger_status;
CREATE VIEW hub_api.weather_station AS
SELECT id,name,address,'heat_demand'::text AS station_type,
       ST_SetSRID(ST_MakePoint(lon,lat),4326)::geometry(Point,4326) AS geom
FROM from_timeseries.weather_station;
CREATE VIEW hub_api.substation AS SELECT * FROM power_grid.substation;
CREATE VIEW hub_api.power_line AS SELECT * FROM power_grid.transmission_line;
CREATE VIEW hub_api.landcover AS SELECT * FROM map.land_cover;
ALTER TABLE facility.ev_charger_location
    ADD COLUMN collected_at timestamptz,
    ADD COLUMN details jsonb;
CREATE INDEX ev_charger_snapshot_idx ON facility.ev_charger_location (collected_at);
GRANT USAGE ON SCHEMA facility TO ev_writer;
GRANT SELECT,INSERT,UPDATE ON facility.ev_charger_location TO ev_writer;
CREATE VIEW hub_api.ev_charger_latest AS
SELECT station_id AS statid,charger_id AS chgerid,station_name AS statnm,address AS addr,
       location,charger_type AS chgertype,operator AS businm,geom,
       ST_X(geom) AS lng,ST_Y(geom) AS lat,collected_at,d.*
FROM facility.ev_charger_location
CROSS JOIN LATERAL jsonb_to_record(details) AS d(
    addrdetail text, usetime text, busiid text, bnm text, busicall text, stat text, method text,
    powertype text, zcode text, zscode text, kind text, kinddetail text, parkingfree text,
    note text, limityn text, limitdetail text, delyn text, deldetail text, trafficyn text,
    floornum text, floortype text, maker text, output float8, year integer,
    statupddt timestamp, lasttsdt timestamp, lasttedt timestamp, nowtsdt timestamp)
WHERE collected_at=(SELECT MAX(collected_at) FROM facility.ev_charger_location);
GRANT USAGE ON SCHEMA hub_api TO hub_app;
GRANT SELECT ON ALL TABLES IN SCHEMA hub_api TO hub_app;

-- Martin can discover only the seven nginx-allowed layers. No raw phone/address fields.
CREATE VIEW hub_tiles.pv_facility AS
SELECT id,name,status,capacity_kw,install_year,install_type,geom FROM hub_api.pv_facility;
CREATE VIEW hub_tiles.ev_charger_latest AS
SELECT station_id AS statid,charger_id AS chgerid,station_name AS statnm,charger_type AS chgertype,
       operator AS businm,details->>'stat' AS stat,(details->>'output')::float8 AS output,geom
FROM facility.ev_charger_location
WHERE collected_at=(SELECT MAX(collected_at) FROM facility.ev_charger_location);
CREATE VIEW hub_tiles.substation AS SELECT * FROM power_grid.substation;
CREATE VIEW hub_tiles.power_plant AS SELECT * FROM hub_api.power_plant;
CREATE VIEW hub_tiles.power_line AS SELECT * FROM power_grid.transmission_line;
CREATE VIEW hub_tiles.road AS SELECT * FROM map.road;
CREATE VIEW hub_tiles.landcover AS SELECT * FROM map.land_cover;
GRANT USAGE ON SCHEMA hub_tiles TO hub_tiles;
GRANT SELECT ON ALL TABLES IN SCHEMA hub_tiles TO hub_tiles;
