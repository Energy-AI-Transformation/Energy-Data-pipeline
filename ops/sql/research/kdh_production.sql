-- 최초 DB 적재 후 pv DB에서 실행한다. 열수요 테이블과 별도로 조회한다.
\set ON_ERROR_STOP on
BEGIN;
CREATE SCHEMA IF NOT EXISTS research;
CREATE OR REPLACE VIEW research.kdh_production AS
SELECT branch_id, branch, supply, facility, item, day AS performance_date,
       hour AS performance_hour, amount, created AS source_created,
       modified AS source_modified
FROM public.kdh_production;
COMMENT ON VIEW research.kdh_production IS
    '한국지역난방공사 시간대별 생산실적. 열·전기·냉수생산 구분. 열수요가 아니며 수량 단위는 미검증.';
COMMENT ON COLUMN research.kdh_production.performance_hour IS
    '원천 시간 코드 1~24. 시간 구간 의미 미검증으로 timestamp 변환하지 않음.';
COMMENT ON COLUMN research.kdh_production.amount IS
    '원천 HT_PRDCTN_AMNT 수치. 생산항목별 단위 미검증. 항목을 섞어 합산하지 말 것.';
GRANT USAGE ON SCHEMA research TO research_ro;
GRANT SELECT ON research.kdh_production TO research_ro;
COMMIT;
