"""Initial copy only. Legacy connections are read-only, each stage commits separately."""
import csv
from contextlib import contextmanager
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PV = ("pv-data-postgres", "pv", "pv")
DEMAND = ("demand-postgres", "demand", "demand")
HUB = ("energy-hub-db", "energy_user", "energy_hub")
DB1 = ("timeseries-db", "postgres", "energy_timeseries")
DB2 = ("gis-db", "postgres", "energy_gis")


def psql(db):
    container, user, name = db
    options = "-c client_min_messages=warning -c timezone=Asia/Seoul"
    if db in (PV, DEMAND, HUB):
        options += " -c default_transaction_read_only=on -c max_parallel_workers_per_gather=0"
    return ["docker", "exec", "-i", "-e", "PGOPTIONS=" + options, container, "psql",
            "-XqAt", "-v", "ON_ERROR_STOP=1", "-U", user, "-d", name]


def query(db, sql):
    return subprocess.check_output(psql(db) + ["-c", sql], text=True).strip()


@contextmanager
def transaction(db):
    with subprocess.Popen(psql(db), stdin=subprocess.PIPE) as proc:
        def send(sql):
            proc.stdin.write((sql + "\n").encode())
            proc.stdin.flush()

        send("BEGIN; SET LOCAL plpgsql.check_asserts=on;")
        yield send, proc.stdin
        send("COMMIT;")
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError(f"load failed on {db[0]}")


def copy(tx, db, table, sql):
    send, stream = tx
    send(f"COPY {table} FROM STDIN;")
    subprocess.run(psql(db) + ["-c", f"COPY ({sql}) TO STDOUT"], stdout=stream, check=True)
    send(r"\.")


def stage(tx, db, source, name, where=""):
    columns = query(db, f"""SELECT string_agg(quote_ident(attname)||' '||
        format_type(atttypid,atttypmod), ',' ORDER BY attnum) FROM pg_attribute
        WHERE attrelid='{source}'::regclass AND attnum>0 AND NOT attisdropped""")
    tx[0](f"CREATE TEMP TABLE {name} ({columns});")
    copy(tx, db, name, f"SELECT * FROM {source} {where}")


def units():
    with transaction(DB1) as tx:
        send, _ = tx
        stage(tx, PV, "public.plants", "old_plants")
        stage(tx, PV, "research.plants", "old_quality")
        send("""CREATE TEMP TABLE site_coords (plant_id int PRIMARY KEY, site text, lat float8,
            lon float8, source text, confidence text);
            COPY site_coords FROM STDIN WITH (FORMAT csv, HEADER);""")
        send((ROOT / "DB-PRD/021-site-coordinates.csv").read_text().rstrip("\n"))
        send(r"\.")
        send((HERE / "migrate_units.sql").read_text())


GIS = {
    "base": ("public.admin_boundary", "public.substation", "public.power_line",
             "research.line_endpoint_clusters", "public.power_plant", "public.recloud_license_status"),
    "ev": ("public.ev_charger_latest",),
    "grid": ("research.grid_500m",),
    "capacity_location": ("research.kepco_geocoded",),
    "road": ("public.road",),
    "capacity": ("research.kepco_grid",),
    "land_cover": ("public.landcover",),
}


def gis(step, start=0):
    script = (HERE / "migrate_gis.sql").read_text()
    # No foreign login on the legacy server. Use session-private copies instead.
    script = script.replace("old_public.", "pg_temp.").replace("old_research.", "pg_temp.")
    last = int(query(HUB, f"SELECT max(id) FROM {GIS[step][0]}")) if step in ("capacity", "land_cover") else 0
    for lo in range(start, last + 1, 500000):
        hi = lo + 499999 if last else 9223372036854775807
        print(step, lo, hi, flush=True)
        with transaction(DB2) as tx:
            send, _ = tx
            send(f"\\set step {step}\n\\set from_id {lo}\n\\set to_id {hi}")
            stage(tx, HUB, "public.mv_recloud_license_region_map", "mv_recloud_license_region_map")
            for source in GIS.get(step, ()):
                stage(tx, HUB, source, source.split(".")[1], f"WHERE id BETWEEN {lo} AND {hi}" if last else "")
            if step == "verify":
                for sources in GIS.values():
                    for source in sources:
                        count = query(HUB, f"SELECT count(*) FROM {source}")
                        script = script.replace(f"(SELECT count(*) FROM pg_temp.{source.split('.')[1]})", count)
            send(script)


# backfill-fixed already received the October P9 correction. Never shift it twice.
SERIES = {
    "generation_1h": (PV, """SELECT CASE plant_id WHEN 1635 THEN 1633 ELSE plant_id END,
        CASE WHEN operator='namdong' AND fuel_type<>'solar' THEN timestamp-interval '1 hour'
             ELSE timestamp END, gen_kwh, source
        FROM public.generation LEFT JOIN public.plants USING (plant_id)"""),
    "demand_5min": (DEMAND, """SELECT timestamp, nullif(current_demand,'NaN'), nullif(current_supply,'NaN'),
        nullif(supply_capacity,'NaN'),nullif(supply_reserve,'NaN'),nullif(reserve_rate,'NaN'),
        nullif(operation_reserve,'NaN'),is_holiday,day_type FROM public.demand_5min"""),
    "generation_mix_5min": (DEMAND, """SELECT timestamp,solar_market,solar_ppa,solar_btm,wind,nuclear,
        gas,coal_total,coal_domestic,oil,hydro,pumped,renewable_total,renewable_new,renewable_renew,ess
        FROM public.gen_mix_5min"""),
    "jeju_supply_demand_5min": (DEMAND, "SELECT * FROM public.jeju_supply_demand"),
    "jeju_demand_1h": (HUB, "SELECT ts,demand_mw,source FROM public.jeju_demand_hourly"),
    "jeju_generation_mix_1h": (HUB, "SELECT ts,fuel_type,gen_mwh FROM public.jeju_generation_mix"),
    "smp_1h": (PV, """SELECT CASE region WHEN 'land' THEN 'mainland' ELSE region END,timestamp,price
        FROM public.smp_hourly"""),
    "smp_jeju_realtime_15min": (PV, "SELECT timestamp,price,is_confirmed FROM public.smp_realtime_jeju"),
    "smp_weighted_avg": (PV, """SELECT CASE region WHEN 'land' THEN 'mainland' ELSE region END,
        period_type,price_type,period,weighted_avg FROM public.smp_weighted_avg"""),
    "heat_demand_1h": (DEMAND, """SELECT l.id,h.timestamp,h.heat_demand,h.wind_direction,h.wind_speed,
        h.rain_daily,h.rain_1h,h.humidity,h.temperature_chill,h.temperature FROM public.heat_demand h
        LEFT JOIN public.heat_demand_location l ON l.name=h.branch"""),
    "weather_asos_1h": (PV, """SELECT s.station_id,w.timestamp,w.temperature,w.humidity,w.solar_radiation
        FROM public.weather_asos w LEFT JOIN (VALUES {stations}) s(station_id,station_name) USING (station_name)"""),
    "weather_aws_1d": (HUB, """SELECT stn,obs_date,ta,wd,ws,rn_day,rn_hr1,hm,pa,ps,imputed
        FROM pf.aws_obs_daily"""),
}


def station_values():
    with (ROOT / "pipeline/fetch_data/config/station_list.csv").open(encoding="utf-8-sig") as f:
        return ",".join("(%d,'%s')" % (int(r["지점"]), r["지점명"].replace("'", "''"))
                        for r in csv.DictReader(f))


def verify_series(name):
    """Compare a snapshot through its last timestamp. Never silently ignore corrections."""
    db, sql = SERIES[name]
    if name == "weather_asos_1h":
        sql = sql.format(stations=station_values())
    target = "timeseries." + name
    columns = query(DB1, f"""SELECT string_agg(quote_ident(attname), ',' ORDER BY attnum)
        FROM pg_attribute WHERE attrelid='{target}'::regclass AND attnum>0 AND NOT attisdropped""")
    time = "period" if name == "smp_weighted_avg" else "day" if name == "weather_aws_1d" else "ts"
    latest = query(DB1, f"SELECT max({time}) FROM {target}")
    if not latest:
        raise RuntimeError(f"{target} is empty")
    summary = "SELECT count(*),sum(hashtextextended(t::text,0)) FROM "
    actual = query(DB1, summary + f"{target} t")
    expected = query(db, summary + f"({sql}) t({columns}) WHERE {time} <= '{latest}'")
    print(name, latest, actual, "match" if actual == expected else f"source={expected}", flush=True)
    return actual == expected


def series(name):
    db, sql = SERIES[name]
    target = "timeseries." + name
    print(target, flush=True)
    with transaction(DB1) as tx:
        send, _ = tx
        send(f"""LOCK {target} IN SHARE ROW EXCLUSIVE MODE;
            DO $$ BEGIN ASSERT NOT EXISTS (SELECT FROM {target}), 'initial copy requires empty table'; END $$;""")
        if name == "heat_demand_1h":
            copy(tx, DEMAND, "catalog.heat_supply_branch",
                 "SELECT id,name,address,latitude,longitude FROM public.heat_demand_location")
        if name == "weather_asos_1h":
            stations = station_values()
            sql = sql.format(stations=stations)
            copy(tx, PV, "catalog.station(station_id,station_name,network,has_solar_sensor)",
                 f"""SELECT station_id,station_name,'asos',has_solar_sensor
                 FROM (VALUES {stations}) s(station_id,station_name) LEFT JOIN
                 (SELECT DISTINCT station_name,has_solar_sensor FROM research.weather_asos) w USING(station_name)""")
        if name == "weather_aws_1d":
            send("CREATE TEMP TABLE aws(id int, name text, network text);")
            copy(tx, HUB, "aws", "SELECT DISTINCT stn,name,lower(type) FROM pf.aws_obs_daily")
            send("""INSERT INTO catalog.station(station_id,station_name,network)
                SELECT * FROM aws ON CONFLICT (station_id) DO NOTHING;
                DO $$ BEGIN ASSERT NOT EXISTS (SELECT FROM aws a JOIN catalog.station s ON a.id=s.station_id
                    WHERE a.network<>s.network OR a.name<>s.station_name), 'station conflict'; END $$;""")
        send(f"CREATE TEMP TABLE incoming (LIKE {target});")
        copy(tx, db, "incoming", sql)
        send(f"""INSERT INTO {target} SELECT * FROM incoming;
            DO $$ BEGIN ASSERT (SELECT count(*) FROM incoming) > 0 AND
                (SELECT count(*) FROM incoming) = (SELECT count(*) FROM {target}); END $$;
            SELECT '{target}',count(*) FROM {target}; ANALYZE {target};""")


def permits():
    folder = ROOT / "data/pv_facility/normalized/20261201"
    with transaction(DB2) as tx:
        send, stream = tx
        for name in ("geocoded", "permit_key", "members"):
            path = folder / f"facilities_{name}.csv"
            with path.open(encoding="utf-8-sig") as f:
                header = next(csv.reader(f))
                if not all(k.isidentifier() for k in header):
                    raise ValueError(path)
                columns = ",".join(f'"{k}"' for k in header)
                definition = ",".join(f'"{k}" text' for k in header)
                extra = ",member_row serial" if name == "members" else ""
                send(f"CREATE TEMP TABLE {name} ({definition}{extra});")
                send(f"COPY {name} ({columns}) FROM STDIN WITH (FORMAT csv);")
                for line in f:
                    if line.rstrip() == r"\.":
                        raise ValueError("unexpected COPY terminator")
                    stream.write(line.encode())
                send(r"\.")
                send(f"ANALYZE {name};")
        send((HERE / "migrate_permits.sql").read_text())


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        if arg == "units":
            units()
        elif arg == "permits":
            permits()
        elif arg == "verify_series":
            if not all([verify_series(name) for name in SERIES]):
                sys.exit("source data has changed or differs")
        elif arg in SERIES:
            series(arg)
        elif arg.split(":")[0] in (*GIS, "verify"):
            name, _, offset = arg.partition(":")
            gis(name, int(offset or "0"))
        else:
            sys.exit("unknown stage")
