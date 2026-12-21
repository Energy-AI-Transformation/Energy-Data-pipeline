-- Snapshot 20261201. member_row is the data record in facilities_members.csv (1-based, no header).
-- The normalization job did not retain the original workbook row.
DO $$ BEGIN
    ASSERT (SELECT count(*)=265424 AND count(DISTINCT facility_id)=265424 FROM geocoded);
    ASSERT (SELECT count(*)=265424 AND count(DISTINCT facility_id)=265424 AND
        count(dup_of)=1302 AND count(DISTINCT permit_key)=264122 FROM permit_key);
    ASSERT NOT EXISTS (SELECT FROM permit_key d LEFT JOIN permit_key p ON p.facility_id=d.dup_of
        WHERE d.dup_of IS NOT NULL AND (p.dup_of IS NOT NULL OR p.permit_key IS DISTINCT FROM d.permit_key));
    ASSERT NOT EXISTS (SELECT FROM facility.solar_permit);
END $$;

-- Only swap an unambiguous Korean lat/lon reversal. One outlier is outside Korea in either order.
UPDATE geocoded SET 위도=경도,경도=위도
WHERE coord='source' AND 위도::float8 BETWEEN 124 AND 132 AND 경도::float8 BETWEEN 33 AND 39;
UPDATE geocoded SET coord='failed' WHERE facility_id='190914' AND coord='source'
    AND NOT (경도::float8 BETWEEN 124 AND 132 AND 위도::float8 BETWEEN 33 AND 39);

SELECT 'invalid capacity/date',
       count(*) FILTER (WHERE NOT pg_input_is_valid(설비용량,'numeric')),
       count(*) FILTER (WHERE NOT pg_input_is_valid(허가일자,'date'))
FROM geocoded;

INSERT INTO facility.solar_permit(facility_id,permit_key,name,capacity_kw,address,sido,sigungu,
    geom,coord_source,coord_quality,self_use,license_date,source_file)
OVERRIDING SYSTEM VALUE
SELECT g.facility_id::int,k.permit_key,태양광발전시설명,
       CASE WHEN pg_input_is_valid(설비용량,'numeric') THEN 설비용량::numeric END,
       coalesce(소재지지번주소,소재지도로명주소),sido,sgg,
       CASE WHEN coord NOT IN ('none','failed') THEN ST_SetSRID(ST_MakePoint(경도::float8,위도::float8),4326) END,
       CASE WHEN coord NOT IN ('none','failed') THEN split_part(coord,'_',1) END,
       CASE coord WHEN 'none' THEN 'none' WHEN 'failed' THEN 'failed' WHEN 'naver_loose' THEN 'near'
            WHEN 'naver_parent' THEN 'parent' ELSE 'exact' END,
       self_use::boolean, CASE WHEN pg_input_is_valid(허가일자,'date') THEN 허가일자::date END, m.source_file
FROM geocoded g JOIN permit_key k USING(facility_id)
LEFT JOIN (SELECT facility_id,min(source_file) AS source_file FROM members
      GROUP BY facility_id HAVING count(DISTINCT source_file)=1) m USING(facility_id)
WHERE k.dup_of IS NULL;

INSERT INTO facility.solar_permit_source_row (facility_id,source_file,source_row,source_kind,source_org)
SELECT coalesce(k.dup_of,k.facility_id)::int,m.source_file,m.member_row,m.source_kind,m.source_org
FROM members m JOIN permit_key k USING(facility_id) WHERE m.facility_id <> '-1';
COMMENT ON COLUMN facility.solar_permit_source_row.source_row IS
    '20261201 자료는 facilities_members.csv 헤더 제외 1부터 센 레코드 번호. 원본 통합문서 행 번호는 미보존';
DO $$ BEGIN
    ASSERT (SELECT count(*)=264122 AND min(facility_id)=0 FROM facility.solar_permit);
    ASSERT (SELECT count(*)=390896 AND count(DISTINCT facility_id)=264122 FROM facility.solar_permit_source_row);
    ASSERT NOT EXISTS (SELECT FROM facility.solar_permit WHERE geom IS NOT NULL
        AND NOT (ST_X(geom) BETWEEN 124 AND 132 AND ST_Y(geom) BETWEEN 33 AND 39));
END $$;
SELECT coord_quality,count(*) FROM facility.solar_permit GROUP BY 1;
SELECT setval(pg_get_serial_sequence('facility.solar_permit','facility_id'),max(facility_id)) FROM facility.solar_permit;
