-- energy-hub-db 공간자료를 energy_gis 로 옮긴다. solar_permit, solar_permit_source_row 는 제외.
-- 전제: old_public(원본 public), old_research(원본 research) 스키마에 postgres_fdw 로 IMPORT 완료.
-- psql stdin 으로 실행하고 BEGIN/COMMIT 은 호출자가 연다. 한 트랜잭션에 step 하나.
--   step 순서: base → ev → grid → capacity_location → road → capacity → land_cover → verify
--   큰 테이블은 from_id, to_id(양끝 포함)로 나눈다. 생략하면 전체다.
--   예) (echo 'BEGIN;'; cat migrate_gis.sql; echo 'COMMIT;') |
--       psql -X -v ON_ERROR_STOP=1 -v step=land_cover -v from_id=1 -v to_id=500000 ...
-- 재실행: 있는 행은 건너뛰고, 범위 안의 원본과 대상이 전 컬럼 일치하지 않으면 오류로 롤백한다.
\set ON_ERROR_STOP on
\if :{?from_id}
\else
\set from_id 0
\endif
\if :{?to_id}
\else
\set to_id 9223372036854775807
\endif

CREATE OR REPLACE FUNCTION pg_temp.must(ok boolean, message text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF ok IS NOT TRUE THEN RAISE EXCEPTION '검증 실패: %', message; END IF;
END $$;

-- 임시 테이블 stage 를 target 에 넣고 같은 범위를 전 컬럼 대조한다. 원본은 stage 를 만들 때 한 번만 읽는다.
CREATE OR REPLACE FUNCTION pg_temp.load(target regclass, key text, lo bigint DEFAULT NULL, hi bigint DEFAULT NULL)
RETURNS text LANGUAGE plpgsql AS $$
DECLARE
    cols text; scope text := 'true'; g record;
    bad bigint; inserted bigint; n_stage bigint; n_target bigint;
BEGIN
    SELECT string_agg(quote_ident(attname), ',' ORDER BY attnum) INTO cols
    FROM pg_attribute WHERE attrelid = 'pg_temp.stage'::regclass AND attnum > 0 AND NOT attisdropped;
    IF lo IS NOT NULL THEN scope := format('%I BETWEEN %s AND %s', key, lo, hi); END IF;

    -- PostGIS 는 SRID 0 도형을 4326 컬럼에 넣으면 오류 없이 4326 으로 바꿔 적는다. 넣기 전에 막는다.
    FOR g IN SELECT attname, postgis_typmod_srid(atttypmod) AS srid FROM pg_attribute
        WHERE attrelid = target AND atttypid = 'geometry'::regtype AND NOT attisdropped
    LOOP
        EXECUTE format('SELECT count(*) FROM pg_temp.stage WHERE ST_SRID(%1$I) <> %2$s OR ST_IsEmpty(%1$I)
            OR NOT %1$I @ ST_Transform(ST_MakeEnvelope(124,33,132,39,4326), %2$s)', g.attname, g.srid) INTO bad;
        PERFORM pg_temp.must(bad = 0, format('%s.%s SRID·빈 도형·한반도 범위 밖 %s행', target, g.attname, bad));
    END LOOP;

    EXECUTE format('INSERT INTO %s (%s) SELECT %s FROM pg_temp.stage ON CONFLICT DO NOTHING', target, cols, cols);
    GET DIAGNOSTICS inserted = ROW_COUNT;
    SELECT count(*) INTO n_stage FROM pg_temp.stage;
    EXECUTE format('SELECT count(*) FROM %s WHERE %s', target, scope) INTO n_target;
    EXECUTE format('SELECT count(*) FROM (SELECT %1$s FROM pg_temp.stage EXCEPT ALL SELECT %1$s FROM %2$s WHERE %3$s) d',
        cols, target, scope) INTO bad;
    PERFORM pg_temp.must(n_stage = n_target AND bad = 0,
        format('%s 원본 %s행, 대상 %s행, 값 불일치 %s행', target, n_stage, n_target, bad));
    DROP TABLE pg_temp.stage;
    RETURN format('%s: 신규 %s행, 범위 안 %s행 일치', target, inserted, n_target);
END $$;

-- admin_boundary 와 grid_500m 의 sig_cd 는 통계청(SGIS) 2018 코드다. 행정표준코드와 번호가 겹치므로
-- (31110 은 SGIS 과천시, 행정표준 울산 중구) sigungu_code_history 에 넣지 않고 이주 중에만 쓴다.
CREATE OR REPLACE TEMP VIEW sigungu_map AS
SELECT admin_sig_cd::text AS sgis_code, admin_sig_kor_nm::text AS sgis_name,
       CASE source_code WHEN '47720' THEN '27720' ELSE source_code END::text AS sigungu_code
FROM old_public.mv_recloud_license_region_map WHERE admin_sig_cd IS NOT NULL
UNION ALL
-- RE:Cloud 가 시 단위로만 주는 11개 시의 일반구
VALUES ('31011','수원시장안구','41111'), ('31012','수원시권선구','41113'),
       ('31013','수원시팔달구','41115'), ('31014','수원시영통구','41117'),
       ('31021','성남시수정구','41131'), ('31022','성남시중원구','41133'), ('31023','성남시분당구','41135'),
       ('31041','안양시만안구','41171'), ('31042','안양시동안구','41173'),
       ('31091','안산시상록구','41271'), ('31092','안산시단원구','41273'),
       ('31101','고양시덕양구','41281'), ('31103','고양시일산동구','41285'), ('31104','고양시일산서구','41287'),
       ('31191','용인시처인구','41461'), ('31192','용인시기흥구','41463'), ('31193','용인시수지구','41465'),
       ('33041','청주시상당구','43111'), ('33042','청주시서원구','43112'),
       ('33043','청주시흥덕구','43113'), ('33044','청주시청원구','43114'),
       ('34011','천안시동남구','44131'), ('34012','천안시서북구','44133'),
       ('35011','전주시완산구','52111'), ('35012','전주시덕진구','52113'),
       ('37011','포항시남구','47111'), ('37012','포항시북구','47113'),
       ('38111','창원시의창구','48121'), ('38112','창원시성산구','48123'), ('38113','창원시마산합포구','48125'),
       ('38114','창원시마산회원구','48127'), ('38115','창원시진해구','48129');

SELECT pg_temp.must(:'step' IN ('base','ev','grid','capacity_location','road','capacity','land_cover','verify'),
                    '알 수 없는 step');
DROP TABLE IF EXISTS pg_temp.stage;
SELECT :'step' = 'base' AS do_base, :'step' = 'ev' AS do_ev, :'step' = 'grid' AS do_grid,
       :'step' = 'capacity_location' AS do_capacity_location, :'step' = 'road' AS do_road,
       :'step' = 'capacity' AS do_capacity, :'step' = 'land_cover' AS do_land_cover,
       :'step' = 'verify' AS do_verify \gset

\if :do_base
SELECT pg_temp.must(count(*) = 250 AND count(DISTINCT m.sgis_code) = 250 AND count(DISTINCT m.sigungu_code) = 250
                    AND bool_and(b.sig_kor_nm = m.sgis_name), '시군구 코드 대응 250건')
FROM sigungu_map m LEFT JOIN old_public.admin_boundary b ON b.sig_cd = m.sgis_code;

-- 원본 45곳은 점이 모자란 조각이 섞인 무효 도형이다. 면만 남겨 고친다.
CREATE TEMP TABLE stage AS
SELECT m.sigungu_code,
       CASE m.sigungu_code WHEN '28177' THEN '미추홀구' ELSE b.sig_kor_nm END AS sigungu_name,
       CASE m.sigungu_code WHEN '28177' THEN 'Michuhol-gu' ELSE b.sig_eng_nm END AS name_en,
       b.base_year::smallint AS base_year,
       CASE WHEN ST_IsValid(b.geom) THEN b.geom
            ELSE ST_Multi(ST_CollectionExtract(ST_MakeValid(b.geom), 3)) END AS geom
FROM old_public.admin_boundary b LEFT JOIN sigungu_map m ON m.sgis_code = b.sig_cd;
SELECT pg_temp.must(bool_and(ST_IsValid(s.geom) AND abs(ST_Area(s.geom) / ST_Area(b.geom) - 1) < 1e-5),
                    '시군구 도형 보정 전후 면적')
FROM stage s JOIN sigungu_map m USING (sigungu_code) JOIN old_public.admin_boundary b ON b.sig_cd = m.sgis_code;
SELECT pg_temp.load('map.sigungu_boundary', 'sigungu_code');

-- 행정표준코드끼리의 개편만 담는다.
CREATE TEMP TABLE stage AS
SELECT CASE left(sigungu_code, 2) WHEN '51' THEN '42' ELSE '45' END || right(sigungu_code, 3) AS sigungu_code_raw,
       sigungu_code,
       CASE left(sigungu_code, 2) WHEN '51' THEN date '2023-06-11' ELSE date '2024-01-18' END AS changed_on
FROM map.sigungu_boundary WHERE left(sigungu_code, 2) IN ('51', '52')
UNION ALL VALUES ('47720', '27720', date '2023-07-01'), ('28170', '28177', date '2018-07-01');
SELECT pg_temp.must(count(*) = 35 AND count(b.sigungu_code) = 0, '옛 코드 35건, 현행 코드와 겹침 없음')
FROM stage s LEFT JOIN map.sigungu_boundary b ON b.sigungu_code = s.sigungu_code_raw;
SELECT pg_temp.load('map.sigungu_code_history', 'sigungu_code_raw');

CREATE TEMP TABLE stage AS
SELECT id, name, name_en, geom, voltage, sub_type, frequency, operator, osm_id, sido FROM old_public.substation;
SELECT pg_temp.load('power_grid.substation', 'id');

CREATE TEMP TABLE stage AS SELECT id, name, geom, power_type, voltage, sido FROM old_public.power_line;
SELECT pg_temp.load('power_grid.transmission_line', 'id');

-- 원본 컬럼은 SRID 선언이 없지만 행마다 4326 이 적혀 있다. 저장된 변전소 거리를 다시 재서 확인한다.
CREATE TEMP TABLE stage AS
SELECT cluster_id, line_count, geom, sido, nearest_sub_id, dist_to_nearest_sub_m, has_known_sub
FROM old_research.line_endpoint_clusters;
SELECT pg_temp.must(bool_and(ST_SRID(e.geom) = 4326 AND
           abs(ST_Distance(e.geom::geography, s.geom::geography) - e.dist_to_nearest_sub_m) < 1), '선로 끝점 좌표계')
FROM stage e LEFT JOIN power_grid.substation s ON s.id = e.nearest_sub_id;
SELECT pg_temp.load('power_grid.transmission_line_endpoint', 'cluster_id');

-- 시도 경계의 발전소 8곳이 시도만 다르게 두 번 수집됐다. 좌표가 속한(경계 밖이면 가장 가까운) 시도의 행을 남긴다.
-- 26135489 는 두 시도까지 거리가 같아 작은 id 를 남긴다.
CREATE TEMP TABLE dropped (id int);
INSERT INTO dropped VALUES (542), (12157), (495), (107), (108), (110), (514), (200);
SELECT pg_temp.must(count(*) = 8 AND bool_and((to_jsonb(d) - 'id' - 'sido') = (to_jsonb(k) - 'id' - 'sido')),
                    'OSM 발전소 중복 8건은 시도만 다름')
FROM old_public.power_plant d JOIN dropped USING (id)
JOIN old_public.power_plant k ON k.osm_id = d.osm_id AND k.id <> d.id;
CREATE TEMP TABLE stage AS
SELECT osm_id, name, name_en, geom, power_type, plant_source, plant_output, plant_method, operator, sido
FROM old_public.power_plant WHERE id NOT IN (SELECT id FROM dropped);
DROP TABLE dropped;
SELECT pg_temp.load('facility.power_plant_osm', 'osm_id');

-- 230행 중 direct 218행만 시군구 하나에 대응한다. 47720 은 27720(군위)과 같은 값이고,
-- 나머지 11행은 첫 일반구 코드를 달고 있지만 시 전체 합계라 구 코드로 넣으면 틀린다.
SELECT pg_temp.must(count(*) FILTER (WHERE query_type = 'direct') = 218
                    AND count(*) FILTER (WHERE query_type = 'city_aggregate') = 11
                    AND count(*) FILTER (WHERE query_type = 'code_remap' AND source_code = '47720') = 1
                    AND count(*) = 230
                    AND bool_and(engy_1_tot = permit_cnt_1 + permit_cnt_2 + permit_cnt_3 + permit_cnt_4
                             AND engy_2_tot = report_cnt_1 + report_cnt_2 + report_cnt_3 + report_cnt_4),
                    'RE:Cloud 행 구성과 구간 합계')
FROM old_public.recloud_license_status;
SELECT pg_temp.must(count(*) = 1 AND bool_and(
           (a.permit_cnt_1, a.permit_cnt_2, a.permit_cnt_3, a.permit_cnt_4, a.report_cnt_1, a.report_cnt_2, a.report_cnt_3, a.report_cnt_4)
         = (b.permit_cnt_1, b.permit_cnt_2, b.permit_cnt_3, b.permit_cnt_4, b.report_cnt_1, b.report_cnt_2, b.report_cnt_3, b.report_cnt_4)),
           '군위 이중 행')
FROM old_public.recloud_license_status a JOIN old_public.recloud_license_status b USING (collected_at)
WHERE a.source_code = '47720' AND b.source_code = '27720';
CREATE TEMP TABLE stage AS
SELECT r.source_code::text AS sigungu_code, r.collected_at, v.capacity_band::smallint AS capacity_band,
       v.license_count, v.report_count, r.source_code::text AS source_code_raw
FROM old_public.recloud_license_status r
CROSS JOIN LATERAL (VALUES (1, permit_cnt_1, report_cnt_1), (2, permit_cnt_2, report_cnt_2),
                           (3, permit_cnt_3, report_cnt_3), (4, permit_cnt_4, report_cnt_4)
                   ) v(capacity_band, license_count, report_count)
WHERE r.query_type = 'direct';
SELECT pg_temp.load('facility.solar_permit_stats_recloud', 'sigungu_code');
\endif

\if :do_ev
-- (125, 33) 은 전국 24개 충전소가 함께 쓰는 자리표시 좌표라 비운다. 'null' 은 원본 API 의 빈값 문자열이다.
CREATE TEMP TABLE stage AS
SELECT statid AS station_id, chgerid AS charger_id, statnm AS station_name, addr AS address,
       nullif(location, 'null') AS location, chgertype AS charger_type, businm AS operator,
       CASE WHEN lng = 125 AND lat = 33 THEN NULL ELSE geom END AS geom
FROM old_public.ev_charger_latest;
SELECT pg_temp.load('facility.ev_charger_location', 'station_id');
\endif

\if :do_grid
CREATE TEMP TABLE stage AS
SELECT g.grid_id AS cell_id, g.sig_cd, m.sigungu_code, g.geom_4326, g.geom_5179, g.centroid_5179, g.y_g_obs
FROM old_research.grid_500m g LEFT JOIN sigungu_map m ON m.sgis_code = g.sig_cd
WHERE g.grid_id BETWEEN :from_id AND :to_id;
SELECT pg_temp.must(count(*) = 0, '격자 시군구 코드 누락 또는 두 좌표계 중심 1m 초과') FROM stage
WHERE (sig_cd IS NULL) <> (sigungu_code IS NULL)
   OR ST_Distance(ST_Transform(ST_Centroid(geom_4326), 5179), centroid_5179) > 1;
ALTER TABLE stage DROP COLUMN sig_cd;
SELECT pg_temp.load('map.grid_500m', 'cell_id', :from_id, :to_id);
\endif

\if :do_capacity_location
CREATE TEMP TABLE stage AS
SELECT id, subst_cd, subst_nm, addr_query, ST_SetSRID(ST_MakePoint(lon, lat), 4326) AS geom,
       mx, my, geocode_ok, created_at
FROM old_research.kepco_geocoded WHERE id BETWEEN :from_id AND :to_id;
SELECT pg_temp.must(count(*) = 0, '지오코딩 성공 여부와 좌표 유무') FROM stage
WHERE geocode_ok IS DISTINCT FROM (geom IS NOT NULL);
SELECT pg_temp.load('restricted.distribution_spare_capacity_location', 'id', :from_id, :to_id);
\endif

\if :do_road
CREATE TEMP TABLE stage AS
SELECT id, osm_id, highway, name, ref, tunnel, bridge, lanes, surface, layer, geom
FROM old_public.road WHERE id BETWEEN :from_id AND :to_id;
SELECT pg_temp.load('map.road', 'id', :from_id, :to_id);
\endif

\if :do_capacity
CREATE TEMP TABLE stage AS
SELECT id, addr_do, addr_si, addr_gu, addr_lidong, addr_li, addr_jibun, subst_nm, subst_cd, subst_pwr, subst_capa,
       g_subst_capa, mtr_no, mtr_pwr, mtr_capa, g_mtr_capa, dl_nm, dl_cd, dl_pwr, dl_capa, g_dl_capa,
       vol_1, vol_2, vol_3, crawled_at
FROM old_research.kepco_grid WHERE id BETWEEN :from_id AND :to_id;
SELECT pg_temp.load('restricted.distribution_spare_capacity', 'id', :from_id, :to_id);
\endif

\if :do_land_cover
CREATE TEMP TABLE stage AS
SELECT id, gid, l2_code, l2_name, img_name, img_date, inx_num, sido, geom
FROM old_public.landcover WHERE id BETWEEN :from_id AND :to_id;
SELECT pg_temp.load('map.land_cover', 'id', :from_id, :to_id);
\endif

\if :do_verify
-- 청크 사이에 빠진 범위가 없는지 전체 행 수로 확인한다. 값은 각 step 이 이미 대조했다.
CREATE TEMP TABLE result AS
SELECT *, source_rows - excluded = target_rows AS ok FROM (VALUES
    ('map.sigungu_boundary', (SELECT count(*) FROM old_public.admin_boundary), 0, (SELECT count(*) FROM map.sigungu_boundary)),
    ('map.sigungu_code_history', 35, 0, (SELECT count(*) FROM map.sigungu_code_history)),
    ('map.grid_500m', (SELECT count(*) FROM old_research.grid_500m), 0, (SELECT count(*) FROM map.grid_500m)),
    ('map.road', (SELECT count(*) FROM old_public.road), 0, (SELECT count(*) FROM map.road)),
    ('map.land_cover', (SELECT count(*) FROM old_public.landcover), 0, (SELECT count(*) FROM map.land_cover)),
    ('power_grid.substation', (SELECT count(*) FROM old_public.substation), 0, (SELECT count(*) FROM power_grid.substation)),
    ('power_grid.transmission_line', (SELECT count(*) FROM old_public.power_line), 0, (SELECT count(*) FROM power_grid.transmission_line)),
    ('power_grid.transmission_line_endpoint', (SELECT count(*) FROM old_research.line_endpoint_clusters), 0,
        (SELECT count(*) FROM power_grid.transmission_line_endpoint)),
    ('restricted.distribution_spare_capacity', (SELECT count(*) FROM old_research.kepco_grid), 0,
        (SELECT count(*) FROM restricted.distribution_spare_capacity)),
    ('restricted.distribution_spare_capacity_location', (SELECT count(*) FROM old_research.kepco_geocoded), 0,
        (SELECT count(*) FROM restricted.distribution_spare_capacity_location)),
    ('facility.power_plant_osm', (SELECT count(*) FROM old_public.power_plant), 8, (SELECT count(*) FROM facility.power_plant_osm)),
    ('facility.solar_permit_stats_recloud', (SELECT count(*) FROM old_public.recloud_license_status) * 4, 48,
        (SELECT count(*) FROM facility.solar_permit_stats_recloud)),
    ('facility.ev_charger_location', (SELECT count(*) FROM old_public.ev_charger_latest), 0,
        (SELECT count(*) FROM facility.ev_charger_location))
) v(table_name, source_rows, excluded, target_rows);
TABLE result;
SELECT pg_temp.must(bool_and(ok), '전체 행 수: ' || coalesce(string_agg(table_name, ', ') FILTER (WHERE NOT ok), ''))
FROM result;
DROP TABLE result;
ANALYZE map.sigungu_boundary, map.sigungu_code_history, map.grid_500m, map.road, map.land_cover,
    power_grid.substation, power_grid.transmission_line, power_grid.transmission_line_endpoint,
    restricted.distribution_spare_capacity, restricted.distribution_spare_capacity_location,
    facility.power_plant_osm, facility.solar_permit_stats_recloud, facility.ev_charger_location;
\endif
