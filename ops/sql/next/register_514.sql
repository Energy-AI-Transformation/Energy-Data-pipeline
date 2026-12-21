-- AI Hub rejected the initial 514 label request. Preserve later access decisions on rerun.
BEGIN;
SET LOCAL ROLE document_owner;
LOCK source.publisher, source.dataset IN SHARE ROW EXCLUSIVE MODE;
INSERT INTO source.publisher(publisher_name, homepage_url)
SELECT 'AI Hub', 'https://www.aihub.or.kr/'
WHERE NOT EXISTS (SELECT FROM source.publisher WHERE publisher_name = 'AI Hub');

INSERT INTO source.dataset(publisher_id, dataset_name, access_method, access_status, license_type, url)
SELECT (SELECT publisher_id FROM source.publisher WHERE publisher_name = 'AI Hub'),
       '산업시설 열화상 CCTV 데이터', 'application', 'blocked', 'application_terms',
       'https://www.aihub.or.kr/aihubdata/data/view.do?dataSetSn=514'
WHERE NOT EXISTS (SELECT FROM source.dataset WHERE url = 'https://www.aihub.or.kr/aihubdata/data/view.do?dataSetSn=514');
SELECT dataset_id, dataset_name, access_status, use_for_training, use_for_retrieval
FROM source.dataset JOIN source.license_rule USING (license_type) WHERE url LIKE '%dataSetSn=514';
COMMIT;
