"""Fill missing (not refreshed by NAS) legacy charger details once without overwriting current rows."""
import subprocess

from migrate import DB2, HUB, psql, query, transaction


def fill_missing():
    keys = query(DB2, """COPY (SELECT station_id, charger_id FROM facility.ev_charger_location
                        WHERE collected_at IS NULL) TO STDOUT""")
    missing = set(keys.encode().splitlines())
    if not missing:
        return
    sql = """COPY (SELECT statid,chgerid,collected_at,
              to_jsonb(e)-ARRAY['statid','chgerid','statnm','addr','location','chgertype',
                                  'businm','lat','lng','collected_at','geom']
              FROM public.ev_charger_latest e) TO STDOUT"""
    with transaction(DB2) as (send, stream):
        send("CREATE TEMP TABLE missing(station_id text, charger_id text, collected_at timestamptz, details jsonb);")
        send("COPY missing FROM STDIN;")
        with subprocess.Popen(psql(HUB) + ["-c", sql], stdout=subprocess.PIPE) as proc:
            for line in proc.stdout:
                key = b"\t".join(line.split(b"\t", 2)[:2])
                if key in missing:
                    stream.write(line)
                    missing.remove(key)
            if proc.wait() or missing:
                raise RuntimeError(f"legacy EV read incomplete, {len(missing)} not matched")
        send(r"\.")
        send("""ANALYZE missing;
            UPDATE facility.ev_charger_location l SET details=m.details, collected_at=m.collected_at
            FROM missing m WHERE l.station_id=m.station_id AND l.charger_id=m.charger_id
            AND l.collected_at IS NULL;""")


if __name__ == "__main__":
    fill_missing()
