"""기존 KDH 파일 최초 이관 및 승인 없는 일일 수집·PostgreSQL 증분 적재."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import shutil
from datetime import datetime
from pathlib import Path

import pandas as pd

from .collector import DB_FIELDS, KEY, KST, collect, database, initialize, seed_existing

DDL = """
CREATE TABLE IF NOT EXISTS public.kdh_production (
    branch_id TEXT NOT NULL, branch TEXT NOT NULL, supply TEXT NOT NULL,
    facility TEXT NOT NULL, item TEXT NOT NULL,
    day TEXT NOT NULL CHECK (day ~ '^[0-9]{8}$'),
    hour SMALLINT NOT NULL CHECK (hour BETWEEN 1 AND 24),
    amount NUMERIC NOT NULL, created TEXT NOT NULL, modified TEXT NOT NULL,
    modified_order BIGINT NOT NULL,
    PRIMARY KEY (branch_id, supply, facility, item, day, hour)
);
CREATE INDEX IF NOT EXISTS kdh_production_day_branch
    ON public.kdh_production (day, branch_id);
"""
UPSERT = f"""
INSERT INTO public.kdh_production ({','.join(DB_FIELDS)}) VALUES %s
ON CONFLICT ({','.join(KEY)}) DO UPDATE SET
{','.join(f'{col}=EXCLUDED.{col}' for col in DB_FIELDS if col not in KEY)}
WHERE EXCLUDED.modified_order > kdh_production.modified_order
"""


def prepare(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    codebook = root / 'kdh_codebook.csv'
    if not codebook.exists():
        book = json.loads(Path(__file__).with_name('codebook.json').read_text(encoding='utf-8'))
        records = [(field, code, name) for field, codes in book.items() for code, name in codes.items()]
        pd.DataFrame(records, columns=['field', 'code', 'description']).to_csv(codebook, index=False, encoding='utf-8-sig')
    return root / 'state' / 'production.sqlite3'


def copy_existing(source: Path, root: Path) -> None:
    """원본을 보존하고 CSV/XLSX와 요약만 이관한다. Slack 상태·비밀키는 제외한다."""
    files = sorted(p for p in source.rglob('*') if p.is_file() and
                   (p.suffix in {'.csv', '.xlsx'} or p.name == 'kdh_production_summary.json'))
    if not files or not list(source.glob('*/*_production.csv')):
        raise ValueError('지사별 production.csv가 있는 KDH_data 폴더를 지정하세요.')
    if root.resolve() == source.resolve() or source.resolve() in root.resolve().parents:
        raise ValueError('원본 폴더와 다른 대상 경로를 사용하세요.')
    # 먼저 전체 충돌을 검사한다. 같은 경로의 다른 파일은 덮어쓰지 않는다.
    for path in files:
        target = root / path.relative_to(source)
        if target.exists() and hashlib.sha256(path.read_bytes()).digest() != hashlib.sha256(target.read_bytes()).digest():
            raise FileExistsError(f'대상에 다른 파일이 있습니다: {target}')
    for path in files:
        target = root / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            shutil.copy2(path, target)


def sync_pending(con, db_url: str | None = None) -> int:
    """미적재 날짜만 전송한다. DB 커밋 후 큐를 지워 실패 시 다음 실행에 재전송한다."""
    from sqlalchemy import create_engine
    from psycopg2.extras import execute_values
    from pipeline.fetch_data.common.db_utils import resolve_db_url

    url = resolve_db_url(db_url)
    if not url:
        raise ValueError('DB_URL 또는 PV_DATABASE_URL을 설정하세요.')
    engine = create_engine(url)
    query = f"SELECT {','.join('r.' + col for col in DB_FIELDS)} FROM records r JOIN pending_db p ON r.day=p.day"
    sent = 0
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(DDL)
            with connection.connection.cursor() as cursor:
                for part in pd.read_sql_query(query, con, chunksize=5000):
                    execute_values(cursor, UPSERT, part.itertuples(index=False, name=None), page_size=1000)
                    sent += len(part)
        con.execute('DELETE FROM pending_db')
        con.commit()
    finally:
        engine.dispose()
    return sent


def run_once(source: str | None = None, files_only: bool = False, full_sync: bool = False,
             root: Path | None = None, db_url: str | None = None, sync_only: bool = False) -> dict:
    if root is None:
        from pipeline.fetch_data.common.paths import DATA_DIR
        root = Path(os.getenv('KDH_DATA_DIR', str(DATA_DIR / 'kdh')))
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    with (root / '.collector.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if source:
            copy_existing(Path(source), root)
        db = prepare(root)
        with database(db) as con:
            initialize(con)
            if source:
                from .collector import read_codebook
                seed_existing(con, root, read_codebook(root))
        result = {}
        if not source and not sync_only:
            result = collect(root, db, os.getenv('SAFETYDATA_API_KEY', ''),
                             datetime.now(KST).date().isoformat())
        with database(db) as con:
            if full_sync:
                con.execute('INSERT OR IGNORE INTO pending_db SELECT DISTINCT day FROM records')
                con.commit()
            sent = 0 if files_only else sync_pending(con, db_url)
            rows, branches, first, last = con.execute(
                'SELECT COUNT(*),COUNT(DISTINCT branch_id),MIN(day),MAX(day) FROM records').fetchone()
            pending = con.execute('SELECT COUNT(*) FROM pending_db').fetchone()[0]
        return {**result, 'stored_rows': rows, 'branches': branches,
                'first_date': first, 'last_date': last, 'db_sent_rows': sent, 'pending_db_days': pending}


def main():
    from dotenv import load_dotenv
    from pipeline.fetch_data.common.paths import PROJECT_ROOT
    load_dotenv(PROJECT_ROOT / '.env')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--import-from', help='최초 이관할 KDH_data 폴더; API 호출 없음')
    parser.add_argument('--files-only', action='store_true', help='DB 없이 파일·SQLite만 저장')
    parser.add_argument('--full-sync', action='store_true', help='DB 교체/복구 시 모든 날짜 재전송')
    parser.add_argument('--sync-only', action='store_true', help='API 호출 없이 대기 자료만 DB로 전송')
    args = parser.parse_args()
    try:
        result = run_once(args.import_from, args.files_only, args.full_sync, sync_only=args.sync_only)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception:
        # 접속 URL·API 키가 예외에 포함될 수 있어 CLI에 그대로 출력하지 않는다.
        parser.exit(1, 'KDH 수집/적재 실패. 설정과 원천 응답을 확인하세요.\n')


if __name__ == '__main__':
    main()
