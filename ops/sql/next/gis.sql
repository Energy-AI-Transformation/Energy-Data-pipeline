CREATE EXTENSION postgis;
CREATE EXTENSION postgres_fdw;
CREATE SCHEMA map AUTHORIZATION gis_owner;
CREATE SCHEMA power_grid AUTHORIZATION gis_owner;
CREATE SCHEMA facility AUTHORIZATION gis_owner;
CREATE SCHEMA restricted AUTHORIZATION gis_owner;
CREATE SCHEMA from_timeseries AUTHORIZATION gis_owner;
SET ROLE gis_owner;

CREATE TABLE map.sigungu_boundary (
    sigungu_code text PRIMARY KEY CHECK (sigungu_code ~ '^[0-9]{5}$'),
    sigungu_name text NOT NULL, name_en text, base_year smallint, geom geometry(MultiPolygon,4326) NOT NULL
);
CREATE TABLE map.sigungu_code_history (
    sigungu_code_raw text PRIMARY KEY CHECK (sigungu_code_raw ~ '^[0-9]{5}$'),
    sigungu_code text NOT NULL REFERENCES map.sigungu_boundary, changed_on date,
    CHECK (sigungu_code_raw <> sigungu_code)
);
CREATE TABLE map.land_cover (
    id bigint PRIMARY KEY, gid bigint, l2_code text, l2_name text, img_name text, img_date text,
    inx_num text, sido text, geom geometry(MultiPolygon,4326) NOT NULL
);
CREATE TABLE map.road (
    id bigint PRIMARY KEY, osm_id bigint, highway text, name text, ref text, tunnel text,
    bridge text, lanes text, surface text, layer text, geom geometry(LineString,4326) NOT NULL
);
CREATE TABLE map.grid_500m (
    cell_id int PRIMARY KEY, sigungu_code text REFERENCES map.sigungu_boundary,
    geom_4326 geometry(Polygon,4326) NOT NULL, geom_5179 geometry(Polygon,5179) NOT NULL,
    centroid_5179 geometry(Point,5179) NOT NULL, y_g_obs int
);
CREATE TABLE power_grid.substation (
    id int PRIMARY KEY, name text, name_en text, geom geometry(Point,4326) NOT NULL,
    voltage text, sub_type text, frequency text, operator text, osm_id bigint, sido text
);
CREATE TABLE power_grid.transmission_line (
    id int PRIMARY KEY, name text, geom geometry(LineString,4326) NOT NULL,
    power_type text, voltage text, sido text
);
CREATE TABLE power_grid.transmission_line_endpoint (
    cluster_id bigint PRIMARY KEY, line_count bigint, geom geometry(Point,4326) NOT NULL, sido text,
    nearest_sub_id int REFERENCES power_grid.substation, dist_to_nearest_sub_m numeric, has_known_sub boolean
);
CREATE TABLE restricted.distribution_spare_capacity (
    id int PRIMARY KEY, addr_do text, addr_si text, addr_gu text, addr_lidong text, addr_li text,
    addr_jibun text, subst_nm text, subst_cd text, subst_pwr numeric, subst_capa numeric,
    g_subst_capa numeric, mtr_no text, mtr_pwr numeric, mtr_capa numeric, g_mtr_capa numeric,
    dl_nm text, dl_cd text, dl_pwr numeric, dl_capa numeric, g_dl_capa numeric,
    vol_1 numeric, vol_2 numeric, vol_3 numeric, crawled_at timestamptz
);
CREATE TABLE restricted.distribution_spare_capacity_location (
    id int PRIMARY KEY, subst_cd text, subst_nm text, addr_query text, geom geometry(Point,4326),
    mx float8, my float8, geocode_ok boolean, created_at timestamptz
);

CREATE TABLE facility.solar_permit (
    facility_id int GENERATED ALWAYS AS IDENTITY (MINVALUE 0 START 0) PRIMARY KEY,
    permit_key text NOT NULL UNIQUE CHECK (permit_key ~ '^(permit:[^:]+:.+|addr:[0-9a-f]{16})$'),
    name text, capacity_kw numeric, address text, sido text, sigungu text,
    sigungu_code text REFERENCES map.sigungu_boundary, sigungu_code_raw text,
    geom geometry(Point,4326),
    coord_source text CHECK (coord_source IN ('source','kakao','vworld','naver','manual')),
    coord_quality text NOT NULL DEFAULT 'none' CHECK (coord_quality IN ('exact','near','parent','failed','none')),
    self_use boolean, license_date date, start_date date, source_file text, site_id int, removed_at date,
    CHECK ((geom IS NULL) = (coord_quality IN ('none','failed'))),
    CHECK ((geom IS NULL) = (coord_source IS NULL)),
    CHECK (geom IS NULL OR (NOT ST_IsEmpty(geom) AND ST_X(geom) BETWEEN -180 AND 180 AND ST_Y(geom) BETWEEN -90 AND 90))
);
CREATE INDEX ON facility.solar_permit (site_id) WHERE site_id IS NOT NULL;
CREATE INDEX ON facility.solar_permit (sigungu_code);
CREATE TABLE facility.solar_permit_source_row (
    facility_id int NOT NULL REFERENCES facility.solar_permit, source_file text,
    source_row int CHECK (source_row > 0), source_kind text, source_org text,
    PRIMARY KEY (source_file,source_row)
);
CREATE INDEX ON facility.solar_permit_source_row (facility_id);
CREATE TABLE facility.solar_permit_stats_recloud (
    sigungu_code text REFERENCES map.sigungu_boundary, collected_at date,
    capacity_band smallint CHECK (capacity_band BETWEEN 1 AND 4),
    license_count int CHECK (license_count >= 0), report_count int CHECK (report_count >= 0),
    source_code_raw text, PRIMARY KEY (sigungu_code,collected_at,capacity_band)
);
CREATE TABLE facility.power_plant_osm (
    osm_id bigint PRIMARY KEY, name text, name_en text, geom geometry(Point,4326) NOT NULL,
    power_type text, plant_source text, plant_output text, plant_method text, operator text, sido text
);
CREATE TABLE facility.ev_charger_location (
    station_id text, charger_id text, station_name text, address text, location text,
    charger_type text, operator text, geom geometry(Point,4326), PRIMARY KEY (station_id,charger_id)
);
DO $$
DECLARE g record;
BEGIN
    FOR g IN SELECT * FROM geometry_columns
        WHERE f_table_schema IN ('map','power_grid','facility','restricted')
    LOOP
        EXECUTE format('CREATE INDEX ON %I.%I USING gist (%I)', g.f_table_schema,g.f_table_name,g.f_geometry_column);
    END LOOP;
END $$;

-- DB1에는 PostGIS가 없으므로 좌표와 WKT만 전달한다.
CREATE VIEW power_grid.research_substation AS
SELECT id,name,name_en,voltage,sub_type,frequency,operator,osm_id,sido,ST_X(geom) AS lon,ST_Y(geom) AS lat
FROM power_grid.substation;
CREATE VIEW power_grid.research_transmission_line AS
SELECT id,name,power_type,voltage,sido,ST_AsText(geom) AS wkt FROM power_grid.transmission_line;
CREATE VIEW facility.research_solar_permit AS
SELECT facility_id,name,capacity_kw,sido,sigungu,sigungu_code,coord_source,coord_quality,
       self_use,license_date,start_date,site_id,removed_at,ST_X(geom) AS lon,ST_Y(geom) AS lat
FROM facility.solar_permit;
CREATE VIEW map.research_sigungu_boundary AS
SELECT sigungu_code,sigungu_name,base_year,ST_AsText(geom) AS wkt FROM map.sigungu_boundary;

COMMENT ON TABLE map.sigungu_boundary IS '현행 시군구 1곳. WGS84 도, 합산 불가';
COMMENT ON TABLE map.sigungu_code_history IS '옛 시군구 코드 한 건과 현행 코드. 단위 없음, 합산 불가';
COMMENT ON TABLE map.land_cover IS '토지피복 도형 하나. WGS84 도, 합산 불가';
COMMENT ON TABLE map.road IS '도로 구간 하나. WGS84 도, 합산 불가';
COMMENT ON TABLE map.grid_500m IS '500m 격자 한 칸. WGS84 도와 EPSG 5179 m, 좌표 합산 불가';
COMMENT ON TABLE power_grid.substation IS '변전소 한 곳. WGS84 도, 합산 불가';
COMMENT ON TABLE power_grid.transmission_line IS '송전선로 하나. WGS84 도, 합산 불가';
COMMENT ON TABLE power_grid.transmission_line_endpoint IS '송전선로 끝점 군집 하나. 최근접 거리 m, 합산 불가';
COMMENT ON TABLE restricted.distribution_spare_capacity IS '주소별 배전망 접속 여유용량 원천 한 행. 원천 단위, 동일 설비 중복 합산 금지';
COMMENT ON TABLE restricted.distribution_spare_capacity_location IS '배전망 주소 지오코딩 한 건. WGS84 도, 합산 불가';
COMMENT ON TABLE facility.solar_permit IS '인허가 설비 하나. 용량 kW, 소실 및 중복 제외 후 합산 가능';
COMMENT ON TABLE facility.solar_permit_source_row IS '설비와 원본 파일 행 하나의 대응. 단위 없음, 합산 불가';
COMMENT ON TABLE facility.solar_permit_stats_recloud IS '수집일·시군구·용량 구간별 허가 및 신고 건수. 수집일 간 합산 불가';
COMMENT ON TABLE facility.power_plant_osm IS 'OSM 발전소 하나. WGS84 도, 합산 불가';
COMMENT ON TABLE facility.ev_charger_location IS '충전소별 충전기 하나. WGS84 도, 합산 불가';

GRANT USAGE ON SCHEMA map, power_grid, facility TO gis_writer, timeseries_fdw, hub_app;
GRANT USAGE ON SCHEMA restricted TO gis_writer, restricted_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA restricted TO restricted_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA map,power_grid,facility TO hub_app;
GRANT SELECT ON map.research_sigungu_boundary, power_grid.research_substation,
    power_grid.research_transmission_line, facility.research_solar_permit TO timeseries_fdw;
GRANT SELECT,INSERT,UPDATE ON ALL TABLES IN SCHEMA map,power_grid,facility,restricted TO gis_writer;
REVOKE UPDATE ON facility.solar_permit FROM gis_writer;
GRANT UPDATE (permit_key,name,capacity_kw,address,sido,sigungu,sigungu_code,sigungu_code_raw,
    geom,coord_source,coord_quality,self_use,license_date,start_date,source_file,site_id,removed_at)
    ON facility.solar_permit TO gis_writer;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA facility TO gis_writer;
GRANT USAGE ON SCHEMA facility, map TO reconcile_ro;
GRANT SELECT (sigungu_code) ON map.sigungu_boundary TO reconcile_ro;
GRANT SELECT (facility_id,site_id) ON facility.solar_permit TO reconcile_ro;
RESET ROLE;
