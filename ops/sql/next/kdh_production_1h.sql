SET LOCAL ROLE timeseries_owner;
CREATE TABLE catalog.kdh_branch (
    branch_code text PRIMARY KEY CHECK (branch_code <> ''),
    branch_name text NOT NULL CHECK (branch_name <> '')
);
COMMENT ON TABLE catalog.kdh_branch IS 'KDH 원천 지사 코드. 기존 열수요 지사 번호와 별도 관리';

CREATE TABLE catalog.kdh_facility (
    facility_id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    branch_code text NOT NULL REFERENCES catalog.kdh_branch,
    supply_code text NOT NULL CHECK (supply_code <> ''),
    supply_name text NOT NULL CHECK (supply_name <> ''),
    source_facility_code text NOT NULL CHECK (source_facility_code <> ''),
    facility_name text NOT NULL CHECK (facility_name <> ''),
    UNIQUE (branch_code,supply_code,source_facility_code)
);
COMMENT ON TABLE catalog.kdh_facility IS 'KDH 열공급시설과 열원시설의 원천 코드 조합. 명칭 중복 허용';

CREATE TABLE timeseries.kdh_production_1h (
    facility_id int REFERENCES catalog.kdh_facility,
    item_code text CHECK (item_code <> ''),
    performance_date date CHECK (isfinite(performance_date)),
    performance_hour smallint CHECK (performance_hour BETWEEN 1 AND 24),
    amount numeric NOT NULL CHECK (amount NOT IN ('NaN','Infinity','-Infinity')),
    source_created text NOT NULL CHECK (source_created <> ''),
    source_modified text NOT NULL CHECK (source_modified <> ''),
    modified_order bigint NOT NULL,
    PRIMARY KEY (facility_id,item_code,performance_date,performance_hour)
);
CREATE INDEX kdh_production_1h_date_idx ON timeseries.kdh_production_1h (performance_date,performance_hour);
COMMENT ON TABLE timeseries.kdh_production_1h IS 'KDH 시설·생산항목별 시간 실적. 단위 및 시간창 정의 확인 전 원천값 보존';
COMMENT ON COLUMN timeseries.kdh_production_1h.performance_hour IS '원천 시간 코드 1~24. 구간시작 또는 종료 기준 미확인';
COMMENT ON COLUMN timeseries.kdh_production_1h.amount IS '원천 생산량, 항목별 단위 미확인. 0과 음수 보존';
COMMENT ON COLUMN timeseries.kdh_production_1h.modified_order IS '원천 수정일시의 나노초 정렬값. 최신 수정본 판별';

CREATE VIEW research.kdh_production_1h AS
SELECT p.facility_id,f.branch_code,b.branch_name,f.supply_code,f.supply_name,
       f.source_facility_code,f.facility_name,p.item_code,
       CASE p.item_code WHEN '001' THEN '열' WHEN '002' THEN '냉수생산'
            WHEN '003' THEN '전기' WHEN '004' THEN '기타' ELSE '미등록 코드' END AS item_name,
       p.performance_date,p.performance_hour,p.amount,p.source_created,p.source_modified
FROM timeseries.kdh_production_1h p
JOIN catalog.kdh_facility f USING (facility_id)
JOIN catalog.kdh_branch b USING (branch_code);
COMMENT ON VIEW research.kdh_production_1h IS 'KDH 시간별 생산실적과 지사·시설·항목 이름. 단위와 시간창 확인 전 합산 보류';

GRANT SELECT,INSERT ON catalog.kdh_branch,catalog.kdh_facility TO timeseries_writer;
GRANT UPDATE (branch_name) ON catalog.kdh_branch TO timeseries_writer;
GRANT UPDATE (supply_name,facility_name) ON catalog.kdh_facility TO timeseries_writer;
GRANT USAGE ON SEQUENCE catalog.kdh_facility_facility_id_seq TO timeseries_writer;
GRANT SELECT,INSERT ON timeseries.kdh_production_1h TO timeseries_writer;
GRANT UPDATE (amount,source_created,source_modified,modified_order) ON timeseries.kdh_production_1h TO timeseries_writer;
GRANT SELECT ON timeseries.kdh_production_1h TO ml_ro;
GRANT SELECT ON research.kdh_production_1h TO research_ro;
RESET ROLE;
