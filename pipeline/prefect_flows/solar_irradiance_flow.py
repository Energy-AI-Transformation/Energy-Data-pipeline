"""Collect hourly GK2A AI-DSR point observations for DB1 solar sites."""
import asyncio
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

import aiohttp
import psycopg2
from psycopg2.extras import execute_values
from prefect import flow
from prefect.client.schemas.schedules import CronSchedule
from prefect.deployments import Deployment

from pipeline.prefect_flows.aws_flow import DSN, SECRET

URL = "https://apihub.kma.go.kr/api/typ01/cgi-bin/url/nph_sun_sat_ana_txt"
FIRST = date(2019, 7, 25)
KST = ZoneInfo("Asia/Seoul")
NAS = Path("/nas-weather")
MAX_DAYS = 3


def day_times(day):
    return [datetime(day.year, day.month, day.day, h, tzinfo=timezone.utc) for h in range(24)]


def parse_day(body, day, lat, lon):
    return parse_points(body, day_times(day), lat, lon)


def parse_points(body, times, lat, lon):
    lines = [[cell.strip() for cell in line.strip().strip("|").split("|")]
             for line in body.splitlines() if line.strip().startswith("|")]
    stamps = [ts.strftime("%Y%m%d%H%M") for ts in times]
    if len(lines) != 2 or lines[0] != ["TMFC", "VAR", "LON", "LAT", *stamps]:
        raise ValueError(f"unexpected GK2A header for {times[0]}")
    fields = lines[1]
    if (len(fields) != 4 + len(times) or fields[:2] != [stamps[0], "AI-DSR"]
            or not math.isclose(float(fields[2]), lon, rel_tol=0, abs_tol=0.000051)
            or not math.isclose(float(fields[3]), lat, rel_tol=0, abs_tol=0.000051)):
        raise ValueError(f"unexpected GK2A point response for {times[0]}")
    values = [float(v) for v in fields[4:]]
    if any(not math.isfinite(v) or v < 0 for v in values if not math.isnan(v)):
        raise ValueError(f"invalid GK2A irradiance for {times[0]}")
    return [(ts.astimezone(KST).replace(tzinfo=None), ts, None if math.isnan(v) else v)
            for ts, v in zip(times, values)]


async def fetch_points(session, key, times, lat, lon):
    params = dict(tm1=times[0].strftime("%Y%m%d%H%M"), tm2=times[-1].strftime("%Y%m%d%H%M"), int=60,
                  lat=lat, lon=lon, authKey=key)
    for attempt in range(2):
        try:
            async with session.get(URL, params=params) as response:
                if response.status in (401, 403, 429):
                    raise PermissionError(f"GK2A HTTP {response.status}: authorization or quota")
                if response.status == 200:
                    body = await response.text()
                    parse_points(body, times, lat, lon)
                    return body
                message = f"HTTP {response.status}"
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            message = type(exc).__name__
        if attempt == 0:
            await asyncio.sleep(2)
    raise RuntimeError(f"GK2A request failed: {times[0]} ({lat}, {lon}): {message}")


def progress(conn):
    with conn, conn.cursor() as cur:
        cur.execute("SELECT current_database(),current_user,pg_try_advisory_lock(71348,2)")
        if cur.fetchone() != ("energy_timeseries", "timeseries_writer", True):
            raise RuntimeError("invalid DB1 destination or solar collection already running")
        cur.execute("""SELECT s.site_id,s.lat,s.lon,coalesce(max(d.source_day)+1,%s)
            FROM catalog.site s LEFT JOIN catalog.solar_point_day d USING(site_id)
            WHERE s.fuel_type='solar' GROUP BY s.site_id ORDER BY s.site_id""", (FIRST,))
        sites = cur.fetchall()
    if not sites or any(lat is None or lon is None for _, lat, lon, _ in sites):
        raise RuntimeError("solar sites missing coordinates")
    return sites


def coordinate(lat, lon):
    return f"{lat:.8f},{lon:.8f}"


async def collect_day(session, key, conn, day, sites):
    relative = Path(f"satellite/gk2a/ai-dsr/points/{day:%Y/%m/%Y%m%d}.json")
    return await collect_points(session, key, conn, day_times(day), sites, relative, day)


async def collect_points(session, key, conn, times, sites, relative, day=None):
    path = NAS / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.loads(path.read_text()) if path.exists() else {}
    missing = {coordinate(lat, lon): (lat, lon) for _, lat, lon in sites
               if coordinate(lat, lon) not in raw}
    results = await asyncio.gather(*(fetch_points(session, key, times, *point) for point in missing.values()),
                                   return_exceptions=True)
    errors = []
    for point, result in zip(missing, results):
        if isinstance(result, BaseException):
            errors.append(result)
        else:
            raw[point] = result
    if raw and missing:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(raw, ensure_ascii=False))
        temporary.replace(path)
    if errors:
        raise RuntimeError(f"{times[0]}: {len(errors)} point requests failed; {len(raw)} cached: {errors[0]}")
    rows, manifests = [], []
    for site_id, lat, lon in sites:
        body = raw[coordinate(lat, lon)]
        values = parse_points(body, times, lat, lon)
        manifests.append((site_id, day, lat, lon, str(relative), sha256(body.encode()).hexdigest(),
                          sum(v is None for _, _, v in values)))
        rows.extend((site_id, ts, source_at, value, "point") for ts, source_at, value in values)
    with conn, conn.cursor() as cur:
        execute_values(cur, """INSERT INTO timeseries.solar_irradiance_1h
            (site_id,ts,source_at,ghi_mj_m2,source_kind) VALUES %s
            ON CONFLICT (site_id,ts) DO UPDATE SET ghi_mj_m2=excluded.ghi_mj_m2
            WHERE timeseries.solar_irradiance_1h.source_kind='point'""",
                       sorted(rows, key=lambda row: (row[1],row[0])), page_size=2000)
        if day is not None:
            execute_values(cur, """INSERT INTO catalog.solar_point_day
            (site_id,source_day,lat,lon,raw_path,response_sha256,null_count) VALUES %s
            ON CONFLICT (site_id,source_day) DO UPDATE SET lat=excluded.lat,lon=excluded.lon,
            raw_path=excluded.raw_path,response_sha256=excluded.response_sha256,
            null_count=excluded.null_count,collected_at=now()""", manifests)
    print(f"Committed {times[0]} UTC: {len(sites)} solar sites, {len(rows)} hours, "
          f"{sum(row[-1] for row in manifests)} missing values, {len(missing)} API requests")
    return len(rows)


@flow(name="GK2A solar hourly collection", log_prints=True, retries=2, retry_delay_seconds=60)
async def solar_hourly_collection(max_days: int = MAX_DAYS):
    if not 1 <= max_days <= MAX_DAYS:
        raise ValueError(f"max_days must be 1..{MAX_DAYS}")
    if subprocess.check_output(["stat", "-f", "-c", "%T", str(NAS)], text=True).strip() not in ("smb2", "cifs"):
        raise RuntimeError("NAS mount unavailable")
    key = Path(SECRET).read_text().strip()
    end = datetime.now(timezone.utc).date() - timedelta(days=1)
    with closing(psycopg2.connect(DSN, connect_timeout=10)) as conn:
        sites = progress(conn)
        total = 0
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=6),
                                          timeout=aiohttp.ClientTimeout(total=None, sock_connect=20, sock_read=180)) as session:
            for _ in range(max_days):
                day = min(start for _, _, _, start in sites)
                if day > end:
                    break
                batch = [(i, lat, lon) for i, lat, lon, start in sites if start == day]
                print(f"Fetching {day} UTC for {len(batch)} solar sites")
                total += await collect_day(session, key, conn, day, batch)
                sites = [(i, lat, lon, start + timedelta(days=1) if start == day else start)
                         for i, lat, lon, start in sites]
    return total


async def deploy(image, auth_file, pgpass, nas):
    deployment = await Deployment.build_from_flow(
        flow=solar_hourly_collection, name="gk2a-solar-hourly", work_pool_name="energy-pool",
        path="/app", entrypoint="pipeline/prefect_flows/solar_irradiance_flow.py:solar_hourly_collection",
        schedules=[CronSchedule(cron="45 * * * *", timezone="Asia/Seoul")],
        job_variables={"image": image, "image_pull_policy": "Never", "auto_remove": True,
                       "env": {"TZ": "Asia/Seoul", "PREFECT_API_URL": "http://energy-prefect-server:4200/api",
                               "PGPASSFILE": "/run/secrets/db1.pgpass"},
                       "networks": ["pv-pipeline-network", "energy-db-next_default"],
                       "volumes": [f"{auth_file}:{SECRET}:ro", f"{pgpass}:/run/secrets/db1.pgpass:ro",
                                   f"{nas}:{NAS}"]})
    print("gk2a-solar-hourly", await deployment.apply())


if __name__ == "__main__":
    asyncio.run(deploy(*sys.argv[1:]))
