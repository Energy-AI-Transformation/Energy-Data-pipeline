-- DB2, outside a transaction. Limit the search to the Jeju address range.
CREATE INDEX CONCURRENTLY IF NOT EXISTS distribution_spare_jeju_id_idx
    ON restricted.distribution_spare_capacity (id)
    WHERE addr_do='제주특별자치도';
