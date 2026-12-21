"""전환 기간만 사용. 기존 수집 결과를 읽어 DB1을 갱신하고 외부 API는 호출하지 않는다."""
import asyncio
import json
from contextlib import closing
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_values
from prefect import flow
from prefect.client.schemas.schedules import CronSchedule
from prefect.deployments import Deployment

from ops.sql.next.migrate import DEMAND, PV, SERIES, station_values

# Hub 읽기는 운영 PV의 읽기 전용 FDW로 제한한다. 별도 운영 계정은 전달하지 않는다.
SOURCES = {**SERIES,
    "weather_aws_1d": (PV, """SELECT station_id,date,ta,wd,ws,rn_day,rn_hr1,hm,pa,ps,imputed
        FROM research.aws_obs_daily"""),
    "jeju_demand_1h": (PV, "SELECT timestamp,demand_mw,source FROM research.jeju_demand_hourly"),
    "jeju_generation_mix_1h": (PV, "SELECT timestamp,fuel_type,gen_mwh FROM research.jeju_generation_mix"),
}

# 지연 수신, 정정과 월말 보정분도 다시 읽는다. 긴 중단 뒤에는 마지막 적재일에서 재개한다.
REALTIME = {"demand_5min": 4, "generation_mix_5min": 4, "jeju_supply_demand_5min": 62}
DAILY = {"generation_1h": 70, "weather_asos_1h": 31, "smp_1h": 62,
         "smp_jeju_realtime_15min": 62, "smp_weighted_avg": None, "heat_demand_1h": 366,
         "weather_aws_1d": 31, "jeju_demand_1h": 100, "jeju_generation_mix_1h": 366}
SECRET = "/run/secrets/db1-sync.json"


def sync_table(src, dest, name, overlap):
    sql = SOURCES[name][1]
    if name == "weather_asos_1h":
        sql = sql.format(stations=station_values())
    target = "timeseries." + name
    time_col = {"weather_aws_1d": "day", "smp_weighted_avg": "period"}.get(name, "ts")
    with dest.cursor() as out, src.cursor(name="legacy_rows") as rows:
        out.execute("""SELECT array_agg(a.attname ORDER BY a.attnum),
                       array_agg(a.attname ORDER BY a.attnum) FILTER (WHERE a.attnum=ANY(i.indkey))
                       FROM pg_attribute a JOIN pg_index i ON i.indrelid=a.attrelid AND i.indisprimary
                       WHERE a.attrelid=%s::regclass AND a.attnum>0 AND NOT a.attisdropped""", (target,))
        columns, keys = out.fetchone()
        values = [c for c in columns if c not in keys]
        if overlap:
            out.execute(f"SELECT least(max({time_col}),localtimestamp) - %s * interval '1 day' FROM {target}", (overlap,))
            since = out.fetchone()[0]
            if since is None:
                raise RuntimeError(f"Initial migration required for {target}")
            ts = {"jeju_supply_demand_5min": "ts", "heat_demand_1h": "h.timestamp",
                  "weather_asos_1h": "w.timestamp", "weather_aws_1d": "date"}.get(name, "timestamp")
            sql += " WHERE " + ts + " >= " + out.mogrify("%s", (since,)).decode()
        rows.execute(sql)
        changed = seen = 0
        update = ", ".join(f"{col}=excluded.{col}" for col in values)
        statement = f"""INSERT INTO {target} AS old ({','.join(columns)}) VALUES %s
            ON CONFLICT ({','.join(keys)}) DO UPDATE SET {update}
            WHERE old IS DISTINCT FROM excluded"""
        while batch := rows.fetchmany(2000):
            execute_values(out, statement, batch, page_size=len(batch))
            changed += out.rowcount
            seen += len(batch)
        if not seen:
            raise RuntimeError(f"Empty source for {target}")
        out.execute(f"SELECT max({time_col}) FROM {target}")
        print(name, "read", seen, "changed", changed, "through", out.fetchone()[0], flush=True)
        return changed


@flow(name="DB1 migration sync", log_prints=True, retries=1, retry_delay_seconds=45)
def sync_db1(daily: bool = False):
    config = json.loads(Path(SECRET).read_text())
    result = {}
    with closing(psycopg2.connect(config["writer"], connect_timeout=10)) as dest:
        with dest, dest.cursor() as cur:
            cur.execute("SELECT current_database(),current_user,pg_try_advisory_lock(71349,%s)", (int(daily),))
            if cur.fetchone() != ("energy_timeseries", "timeseries_writer", True):
                raise RuntimeError("Wrong DB1 target or overlapping run")
        for db, key in ((DEMAND, "demand"), (PV, "pv")):
            tables = DAILY if daily else REALTIME
            if not any(SOURCES[name][0] == db for name in tables):
                continue
            with closing(psycopg2.connect(config[key], connect_timeout=10)) as src:
                src.set_session(readonly=True)
                for name, overlap in tables.items():
                    if SOURCES[name][0] == db:
                        with src, dest:
                            result[name] = sync_table(src, dest, name, overlap)
    return result


async def deploy(image, secret_file):
    for daily, name, cron in [(False, "db1-sync-realtime", "3-59/5 * * * *"),
                              (True, "db1-sync-daily", "35 11 * * *")]:
        deployment = await Deployment.build_from_flow(
            flow=sync_db1, name=name, work_pool_name="energy-pool", path="/app",
            entrypoint="pipeline/prefect_flows/db1_sync.py:sync_db1",
            parameters={"daily": daily}, schedules=[CronSchedule(cron=cron, timezone="Asia/Seoul")],
            job_variables={"image": image, "image_pull_policy": "Never", "auto_remove": True,
                           "env": {"TZ": "Asia/Seoul", "PREFECT_API_URL": "http://energy-prefect-server:4200/api"},
                           "networks": ["pv-pipeline-network", "weather-pipeline_prefect-new", "energy-db-next_default"],
                           "volumes": [f"{secret_file}:{SECRET}:ro"]})
        print(name, await deployment.apply())


if __name__ == "__main__":
    import sys
    asyncio.run(deploy(*sys.argv[1:]))
