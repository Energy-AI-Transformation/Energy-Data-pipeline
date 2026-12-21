BEGIN;
SET LOCAL plpgsql.check_asserts=on;
DO $$
BEGIN
    ASSERT (SELECT count(*)=15 FROM pg_tables WHERE schemaname='timeseries' AND tablename <> 'ev_charger_status');
    ASSERT (SELECT count(*)=12 FROM pg_tables WHERE schemaname='catalog');
    ASSERT NOT EXISTS (SELECT FROM pg_class WHERE relnamespace IN ('catalog'::regnamespace,
        'timeseries'::regnamespace,'research'::regnamespace) AND relkind IN ('r','v') AND obj_description(oid) IS NULL);
    ASSERT (SELECT count(*)=28 FROM pg_views WHERE schemaname='research');
    ASSERT NOT has_column_privilege('timeseries_writer','catalog.unit','unit_id','UPDATE');
    ASSERT NOT has_column_privilege('timeseries_writer','catalog.site','site_id','UPDATE');
    ASSERT NOT has_table_privilege('research_ro','catalog.unit','SELECT');
    ASSERT NOT has_table_privilege('research_ro','research.generation_1h','INSERT');
    ASSERT NOT has_table_privilege('gis_reader','timeseries.generation_1h','SELECT');
    ASSERT NOT has_table_privilege('hub_ro','research.demand_5min','SELECT');
END $$;
SET LOCAL ROLE timeseries_writer;
DO $$
BEGIN
    INSERT INTO catalog.site(site_id,site_name,fuel_type,operator,region)
        OVERRIDING SYSTEM VALUE VALUES (-1,'검증','solar','test','jeju');
    INSERT INTO catalog.unit(unit_id,site_id,unit_no) OVERRIDING SYSTEM VALUE VALUES (-1,-1,'1');
    INSERT INTO timeseries.solar_irradiance_1h(site_id,ts,source_at,ghi_mj_m2,source_kind)
        VALUES(-1,'2026-01-01 09:00','2026-01-01 00:00+00',1.5,'point');
    BEGIN
        INSERT INTO timeseries.solar_irradiance_1h(site_id,ts,source_at,ghi_mj_m2,source_kind)
            VALUES(-1,'2026-01-01 10:00','2026-01-01 00:00+00',1.5,'point');
        RAISE EXCEPTION '일사량 시각 불일치 허용';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        INSERT INTO timeseries.solar_irradiance_1h(site_id,ts,source_at,ghi_mj_m2,source_kind)
            VALUES(-2,'2026-01-01 09:00','2026-01-01 00:00+00',1.5,'point');
        RAISE EXCEPTION '미등록 발전소 허용';
    EXCEPTION WHEN foreign_key_violation THEN NULL; END;
    INSERT INTO catalog.kdh_branch VALUES ('test','검증 지사');
    INSERT INTO catalog.kdh_facility(facility_id,branch_code,supply_code,supply_name,source_facility_code,facility_name)
        OVERRIDING SYSTEM VALUE VALUES (-1,'test','001','검증 열공급','0001','검증 열원');
    INSERT INTO timeseries.kdh_production_1h VALUES
        (-1,'001','1900-01-01',24,-1.5,'1900/01/01 23:00:00.000','1900/01/01 23:00:00.000',1);
    BEGIN
        INSERT INTO catalog.kdh_facility(facility_id,branch_code,supply_code,supply_name,source_facility_code,facility_name)
            OVERRIDING SYSTEM VALUE VALUES (-2,'missing','001','검증 열공급','0001','검증 열원');
        RAISE EXCEPTION '미등록 KDH 지사 허용';
    EXCEPTION WHEN foreign_key_violation THEN NULL; END;
    BEGIN
        INSERT INTO timeseries.kdh_production_1h VALUES
            (-2,'001','1900-01-01',24,1,'test','test',1);
        RAISE EXCEPTION '미등록 KDH 시설 허용';
    EXCEPTION WHEN foreign_key_violation THEN NULL; END;
    BEGIN
        INSERT INTO timeseries.kdh_production_1h VALUES
            (-1,'001','1900-01-01',0,1,'test','test',1);
        RAISE EXCEPTION '잘못된 KDH 시간 허용';
    EXCEPTION WHEN check_violation THEN NULL; END;
    INSERT INTO catalog.unit_collector_key VALUES ('test','old','1',-1), ('test','new','1',-1);
    BEGIN
        INSERT INTO timeseries.generation_1h VALUES (-2,'2025-01-01',1,'api');
        RAISE EXCEPTION '목록에 없는 호기 허용';
    EXCEPTION WHEN foreign_key_violation THEN NULL; END;
    INSERT INTO catalog.unit_capacity(unit_id,capacity_mw) VALUES (-1,1);
    BEGIN
        INSERT INTO catalog.unit_capacity(unit_id,valid_from,capacity_mw) VALUES (-1,'2025-01-01',2);
        RAISE EXCEPTION '용량 겹침 허용';
    EXCEPTION WHEN exclusion_violation THEN NULL; END;
    INSERT INTO catalog.unit_data_quality VALUES (-1,'[2025-01-01,2025-01-02)','all','invalid',NULL,NULL);
    BEGIN
        INSERT INTO catalog.unit_data_quality VALUES (-1,'[2024-01-01,)','all','suspect',NULL,NULL);
        RAISE EXCEPTION '품질 겹침 허용';
    EXCEPTION WHEN exclusion_violation THEN NULL; END;
    BEGIN
        INSERT INTO timeseries.generation_1h VALUES (-1,'2025-01-01 00:30',1,'api');
        RAISE EXCEPTION '정시 외 시각 허용';
    EXCEPTION WHEN check_violation THEN NULL; END;
    INSERT INTO timeseries.generation_1h VALUES (-1,'2025-01-01',1,'api'),(-1,'2025-01-02',2,'api');
    INSERT INTO catalog.unit_data_quality VALUES
        (-1,'[2025-01-03,2025-01-05)','hourly','invalid',NULL,NULL),
        (-1,'[2025-01-03,2025-01-04)','daily','valid',NULL,NULL);
    INSERT INTO timeseries.generation_1h VALUES (-1,'2025-01-03',3,'api'),(-1,'2025-01-04',4,'api');
    INSERT INTO catalog.station VALUES (-1,'시험','asos');
    INSERT INTO timeseries.weather_aws_1h(station_id,ts,ta) VALUES (-1,'1900-01-01 01:00',-5.5);
    INSERT INTO catalog.aws_hourly_collection(ts,row_count) VALUES ('1900-01-01 01:00',1);
    BEGIN
        INSERT INTO timeseries.weather_aws_1h(station_id,ts) VALUES (-1,'1900-01-01 01:05');
        RAISE EXCEPTION 'AWS 정시 외 시각 허용';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        INSERT INTO timeseries.weather_aws_1h(station_id,ts) VALUES (-2,'1900-01-01 01:00');
        RAISE EXCEPTION 'AWS 미등록 관측소 허용';
    EXCEPTION WHEN foreign_key_violation THEN NULL; END;
    INSERT INTO timeseries.weather_asos_1h(station_id,ts) VALUES (-1,'1900-01-01'),(-1,'1900-01-01 01:00');
    INSERT INTO timeseries.demand_5min(ts,current_demand)
        SELECT timestamp '1900-01-01'+i*interval '5 min',1 FROM generate_series(0,22) i;
END $$;
SET LOCAL ROLE research_ro;
DO $$
BEGIN
    ASSERT (SELECT count(*)=1 AND min(unit_name)='검증 1호기' FROM research.generation_1h WHERE unit_id=-1);
    ASSERT (SELECT gen_kwh=5 FROM research.generation_1mo WHERE unit_id=-1);
    ASSERT (SELECT count(*)=1 AND min(samples)=12 FROM research.demand_weather_1h
        WHERE station_id=-1 AND ts >= '1900-01-01' AND ts < '1900-01-02');
    PERFORM 1 FROM research.substation LIMIT 1;
    PERFORM 1 FROM research.transmission_line LIMIT 1;
    PERFORM 1 FROM research.solar_permit LIMIT 1;
    PERFORM 1 FROM research.sigungu_boundary LIMIT 1;
    PERFORM 1 FROM research.oil_1h LIMIT 1;
    PERFORM 1 FROM research.forecast_elements('단기예보') LIMIT 1;
END $$;
ROLLBACK;
SELECT 'catalog 12 / core timeseries 15 / research '||count(*) FROM pg_views WHERE schemaname='research';
