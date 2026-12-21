BEGIN;
SET LOCAL plpgsql.check_asserts=on;
DO $$
BEGIN
    ASSERT (SELECT count(*)=15 FROM pg_tables WHERE schemaname IN ('map','facility','power_grid','restricted'));
    ASSERT NOT EXISTS (SELECT FROM pg_class WHERE relnamespace IN ('map'::regnamespace,
        'power_grid'::regnamespace,'facility'::regnamespace,'restricted'::regnamespace)
        AND relkind='r' AND obj_description(oid) IS NULL);
    ASSERT NOT has_column_privilege('gis_writer','facility.solar_permit','facility_id','UPDATE');
    ASSERT NOT has_table_privilege('gis_writer','facility.solar_permit','DELETE');
    ASSERT NOT has_table_privilege('gis_writer','facility.solar_permit','TRUNCATE');
    ASSERT NOT EXISTS (SELECT FROM pg_namespace WHERE nspname IN ('tiger','topology'));
    ASSERT NOT has_schema_privilege('timeseries_fdw','restricted','USAGE');
    ASSERT NOT has_schema_privilege('hub_app','restricted','USAGE');
    ASSERT NOT has_table_privilege('timeseries_fdw','restricted.distribution_spare_capacity','SELECT');
    ASSERT NOT has_column_privilege('reconcile_ro','facility.solar_permit','address','SELECT');
    ASSERT (SELECT count(*)=13 AND bool_and(srid IN (4326,5179)) FROM geometry_columns WHERE f_table_schema IN ('map','power_grid','facility','restricted'));
    ASSERT NOT EXISTS (
        SELECT FROM geometry_columns g JOIN pg_attribute a
        ON a.attrelid=format('%I.%I',f_table_schema,f_table_name)::regclass AND a.attname=f_geometry_column
        WHERE f_table_schema IN ('map','power_grid','facility','restricted')
        AND NOT EXISTS (SELECT FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid
            WHERE i.indrelid=a.attrelid AND a.attnum=ANY(i.indkey) AND c.relam=(SELECT oid FROM pg_am WHERE amname='gist'))
    );
END $$;
SET LOCAL ROLE gis_writer;
DO $$
BEGIN
    INSERT INTO facility.solar_permit(facility_id,permit_key) OVERRIDING SYSTEM VALUE VALUES (0,'permit:test:verify')
        ON CONFLICT (facility_id) DO NOTHING;
    BEGIN
        INSERT INTO facility.solar_permit(facility_id,permit_key,coord_quality) OVERRIDING SYSTEM VALUE
            VALUES (2147483647,'permit:test:missing','exact');
        RAISE EXCEPTION '좌표 없는 exact 허용';
    EXCEPTION WHEN check_violation THEN NULL; END;
    PERFORM 1 FROM from_timeseries.site_geom LIMIT 1;
END $$;
SET LOCAL ROLE gis_owner;
DO $$ BEGIN PERFORM 1 FROM from_timeseries.unit LIMIT 1; END $$;
ROLLBACK;
SELECT postgis_lib_version() || ' / GIS tables 15';
