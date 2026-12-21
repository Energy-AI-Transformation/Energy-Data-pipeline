CREATE SERVER gis FOREIGN DATA WRAPPER postgres_fdw
    OPTIONS (host 'gis-db', dbname 'energy_gis', updatable 'false', truncatable 'false');
CREATE SCHEMA from_gis AUTHORIZATION timeseries_owner;
GRANT USAGE ON FOREIGN SERVER gis TO timeseries_owner;
CREATE USER MAPPING FOR timeseries_owner SERVER gis OPTIONS (user 'timeseries_fdw', password :'password');
SET ROLE timeseries_owner;
IMPORT FOREIGN SCHEMA map LIMIT TO (research_sigungu_boundary) FROM SERVER gis INTO from_gis;
IMPORT FOREIGN SCHEMA power_grid LIMIT TO (research_substation,research_transmission_line) FROM SERVER gis INTO from_gis;
IMPORT FOREIGN SCHEMA facility LIMIT TO (research_solar_permit) FROM SERVER gis INTO from_gis;
CREATE VIEW research.substation AS SELECT * FROM from_gis.research_substation;
CREATE VIEW research.transmission_line AS SELECT * FROM from_gis.research_transmission_line;
CREATE VIEW research.solar_permit AS SELECT * FROM from_gis.research_solar_permit;
CREATE VIEW research.sigungu_boundary AS SELECT * FROM from_gis.research_sigungu_boundary;
COMMENT ON VIEW research.substation IS '변전소 하나. WGS84 도, 합산 불가';
COMMENT ON VIEW research.transmission_line IS '송전선로 하나. WGS84 WKT, 합산 불가';
COMMENT ON VIEW research.solar_permit IS '인허가 설비 하나. 용량 kW. removed_at과 중복 여부 확인 후 합산';
COMMENT ON VIEW research.sigungu_boundary IS '시군구 하나. WGS84 WKT, 합산 불가';
GRANT SELECT ON research.substation,research.transmission_line,research.solar_permit,research.sigungu_boundary TO research_ro;
