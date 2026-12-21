CREATE EXTENSION vector;
CREATE SCHEMA source AUTHORIZATION document_owner;
CREATE SCHEMA document AUTHORIZATION document_owner;
CREATE SCHEMA image AUTHORIZATION document_owner;
SET ROLE document_owner;

CREATE TABLE source.license_rule (
    license_type text PRIMARY KEY,
    use_for_training boolean NOT NULL, use_for_retrieval boolean NOT NULL,
    research_only boolean NOT NULL DEFAULT false, metadata_only boolean NOT NULL DEFAULT false,
    exclude_photos boolean NOT NULL DEFAULT false
);
INSERT INTO source.license_rule (license_type,use_for_training,use_for_retrieval) VALUES
    ('public_law',true,true), ('kogl_type1',true,true), ('kogl_type2',true,true),
    ('kogl_type3',false,true), ('kogl_type4',false,true), ('article_24_2',true,true),
    ('unrestricted',true,true), ('application_terms',false,false), ('third_party_copyright',false,false),
    ('paid_standard',false,false), ('unknown',false,false);
UPDATE source.license_rule SET research_only=true WHERE license_type='kogl_type2';
UPDATE source.license_rule SET metadata_only=true WHERE license_type IN ('third_party_copyright','paid_standard');
UPDATE source.license_rule SET exclude_photos=true WHERE license_type='article_24_2';
CREATE TABLE source.publisher (
    publisher_id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, publisher_name text NOT NULL, homepage_url text
);
CREATE TABLE source.dataset (
    dataset_id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    publisher_id int NOT NULL REFERENCES source.publisher, dataset_name text NOT NULL,
    access_method text NOT NULL CHECK (access_method IN ('open_api','file_download','browser_scrape','application')),
    access_status text NOT NULL CHECK (access_status IN ('ready','applied','approved','blocked')),
    license_type text NOT NULL DEFAULT 'unknown' REFERENCES source.license_rule, url text
);
CREATE TABLE source.collection_run (
    run_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_id int NOT NULL REFERENCES source.dataset,
    started_at timestamptz NOT NULL, finished_at timestamptz, item_count int CHECK (item_count >= 0),
    status text CHECK (status IN ('success','partial','failed')),
    CHECK (finished_at >= started_at)
);

CREATE TABLE document.document (
    document_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_id int NOT NULL REFERENCES source.dataset,
    document_type text NOT NULL CHECK (document_type IN ('law','ordinance','administrative_rule',
        'standard_metadata','environmental_assessment','permit','policy_plan','research_report','press_release','market_rule')),
    title text NOT NULL, source_document_key text NOT NULL, published_at date, effective_from date, effective_to date,
    supersedes_document_id bigint REFERENCES document.document, original_url text,
    storage_root text CHECK (storage_root='pv-documents'), file_path text CHECK (file_path <> ''),
    file_format text CHECK (file_format IN ('pdf','hwp','hwpx','html','xml')),
    file_sha256 text UNIQUE CHECK (file_sha256 ~ '^[0-9a-f]{64}$'),
    parse_quality text CHECK (parse_quality IN ('good','table_broken','failed')),
    license_type_override text REFERENCES source.license_rule,
    contains_personal_info boolean NOT NULL DEFAULT true, pseudonymized boolean NOT NULL DEFAULT false,
    UNIQUE NULLS NOT DISTINCT (dataset_id,source_document_key,effective_from),
    CHECK (effective_from <= effective_to),
    CHECK (supersedes_document_id <> document_id),
    CHECK (num_nonnulls(storage_root,file_path,file_sha256) IN (0,3))
);
CREATE TABLE document.chunk (
    chunk_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id bigint NOT NULL REFERENCES document.document,
    chunk_order int NOT NULL CHECK (chunk_order >= 0), section_path text, chunk_text text NOT NULL,
    token_count int CHECK (token_count >= 0), UNIQUE (document_id,chunk_order)
);
CREATE TABLE document.document_link (
    document_link_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id bigint NOT NULL REFERENCES document.document,
    site_id int, solar_permit_facility_id int, sigungu_code text CHECK (sigungu_code ~ '^[0-9]{5}$'),
    fuel_type text CHECK (btrim(fuel_type) <> ''),
    link_method text NOT NULL CHECK (link_method IN ('manual','name_match','address_match')),
    CHECK (num_nonnulls(site_id,solar_permit_facility_id,sigungu_code,fuel_type)=1),
    UNIQUE NULLS NOT DISTINCT (document_id,site_id,solar_permit_facility_id,sigungu_code,fuel_type)
);

CREATE TABLE image.subject (
    subject_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    subject_type text NOT NULL CHECK (subject_type IN ('solar_plant','building')),
    name_raw text, address_raw text, sigungu_code text CHECK (sigungu_code ~ '^[0-9]{5}$'),
    sigungu_code_raw text, capacity_kw numeric, install_type text CHECK (install_type IN ('ground','building','floating')),
    solar_permit_facility_id int, site_id int,
    link_method text CHECK (link_method IN ('name_match','address_match','gps_nearest','manual')),
    CHECK (num_nonnulls(site_id,solar_permit_facility_id)<=1)
);
CREATE TABLE image.survey (
    survey_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_id int NOT NULL REFERENCES source.dataset, survey_name text NOT NULL,
    captured_on date, captured_precision text CHECK (captured_precision IN ('day','year')),
    platform text, image_provider text, split text CHECK (split IN ('train','validation')),
    CHECK ((captured_on IS NULL) = (captured_precision IS NULL)),
    CHECK (captured_precision <> 'year' OR extract(doy FROM captured_on) = 1)
);
CREATE TABLE image.image (
    image_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    survey_id bigint NOT NULL REFERENCES image.survey, subject_id bigint REFERENCES image.subject,
    source_file_name text NOT NULL, storage_root text NOT NULL DEFAULT 'pv-images' CHECK (storage_root='pv-images'),
    file_path text NOT NULL CHECK (file_path <> ''),
    file_sha256 text NOT NULL CHECK (file_sha256 ~ '^[0-9a-f]{64}$'),
    capture_key text, modality text NOT NULL CHECK (modality IN ('infrared','rgb','aerial','sar')),
    width_px int CHECK (width_px > 0), height_px int CHECK (height_px > 0),
    ground_resolution_m float8 CHECK (ground_resolution_m > 0), is_radiometric boolean,
    captured_at timestamp, lat float8 CHECK (lat BETWEEN -90 AND 90), lon float8 CHECK (lon BETWEEN -180 AND 180),
    altitude_rel_m float8, gimbal_pitch_deg float8, metadata jsonb,
    license_type_override text REFERENCES source.license_rule,
    CHECK ((lat IS NULL) = (lon IS NULL)),
    UNIQUE (storage_root,file_path), UNIQUE (survey_id,source_file_name), UNIQUE (survey_id,capture_key,modality)
);
COMMENT ON COLUMN image.image.captured_at IS 'KST 촬영 시각';
CREATE INDEX ON image.image (subject_id);
CREATE INDEX image_file_sha256_idx ON image.image (file_sha256);
COMMENT ON COLUMN image.image.file_sha256 IS '개별 영상 SHA-256. 동일 내용 탐지용이며 서로 다른 원본 이름과 라벨은 보존';
CREATE TABLE image.label (
    label_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, image_id bigint NOT NULL REFERENCES image.image,
    label_class text NOT NULL CHECK (label_class IN ('solar_panel','roof','rooftop_structure',
        'rooftop_top','panel_normal','panel_defect','not_panel')),
    label_class_raw text, region_type text NOT NULL CHECK (region_type IN ('image','polygon','box')),
    region_points jsonb, attributes jsonb,
    label_source text NOT NULL CHECK (label_source IN ('dataset_original','model','manual')),
    CHECK (CASE WHEN region_type='image' THEN region_points IS NULL
        WHEN region_points IS NULL OR jsonb_typeof(region_points)<>'array' THEN false
        ELSE NOT jsonb_path_exists(region_points, '$[*] ? (@.type() != "number")')
            AND CASE WHEN region_type='box' THEN jsonb_array_length(region_points)=4
                ELSE jsonb_array_length(region_points)>=6 AND jsonb_array_length(region_points)%2=0 END END)
);
CREATE INDEX ON image.label (image_id);

COMMENT ON TABLE source.license_rule IS '라이선스별 이용 규칙 한 건. 단위 없음, 합산 불가';
COMMENT ON TABLE source.publisher IS '발행 기관 하나. 단위 없음, 합산 불가';
COMMENT ON TABLE source.dataset IS '데이터 출처 하나. 단위 없음, 합산 불가';
COMMENT ON TABLE source.collection_run IS '출처별 수집 실행 한 건. 건수는 재수집 중복 합산 주의';
COMMENT ON TABLE document.document IS '문서 한 판. 단위 없음, 합산 불가';
COMMENT ON TABLE document.chunk IS '문서 내 조각 하나. 토큰 수는 중복 구간 제외 후 합산 가능';
COMMENT ON TABLE document.document_link IS '문서와 참조 대상 하나의 대응. 단위 없음, 합산 불가';
COMMENT ON TABLE image.subject IS '촬영 대상 한 곳. 용량 kW, 인허가 설비와 중복 합산 금지';
COMMENT ON TABLE image.survey IS '비행 또는 영상 묶음 하나. 단위 없음, 합산 불가';
COMMENT ON TABLE image.image IS '사진 한 장. 크기 px, 지상 해상도 m, 고도 m, 각도 도. 합산 불가';
COMMENT ON TABLE image.label IS '사진 단위 분류 또는 객체 라벨 하나. 화소 좌표 px, 합산 불가';

CREATE VIEW document.usage AS
SELECT d.document_id, r.license_type,
    r.use_for_training AND (NOT d.contains_personal_info OR d.pseudonymized) AS use_for_training,
    r.use_for_retrieval, r.research_only, r.metadata_only, r.exclude_photos
FROM document.document d JOIN source.dataset s USING (dataset_id)
JOIN source.license_rule r ON r.license_type=coalesce(d.license_type_override,s.license_type);
CREATE VIEW image.usage AS
SELECT i.image_id, r.license_type, r.use_for_training AND NOT r.exclude_photos AS use_for_training,
       r.use_for_retrieval, r.research_only, r.metadata_only
FROM image.image i JOIN image.survey v USING (survey_id) JOIN source.dataset s USING (dataset_id)
JOIN source.license_rule r ON r.license_type=coalesce(i.license_type_override,s.license_type);
COMMENT ON VIEW document.usage IS '학습·검색 판정. research_only는 연구 한정, metadata_only는 메타데이터만, exclude_photos는 사진 제외';
COMMENT ON VIEW image.usage IS '사진별 학습·검색 판정. research_only는 연구 한정, metadata_only는 메타데이터만';
GRANT USAGE ON SCHEMA source,document,image TO document_writer, document_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA source,document,image TO document_ro, document_writer;
GRANT INSERT,UPDATE ON source.publisher,source.dataset,source.collection_run,document.document,
    document.chunk,document.document_link,image.subject,image.survey,image.image,image.label TO document_writer;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA source,document,image TO document_writer;
GRANT USAGE ON SCHEMA document,image TO reconcile_ro;
GRANT SELECT (document_link_id,document_id,site_id,solar_permit_facility_id,sigungu_code,fuel_type)
    ON document.document_link TO reconcile_ro;
GRANT SELECT (subject_id,site_id,solar_permit_facility_id,sigungu_code) ON image.subject TO reconcile_ro;
RESET ROLE;
