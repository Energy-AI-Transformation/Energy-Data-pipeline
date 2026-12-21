"""Collect KMA nationwide hourly AWS observations into DB1 in time order."""
import asyncio
from contextlib import closing
from datetime import datetime, timedelta
import math
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import aiohttp
import psycopg2
from psycopg2.extras import execute_values
from prefect import flow
from prefect.client.schemas.schedules import CronSchedule
from prefect.deployments import Deployment

BASE = "https://apihub.kma.go.kr/api/typ01/url/"
SECRET = "/run/secrets/kma-auth-key"
DSN = "postgresql://timeseries_writer@timeseries-db:5432/energy_timeseries"
FIRST = datetime(2018, 1, 1)
HOUR = timedelta(hours=1)
KST = ZoneInfo("Asia/Seoul")
BATCH = 24
MAX_HOURS = 10000
DEFAULT_HOURS = 2000
LIVE_RESERVE_HOURS = 24
MISSING = {-99.0, -99.9, -999.0, -999.9, -9999.0}


def data_lines(body):
    if not body.lstrip().startswith("#START7777") or not body.rstrip().endswith("#7777END"):
        raise ValueError("unexpected or incomplete KMA response")
    return [line for line in body.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def parse_hour(body, ts):
    rows = {}
    for line in data_lines(body):
        parts = line.split()
        if len(parts) != 10 or datetime.strptime(parts[0], "%Y%m%d%H%M") != ts:
            raise ValueError(f"unexpected AWS row at {ts}")
        station = int(parts[1])
        if station <= 0 or station in rows:
            raise ValueError(f"invalid or duplicate station {station} at {ts}")
        values = [float(v) for v in parts[2:]]
        # Old AWS records also use 888.8 for temperature/direction and 88.8 for wind.
        for idx, value in enumerate(values):
            if not math.isfinite(value):
                raise ValueError(f"non-finite AWS value at {ts}/{station}")
            if (value in MISSING or (idx in (0, 1, 5) and value in (888.8, 999.9))
                    or (idx == 2 and value in (88.8, 888.8, 999.9))):
                values[idx] = None
        rows[station] = (station, ts, *values)
    return [rows[station] for station in sorted(rows)]


def parse_stations(body, network):
    stations = {}
    prefix = 10 if network == "asos" else 8
    for line in data_lines(body):
        parts = line.split(maxsplit=prefix)
        station, lon, lat = int(parts[0]), float(parts[1]), float(parts[2])
        name = parts[prefix].strip().split()[0]
        if not (station > 0 and -90 <= lat <= 90 and -180 <= lon <= 180 and name != "----"):
            raise ValueError(f"invalid station metadata {station}")
        if station in stations:
            raise ValueError(f"duplicate station metadata {station}")
        stations[station] = (station, name, network, lat, lon)
    if not stations:
        raise ValueError(f"empty {network} station metadata")
    return stations


async def fetch(session, endpoint, key, **params):
    for attempt in range(3):
        try:
            async with session.get(BASE + endpoint, params=dict(params, stn=0, help=0, authKey=key)) as response:
                if response.status in (401, 403, 429):
                    raise PermissionError(f"KMA {endpoint} HTTP {response.status}: authorization or daily quota")
                if response.status == 200:
                    return await response.text()
                message = f"HTTP {response.status}"
        except (aiohttp.ClientError, asyncio.TimeoutError) as error:
            message = type(error).__name__
        if attempt < 2:
            await asyncio.sleep(2 ** (attempt + 1))
    raise RuntimeError(f"KMA {endpoint} request failed: {message}")


async def fetch_stations(session, key, ts):
    stamp = ts.strftime("%Y%m%d%H%M")
    aws, sfc = await asyncio.gather(
        fetch(session, "stn_inf.php", key, tm=stamp, inf="AWS"),
        fetch(session, "stn_inf.php", key, tm=stamp, inf="SFC"),
    )
    return parse_stations(aws, "aws") | parse_stations(sfc, "asos")


def write_stations(conn, stations, current):
    with conn, conn.cursor() as cur:
        conflict = ("DO UPDATE SET lat=excluded.lat,lon=excluded.lon "
                    "WHERE (catalog.station.lat,catalog.station.lon) IS DISTINCT FROM (excluded.lat,excluded.lon)"
                    if current else "DO NOTHING")
        execute_values(cur, f"""INSERT INTO catalog.station(station_id,station_name,network,lat,lon)
            VALUES %s ON CONFLICT (station_id) {conflict}""", list(stations.values()))
        cur.execute("SELECT station_id FROM catalog.station")
        return {r[0] for r in cur.fetchall()}


def progress(conn, end, max_hours):
    with conn, conn.cursor() as cur:
        cur.execute("SELECT pg_try_advisory_lock(71348, 1)")
        if not cur.fetchone()[0]:
            raise RuntimeError("AWS collection already running")
        cur.execute("""SELECT count(*) FROM catalog.aws_hourly_collection
            WHERE collected_at >= date_trunc('day',now(),'Asia/Seoul')""")
        used = cur.fetchone()[0]
        limit = min(max_hours, max(0, MAX_HOURS - LIVE_RESERVE_HOURS - used))
        # Live hours can be recorded ahead of the historical backfill cursor.
        cur.execute("""SELECT h FROM generate_series(%s::timestamp,%s::timestamp,interval '1 hour') h
            WHERE NOT EXISTS (SELECT 1 FROM catalog.aws_hourly_collection c WHERE c.ts=h)
            ORDER BY h LIMIT %s""", (FIRST, end, limit))
        return [row[0] for row in cur.fetchall()]


def store(conn, hours, results):
    rows = [row for group in results for row in group]
    with conn, conn.cursor() as cur:
        execute_values(cur, """INSERT INTO timeseries.weather_aws_1h
            (station_id,ts,ta,wd,ws,rn_day,rn_hr1,hm,pa,ps) VALUES %s
            ON CONFLICT (station_id,ts) DO UPDATE SET ta=excluded.ta,wd=excluded.wd,
            ws=excluded.ws,rn_day=excluded.rn_day,rn_hr1=excluded.rn_hr1,hm=excluded.hm,
            pa=excluded.pa,ps=excluded.ps""", rows, page_size=2000)
        execute_values(cur, """INSERT INTO catalog.aws_hourly_collection(ts,row_count) VALUES %s
            ON CONFLICT (ts) DO UPDATE SET row_count=excluded.row_count,collected_at=now()""",
                       [(ts, len(group)) for ts, group in zip(hours, results)])
    return len(rows)


@flow(name="AWS nationwide hourly collection", log_prints=True)
async def aws_hourly_collection(max_hours: int = DEFAULT_HOURS):
    if not 1 <= max_hours <= MAX_HOURS:
        raise ValueError(f"max_hours must be 1..{MAX_HOURS}")
    key = Path(SECRET).read_text().strip()
    end = datetime.now(KST).replace(tzinfo=None, minute=0, second=0, microsecond=0) - HOUR
    with closing(psycopg2.connect(DSN, connect_timeout=10)) as conn:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT current_database(),current_user")
            if cur.fetchone() != ("energy_timeseries", "timeseries_writer"):
                raise RuntimeError("invalid AWS destination")
        pending_hours = await asyncio.to_thread(progress, conn, end, max_hours)
        limit = len(pending_hours)
        if not limit:
            return 0
        total = 0
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=8),
                                          timeout=aiohttp.ClientTimeout(total=60)) as session:
            current = await fetch_stations(session, key, end)
            known = await asyncio.to_thread(write_stations, conn, current, True)
            print(f"AWS: {pending_hours[0]:%Y-%m-%d %H}:00 ~ {pending_hours[-1]:%Y-%m-%d %H}:00, {limit} missing hours")
            for offset in range(0, limit, BATCH):
                hours = pending_hours[offset:offset + BATCH]
                bodies = await asyncio.gather(*(fetch(session, "awsh.php", key, tm=ts.strftime("%Y%m%d%H%M")) for ts in hours))
                results = [parse_hour(body, ts) for ts, body in zip(hours, bodies)]
                for ts, rows in zip(hours, results):
                    if not rows and ts >= end - 2 * HOUR:
                        raise RuntimeError(f"recent AWS hour has no observations: {ts}")
                    missing = {row[0] for row in rows} - known
                    if missing:
                        historical = await fetch_stations(session, key, ts)
                        if not missing <= historical.keys():
                            raise ValueError(f"unregistered station IDs at {ts}: {sorted(missing-historical.keys())}")
                        known = await asyncio.to_thread(write_stations, conn,
                            {i: historical[i] for i in missing}, False)
                total += await asyncio.to_thread(store, conn, hours, results)
                print(f"Committed through {hours[-1]:%Y-%m-%d %H}:00: {offset+len(hours)}/{limit} hours, {total} rows")
        return total


async def deploy(image, auth_file, pgpass):
    deployment = await Deployment.build_from_flow(
        flow=aws_hourly_collection, name="aws-nationwide-hourly", work_pool_name="energy-pool",
        path="/app", entrypoint="pipeline/prefect_flows/aws_flow.py:aws_hourly_collection",
        schedules=[CronSchedule(cron="20 * * * *", timezone="Asia/Seoul")],
        job_variables={"image": image, "image_pull_policy": "Never", "auto_remove": True,
                       "env": {"TZ": "Asia/Seoul", "PREFECT_API_URL": "http://energy-prefect-server:4200/api",
                               "PGPASSFILE": "/run/secrets/db1.pgpass"},
                       "networks": ["pv-pipeline-network", "energy-db-next_default"],
                       "volumes": [f"{auth_file}:{SECRET}:ro", f"{pgpass}:/run/secrets/db1.pgpass:ro"]})
    print("aws-nationwide-hourly", await deployment.apply())


if __name__ == "__main__":
    asyncio.run(deploy(*sys.argv[1:]))
