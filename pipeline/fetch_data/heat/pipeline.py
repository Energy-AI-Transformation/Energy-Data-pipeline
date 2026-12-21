"""Archive KDH snapshots on NAS and upsert the canonical DB1 tables."""
from contextlib import closing
from datetime import datetime
import gzip
import json
from pathlib import Path
import subprocess
from zoneinfo import ZoneInfo

import psycopg2
from psycopg2.extras import execute_values

from .collector import decode, fetch_pages

DSN = 'postgresql://timeseries_writer@timeseries-db:5432/energy_timeseries'
NAS = Path('/nas-weather')
ROOT = NAS / 'kdh/production'
SECRET = Path('/run/secrets/safetydata-api-key')
KST = ZoneInfo('Asia/Seoul')


def store(cur, branches, facilities, records):
    execute_values(cur, '''INSERT INTO catalog.kdh_branch(branch_code,branch_name) VALUES %s
        ON CONFLICT (branch_code) DO UPDATE SET branch_name=excluded.branch_name''', list(branches.items()))
    facility_rows = [(branch, supply, supply_name, facility, facility_name)
                     for (branch, supply, facility), (supply_name, facility_name) in facilities.items()]
    keys = execute_values(cur, '''INSERT INTO catalog.kdh_facility
        (branch_code,supply_code,supply_name,source_facility_code,facility_name) VALUES %s
        ON CONFLICT (branch_code,supply_code,source_facility_code) DO UPDATE
        SET supply_name=excluded.supply_name,facility_name=excluded.facility_name
        RETURNING facility_id,branch_code,supply_code,source_facility_code''', facility_rows, fetch=True)
    ids = {(branch, supply, facility): fid for fid, branch, supply, facility in keys}
    rows = [(ids[branch, supply, facility], item, day, hour, *values)
            for (branch, supply, facility, item, day, hour), values in records.items()]
    execute_values(cur, '''INSERT INTO timeseries.kdh_production_1h
        (facility_id,item_code,performance_date,performance_hour,amount,source_created,source_modified,modified_order)
        VALUES %s ON CONFLICT (facility_id,item_code,performance_date,performance_hour) DO UPDATE
        SET amount=excluded.amount,source_created=excluded.source_created,
            source_modified=excluded.source_modified,modified_order=excluded.modified_order
        WHERE excluded.modified_order > kdh_production_1h.modified_order''',
        sorted(rows, key=lambda row: (row[2], row[3], row[0], row[1])), page_size=5000)
    return len(rows)


def sync_snapshot(conn, path):
    with gzip.open(path, 'rt', encoding='utf-8') as file:
        raw = json.load(file, parse_float=str)
    if raw.get('source') != 'DSSP-IF-20392':
        raise ValueError('KDH 원천 스냅샷 형식 오류')
    decoded = decode(raw['rows'])
    with conn, conn.cursor() as cur:
        sent = store(cur, *decoded)
    archive = ROOT / 'raw' / path.name[:4] / path.name[4:6]
    archive.mkdir(parents=True, exist_ok=True)
    path.replace(archive / path.name)
    print(f'KDH snapshot {path.name}: {sent} records processed')
    return sent


def run_once(sync_only=False):
    if subprocess.check_output(['stat', '-f', '-c', '%T', str(NAS)], text=True).strip() not in ('smb2', 'cifs'):
        raise RuntimeError('KDH NAS 마운트 미확인')
    pending = ROOT / 'pending'
    pending.mkdir(parents=True, exist_ok=True)
    with closing(psycopg2.connect(DSN, connect_timeout=10)) as conn:
        with conn, conn.cursor() as cur:
            cur.execute('SELECT current_database(),current_user,pg_try_advisory_lock(71348,3)')
            if cur.fetchone() != ('energy_timeseries', 'timeseries_writer', True):
                raise RuntimeError('KDH DB1 대상 불일치 또는 중복 실행')
        total = sum(sync_snapshot(conn, path) for path in sorted(pending.glob('*.json.gz')))
        if not sync_only:
            key = SECRET.read_text().strip()
            records = fetch_pages(key)
            # Validate before queueing so an invalid response cannot block every future run.
            decode(records)
            path = pending / f'{datetime.now(KST):%Y%m%dT%H%M%S%f}.json.gz'
            temporary = path.with_suffix('.tmp')
            with gzip.open(temporary, 'wt', encoding='utf-8') as file:
                json.dump({'source': 'DSSP-IF-20392', 'rows': records}, file, ensure_ascii=False)
            temporary.replace(path)
            total += sync_snapshot(conn, path)
    return total
