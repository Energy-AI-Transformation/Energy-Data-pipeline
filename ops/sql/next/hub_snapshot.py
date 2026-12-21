"""One-time frozen compatibility data. Never use old Hub as a runtime FDW."""
from migrate import DB2, HUB, copy, query, transaction


def snapshot():
    with transaction(DB2) as tx:
        send, _ = tx
        send("CREATE SCHEMA hub_api AUTHORIZATION gis_owner; SET LOCAL ROLE gis_owner;")
        for table in ("pv_facility", "power_plant", "wind_plant_location", "admin_boundary",
                      "mv_sigungu_summary"):
            columns = query(HUB, f"""SELECT string_agg(quote_ident(attname)||' '||
                format_type(atttypid,atttypmod), ',' ORDER BY attnum) FROM pg_attribute
                WHERE attrelid='public.{table}'::regclass AND attnum>0 AND NOT attisdropped""")
            n = int(query(HUB, f"SELECT count(*) FROM public.{table}"))
            dst = f"hub_api.{table}"
            send(f"CREATE TABLE {dst} ({columns});")
            copy(tx, HUB, dst, f"SELECT * FROM public.{table}")
            send(f"DO $$ BEGIN ASSERT (SELECT count(*) FROM {dst}) = {n}; END $$;")
            if "geom geometry" in columns:
                send(f"ALTER TABLE {dst} ADD PRIMARY KEY (id); CREATE INDEX ON {dst} USING gist (geom);")
            send(f"COMMENT ON TABLE {dst} IS 'Frozen Hub export for existing API identifiers and coverage only';")
            send(f"ANALYZE {dst};")
            print(table, n, flush=True)


if __name__ == "__main__":
    snapshot()
