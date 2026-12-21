"""Collect the latest hourly ASOS, AWS and GK2A observations together."""
import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone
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

from pipeline.prefect_flows.aws_flow import DSN, SECRET, fetch, fetch_stations, parse_hour, store, write_stations
from pipeline.prefect_flows.solar_irradiance_flow import NAS, collect_points

KST = ZoneInfo('Asia/Seoul')


def parse_asos_hour(body, ts):
    data = json.loads(body)
    if not isinstance(data, list) or not data:
        raise ValueError(f'ASOS response empty at {ts}')
    rows = {}
    for row in data:
        station = int(row['STN_ID'])
        if datetime.strptime(str(row['TM']), '%Y%m%d%H%M') != ts or station in rows or station <= 0:
            raise ValueError(f'ASOS timestamp or station mismatch at {ts}')
        temperature, humidity, solar = (float(row[k]) if row[k] not in (None, '') else None
                                         for k in ('TA', 'HM', 'SI'))
        if any(v is not None and not math.isfinite(v) for v in (temperature, humidity, solar)) or (humidity is not None and humidity > 100):
            raise ValueError(f'ASOS invalid values at {ts}/{station}')
        rows[station] = (station, ts, temperature if temperature is not None and temperature > -90 else None,
                         humidity if humidity is not None and humidity >= 0 else None,
                         solar if solar is not None and solar >= 0 else None)
    return list(rows.values())


def known_stations(conn):
    with conn, conn.cursor() as cur:
        cur.execute('SELECT station_id FROM catalog.station')
        return {row[0] for row in cur.fetchall()}


async def ensure_stations(session, key, conn, ts, rows):
    known = await asyncio.to_thread(known_stations, conn)
    missing = {row[0] for row in rows} - known
    if missing:
        stations = await fetch_stations(session, key, ts)
        if not missing <= stations.keys():
            raise ValueError(f'unregistered KMA stations {sorted(missing-stations.keys())}')
        await asyncio.to_thread(write_stations, conn, {i: stations[i] for i in missing}, True)


def stored_aws_hours(conn, hours):
    with conn, conn.cursor() as cur:
        cur.execute('SELECT ts FROM catalog.aws_hourly_collection WHERE ts=ANY(%s)', (hours,))
        return {row[0] for row in cur.fetchall()}


async def live_aws(session, key, hours):
    with closing(await asyncio.to_thread(psycopg2.connect, DSN, connect_timeout=10)) as conn:
        complete = await asyncio.to_thread(stored_aws_hours, conn, hours)
        missing = [ts for ts in hours if ts not in complete]
        if not missing:
            return 0
        bodies = await asyncio.gather(*(fetch(session, 'awsh.php', key, tm=ts.strftime('%Y%m%d%H%M')) for ts in missing))
        results = [parse_hour(body, ts) for ts, body in zip(missing, bodies)]
        if any(not rows for rows in results):
            raise RuntimeError('live AWS hour has no observations')
        await ensure_stations(session, key, conn, missing[-1], [row for rows in results for row in rows])
        return await asyncio.to_thread(store, conn, missing, results)


def store_asos(conn, rows):
    with conn, conn.cursor() as cur:
        # Establish the daily recovery cursor before any live observations are written.
        cur.execute('''INSERT INTO catalog.asos_daily_collection(source_day)
            SELECT max(ts)::date FROM timeseries.weather_asos_1h
            HAVING max(ts) IS NOT NULL AND NOT EXISTS (SELECT 1 FROM catalog.asos_daily_collection)
            ON CONFLICT (source_day) DO NOTHING''')
        execute_values(cur, '''INSERT INTO timeseries.weather_asos_1h
            (station_id,ts,temperature,humidity,solar_radiation) VALUES %s
            ON CONFLICT (station_id,ts) DO UPDATE SET
            temperature=coalesce(excluded.temperature,weather_asos_1h.temperature),
            humidity=coalesce(excluded.humidity,weather_asos_1h.humidity),
            solar_radiation=coalesce(excluded.solar_radiation,weather_asos_1h.solar_radiation)''', rows)
    return len(rows)


async def live_asos(session, key, hours):
    bodies = await asyncio.gather(*(fetch(session, 'kma_sfctm2.php', key, tm=ts.strftime('%Y%m%d%H%M'), disp=1) for ts in hours))
    rows = [row for ts, body in zip(hours, bodies) for row in parse_asos_hour(body, ts)]
    with closing(await asyncio.to_thread(psycopg2.connect, DSN, connect_timeout=10)) as conn:
        await ensure_stations(session, key, conn, hours[-1], rows)
        return await asyncio.to_thread(store_asos, conn, rows)


async def live_solar(session, key, hours):
    if subprocess.check_output(['stat', '-f', '-c', '%T', str(NAS)], text=True).strip() not in ('smb2', 'cifs'):
        raise RuntimeError('GK2A NAS mount unavailable')
    total = 0
    with closing(await asyncio.to_thread(psycopg2.connect, DSN, connect_timeout=10)) as conn:
        for hour in hours:
            with conn, conn.cursor() as cur:
                cur.execute('''SELECT s.site_id,s.lat,s.lon FROM catalog.site s
                    LEFT JOIN timeseries.solar_irradiance_1h g ON g.site_id=s.site_id AND g.ts=%s
                    WHERE s.fuel_type='solar' AND g.site_id IS NULL ORDER BY s.site_id''', (hour,))
                sites = cur.fetchall()
            if not sites:
                continue
            if any(lat is None or lon is None for _, lat, lon in sites):
                raise ValueError('live GK2A solar site coordinates missing')
            source_at = hour.replace(tzinfo=KST).astimezone(timezone.utc)
            path = Path(f'satellite/gk2a/ai-dsr/live/{source_at:%Y/%m/%Y%m%d%H%M}.json')
            total += await collect_points(session, key, conn, [source_at], sites, path)
    return total


@flow(name='Hourly nationwide weather collection', log_prints=True, retries=2, retry_delay_seconds=120)
async def hourly_weather_live():
    key = Path(SECRET).read_text().strip()
    hour = datetime.now(KST).replace(tzinfo=None, minute=0, second=0, microsecond=0)
    hours = [hour - timedelta(hours=1), hour]
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=8),
                                      timeout=aiohttp.ClientTimeout(total=None, sock_connect=20, sock_read=120)) as session:
        results = await asyncio.gather(live_asos(session, key, hours), live_aws(session, key, hours),
                                       live_solar(session, key, hours), return_exceptions=True)
    totals = dict(zip(('ASOS', 'AWS', 'GK2A'), results))
    for source, result in totals.items():
        print(source, result)
    if any(isinstance(result, BaseException) for result in results):
        raise RuntimeError('One or more live weather sources failed; completed data is retained')
    return totals


async def deploy(image, auth_file, pgpass, nas):
    deployment = await Deployment.build_from_flow(
        flow=hourly_weather_live, name='hourly-weather-live', work_pool_name='energy-pool',
        path='/app', entrypoint='pipeline/prefect_flows/weather_live_flow.py:hourly_weather_live',
        schedules=[CronSchedule(cron='15 * * * *', timezone='Asia/Seoul')],
        job_variables={'image': image, 'image_pull_policy': 'Never', 'auto_remove': True,
                       'env': {'TZ': 'Asia/Seoul', 'PREFECT_API_URL': 'http://energy-prefect-server:4200/api',
                               'PGPASSFILE': '/run/secrets/db1.pgpass'},
                       'networks': ['pv-pipeline-network', 'energy-db-next_default'],
                       'volumes': [f'{auth_file}:{SECRET}:ro', f'{pgpass}:/run/secrets/db1.pgpass:ro',
                                   f'{nas}:{NAS}']})
    print('hourly-weather-live', await deployment.apply())


if __name__ == '__main__':
    asyncio.run(deploy(*sys.argv[1:]))
