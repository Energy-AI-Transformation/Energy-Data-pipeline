BEGIN;
SET LOCAL plpgsql.check_asserts=on;
DO $$
BEGIN
    ASSERT (SELECT count(*)=11 FROM pg_tables WHERE schemaname IN ('source','document','image'));
    ASSERT NOT EXISTS (SELECT FROM pg_foreign_server);
    ASSERT NOT EXISTS (SELECT FROM pg_class WHERE relnamespace IN ('source'::regnamespace,
        'document'::regnamespace,'image'::regnamespace) AND relkind='r' AND obj_description(oid) IS NULL);
    ASSERT (SELECT count(*)=11 FROM source.license_rule);
    ASSERT NOT (SELECT use_for_training OR use_for_retrieval FROM source.license_rule WHERE license_type='unknown');
    ASSERT NOT has_table_privilege('document_ro','image.image','INSERT');
    ASSERT NOT has_column_privilege('reconcile_ro','image.subject','address_raw','SELECT');
    ASSERT NOT has_table_privilege('document_writer','source.license_rule','UPDATE');
END $$;
SET LOCAL ROLE document_writer;
DO $$
BEGIN
    INSERT INTO source.publisher OVERRIDING SYSTEM VALUE VALUES (-1,'검증');
    INSERT INTO source.dataset OVERRIDING SYSTEM VALUE VALUES (-1,-1,'검증','open_api','ready','kogl_type1');
    INSERT INTO document.document(document_id,dataset_id,document_type,title,source_document_key)
        OVERRIDING SYSTEM VALUE VALUES (-1,-1,'law','검증','test');
    ASSERT NOT (SELECT use_for_training FROM document.usage WHERE document_id=-1);
    UPDATE document.document SET pseudonymized=true WHERE document_id=-1;
    ASSERT (SELECT use_for_training FROM document.usage WHERE document_id=-1);
    BEGIN
        INSERT INTO document.document_link(document_link_id,document_id,site_id,solar_permit_facility_id,link_method)
            OVERRIDING SYSTEM VALUE VALUES (-1,-1,1,0,'manual');
        RAISE EXCEPTION '문서 이중 연결 허용';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
        INSERT INTO image.subject(subject_id,subject_type,site_id,solar_permit_facility_id)
            OVERRIDING SYSTEM VALUE VALUES (-1,'solar_plant',1,0);
        RAISE EXCEPTION '사진 이중 연결 허용';
    EXCEPTION WHEN check_violation THEN NULL; END;
    INSERT INTO image.survey(survey_id,dataset_id,survey_name) OVERRIDING SYSTEM VALUE VALUES (-1,-1,'검증');
    INSERT INTO image.image(image_id,survey_id,source_file_name,file_path,file_sha256,modality,license_type_override)
        OVERRIDING SYSTEM VALUE VALUES (-1,-1,'test.jpg','test.jpg',repeat('0',64),'rgb','article_24_2');
    ASSERT NOT (SELECT use_for_training FROM image.usage WHERE image_id=-1);
    INSERT INTO image.image(image_id,survey_id,source_file_name,file_path,file_sha256,modality)
        OVERRIDING SYSTEM VALUE VALUES (-2,-1,'copy.jpg','copy.jpg',repeat('0',64),'rgb');
    ASSERT (SELECT count(*)=2 FROM image.image WHERE image_id IN (-1,-2) AND file_sha256=repeat('0',64));
    BEGIN
        INSERT INTO image.image(image_id,survey_id,source_file_name,file_path,file_sha256,modality)
            OVERRIDING SYSTEM VALUE VALUES (-3,-1,'another.jpg','copy.jpg',repeat('1',64),'rgb');
        RAISE EXCEPTION '중복 객체 경로 허용';
    EXCEPTION WHEN unique_violation THEN NULL; END;
    INSERT INTO image.label(label_id,image_id,label_class,region_type,region_points,label_source)
        OVERRIDING SYSTEM VALUE VALUES (-1,-1,'solar_panel','polygon','[0,0,1,1,2,1]','manual');
    BEGIN
        INSERT INTO image.label(label_id,image_id,label_class,region_type,region_points,label_source)
            OVERRIDING SYSTEM VALUE VALUES (-2,-1,'solar_panel','box','[1,2,3,"a"]','manual');
        RAISE EXCEPTION '비숫자 좌표 허용';
    EXCEPTION WHEN check_violation THEN NULL; END;
END $$;
ROLLBACK;
SELECT 'pgvector '||extversion||' / document tables 11' FROM pg_extension WHERE extname='vector';
