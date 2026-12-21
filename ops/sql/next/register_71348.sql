-- Approval is from DB-PRD/041, 2026-12-03. No object keys until the objects actually exist.
BEGIN;
SET LOCAL ROLE document_owner;
LOCK source.publisher,source.dataset IN SHARE ROW EXCLUSIVE MODE;
INSERT INTO source.publisher(publisher_name, homepage_url)
SELECT 'AI Hub','https://www.aihub.or.kr/'
WHERE NOT EXISTS (SELECT FROM source.publisher WHERE publisher_name='AI Hub');
INSERT INTO source.dataset(publisher_id,dataset_name,access_method,access_status,license_type,url)
SELECT (SELECT publisher_id FROM source.publisher WHERE publisher_name='AI Hub'),
       '태양광 발전 현황 및 적지 분석 데이터','application','approved','application_terms',
       'https://www.aihub.or.kr/aihubdata/data/view.do?dataSetSn=71348'
WHERE NOT EXISTS (SELECT FROM source.dataset WHERE url='https://www.aihub.or.kr/aihubdata/data/view.do?dataSetSn=71348');
SELECT dataset_id,dataset_name,access_status,use_for_training,use_for_retrieval FROM source.dataset
JOIN source.license_rule USING(license_type) WHERE url LIKE '%dataSetSn=71348';
COMMIT;
