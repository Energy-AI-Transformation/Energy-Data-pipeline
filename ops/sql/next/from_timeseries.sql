CREATE SERVER timeseries FOREIGN DATA WRAPPER postgres_fdw
    OPTIONS (host 'timeseries-db', dbname 'energy_timeseries', updatable 'false', truncatable 'false');
GRANT USAGE ON FOREIGN SERVER timeseries TO gis_owner;
CREATE USER MAPPING FOR gis_owner SERVER timeseries OPTIONS (user 'gis_reader', password :'password');
SET ROLE gis_owner;
IMPORT FOREIGN SCHEMA catalog LIMIT TO (site,unit) FROM SERVER timeseries INTO from_timeseries;
CREATE VIEW from_timeseries.site_geom AS
SELECT s.*, ST_SetSRID(ST_MakePoint(lon,lat),4326)::geometry(Point,4326) AS geom FROM from_timeseries.site s;
GRANT USAGE ON SCHEMA from_timeseries TO hub_app, gis_writer;
GRANT SELECT ON from_timeseries.site_geom TO hub_app, gis_writer;
