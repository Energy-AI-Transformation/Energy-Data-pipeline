ALTER VIEW research.oil_hourly RENAME TO oil_1h;
ALTER VIEW research.oil_1h RENAME COLUMN "timestamp" TO ts;
COMMENT ON VIEW research.oil_1h IS '브렌트·WTI 종목별 KST 구간 시작 1시간 DEX 가격 USD, 합산 불가';
REVOKE SELECT ON research.oil_hourly_raw FROM research_ro;
