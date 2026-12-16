"""KDH API 수집·누적 저장. HeatMap 수집기에서 이관; Slack 승인 의존 없음."""
from __future__ import annotations

import json
import re
import sqlite3
import ssl
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo

import pandas as pd
from openpyxl import Workbook

KST = ZoneInfo('Asia/Seoul')
ENDPOINT = 'https://www.safetydata.go.kr/V2/api/DSSP-IF-20392'
HEADERS = ['지사', '열공급시설', '열원시설', '생산항목', '실적일자', '실적시간', '열생산량', '생성일시', '수정일시']
FIELDS = ['branch', 'supply', 'facility', 'item', 'day', 'hour', 'amount', 'created', 'modified']
RAW = ['BROF_ID', 'HT_SPLY_FCLT_ID', 'HTSCE_FCLT_ID', 'PRDCTN_ARTCL_CD', 'PRFMNC_DT', 'PRFMNC_HR', 'HT_PRDCTN_AMNT', 'CRT_DT', 'MDFCN_DT']
KEY = ['branch_id', 'supply', 'facility', 'item', 'day', 'hour']
ORDER = ['branch', 'supply', 'facility', 'item', 'day', 'hour']
DB_FIELDS = ['branch_id', *FIELDS, 'modified_order']


@contextmanager
def database(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.execute('PRAGMA busy_timeout=30000')
    try:
        with con:
            yield con
    finally:
        con.close()


def initialize(con):
    con.executescript('''
      CREATE TABLE IF NOT EXISTS records (
        branch_id TEXT NOT NULL, branch TEXT NOT NULL, supply TEXT NOT NULL,
        facility TEXT NOT NULL, item TEXT NOT NULL, day TEXT NOT NULL,
        hour INTEGER NOT NULL, amount TEXT NOT NULL, created TEXT NOT NULL,
        modified TEXT NOT NULL, modified_order INTEGER NOT NULL,
        PRIMARY KEY (branch_id,supply,facility,item,day,hour));
      CREATE INDEX IF NOT EXISTS records_date ON records(day,branch_id);
      CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY,value TEXT);
      CREATE TABLE IF NOT EXISTS pending_db (day TEXT PRIMARY KEY);
      CREATE TRIGGER IF NOT EXISTS kdh_pending_insert AFTER INSERT ON records
      BEGIN INSERT OR IGNORE INTO pending_db VALUES (NEW.day); END;
      CREATE TRIGGER IF NOT EXISTS kdh_pending_update AFTER UPDATE ON records
      BEGIN INSERT OR IGNORE INTO pending_db VALUES (NEW.day); END;
      CREATE TABLE IF NOT EXISTS dirty_exports (
        year TEXT,branch_id TEXT,PRIMARY KEY(year,branch_id));
    ''')


def read_codebook(root):
    book = pd.read_csv(Path(root) / 'kdh_codebook.csv', dtype=str, keep_default_na=False)
    if book.duplicated(['field', 'code']).any():
        raise ValueError('코드북의 field/code가 중복됩니다.')
    return {field: dict(zip(part.code, part.description)) for field, part in book.groupby('field', sort=False)}


def validate(frame):
    if frame.empty or frame[DB_FIELDS[:-1]].isna().any().any():
        raise ValueError('응답이 비었거나 필수 값이 누락되었습니다.')
    if not frame.branch_id.str.fullmatch(r'\d+').all():
        raise ValueError('지사ID가 숫자가 아닙니다.')
    if (frame[FIELDS].astype(str) == '').any().any():
        raise ValueError('필수 값에 빈 문자열이 있습니다.')
    dates = pd.to_datetime(frame.day, format='%Y%m%d', errors='raise')
    if not frame.day.str.fullmatch(r'\d{8}').all() or not dates.dt.strftime('%Y%m%d').eq(frame.day).all():
        raise ValueError('실적일자 형식이 올바르지 않습니다.')
    hours = pd.to_numeric(frame.hour, errors='raise')
    amounts = pd.to_numeric(frame.amount, errors='raise')
    if not (hours.between(1, 24) & hours.eq(hours.astype(int))).all():
        raise ValueError('실적시간은 원래 코드 1~24여야 합니다.')
    if amounts.isna().any() or amounts.isin([float('inf'), float('-inf')]).any():
        raise ValueError('생산량이 유한한 숫자가 아닙니다.')
    frame = frame.copy()
    frame['hour'] = hours.astype(int)
    pd.to_datetime(frame.created, format='%Y/%m/%d %H:%M:%S.%f', errors='raise')
    frame['modified_order'] = pd.to_datetime(frame.modified, format='%Y/%m/%d %H:%M:%S.%f', errors='raise').astype('int64')
    if frame.duplicated(KEY).any():
        raise ValueError('실적 키가 중복됩니다. 서로 다른 시설을 임의로 합치지 않았습니다.')
    return frame[DB_FIELDS]


def decode(rows, book):
    raw = pd.DataFrame(rows)
    if not set(RAW).issubset(raw.columns):
        raise ValueError('API 필수 컬럼이 없습니다.')
    if raw[RAW].isna().any().any():
        raise ValueError('API 필수 컬럼에 null이 있습니다.')
    raw = raw[RAW].astype(str)
    frame = raw.rename(columns=dict(zip(RAW, FIELDS))).copy()
    frame['branch_id'] = raw.BROF_ID
    unmapped = {}
    for field, column in zip(RAW[:4], FIELDS[:4]):
        mapped = raw[field].map(book.get(field, {}))
        missing = raw.loc[mapped.isna(), field].unique().tolist()
        if missing:
            unmapped[field] = missing
        frame[column] = mapped.fillna('미등록 코드(' + raw[field] + ')')
    return validate(frame), unmapped


def fetch_pages(service_key, opener=urlopen):
    if not service_key:
        raise ValueError('SAFETYDATA_API_KEY가 설정되지 않았습니다.')
    context = ssl.create_default_context()
    try:
        import certifi
        context.load_verify_locations(certifi.where())
    except ImportError:
        pass

    def page(number):
        query = urlencode({'serviceKey': service_key, 'pageNo': number, 'numOfRows': 1000, 'returnType': 'json'})
        for attempt in range(3):
            try:
                with opener(ENDPOINT + '?' + query, timeout=45, context=context) as response:
                    result = json.loads(response.read().decode('utf-8-sig'), parse_float=str)
                break
            except (HTTPError, URLError, TimeoutError, OSError) as exc:
                if attempt == 2 or isinstance(exc, HTTPError) and exc.code not in [429, 500, 502, 503, 504]:
                    # 예외에 들어 있는 인증키 포함 URL을 로그/Slack으로 전달하지 않는다.
                    raise RuntimeError(f'API 연결 실패: {type(exc).__name__}') from None
                time.sleep(2 ** attempt)
        header = result.get('header', {})
        if str(header.get('resultCode')) != '00':
            raise RuntimeError(f"API 오류 코드 {header.get('resultCode', '없음')}; 등록 IP·이용승인·키를 확인하세요.")
        if not isinstance(result.get('body'), list):
            raise ValueError('API body가 목록이 아닙니다.')
        return result

    first = page(1)
    total = int(first['totalCount'])
    if total <= 0:
        raise ValueError('API가 0행을 반환했습니다. 기존 자료는 삭제하지 않습니다.')
    rows = first['body'][:]
    for number in range(2, (total + 999) // 1000 + 1):
        current = page(number)
        if int(current['totalCount']) != total:
            raise ValueError('페이지 수집 중 전체 행수가 바뀌었습니다. 다시 시도하세요.')
        rows.extend(current['body'])
    if len(rows) != total:
        raise ValueError('전체 행수와 실제 받은 행수가 다릅니다.')
    return rows


def upsert(con, frame):
    updates = ','.join(f'{field}=excluded.{field}' for field in DB_FIELDS if field not in KEY)
    sql = f'''INSERT INTO records ({','.join(DB_FIELDS)}) VALUES ({','.join('?' for _ in DB_FIELDS)})
        ON CONFLICT ({','.join(KEY)}) DO UPDATE SET {updates}
        WHERE excluded.modified_order > records.modified_order'''
    con.executemany(sql, frame.itertuples(index=False, name=None))


def seed_existing(con, root, book):
    if con.execute("SELECT 1 FROM metadata WHERE key='seeded'").fetchone():
        return
    branch_files = sorted(path for path in Path(root).glob('*/*_kdh_*_production.csv')
                          if re.fullmatch(r'\d+\(.+\)', path.parent.name))
    reverse = {name: code for code, name in book['BROF_ID'].items()}
    ambiguous = {name for name in reverse if list(book['BROF_ID'].values()).count(name) > 1}
    files = branch_files or sorted(Path(root).glob('*_kdh_전체_production.csv'))
    for path in files:
        frame = pd.read_csv(path, dtype=str, keep_default_na=False).rename(columns=dict(zip(HEADERS, FIELDS)))
        if branch_files:
            frame['branch_id'] = path.parent.name.split('(', 1)[0]
        else:
            if frame.branch.isin(ambiguous).any():
                raise ValueError('같은 지사명에 ID가 여러 개 있습니다. 지사ID 폴더의 CSV로 초기화해야 합니다.')
            frame['branch_id'] = frame.branch.map(reverse)
        upsert(con, validate(frame))
    con.execute("INSERT INTO metadata VALUES ('seeded','1')")


def sheet_name(supply, facility, repeated, used):
    name = f'{supply}_{facility}' if repeated else facility
    base = re.sub(r'[\\/?*\[\]:]', '_', name).strip("'")[:31] or '열원시설'
    candidate, index = base, 2
    while candidate.casefold() in used:
        suffix = f'_{index}'
        candidate, index = base[:31-len(suffix)] + suffix, index + 1
    used.add(candidate.casefold())
    return candidate


def write_excel(frame, path):
    workbook = Workbook(write_only=True)
    repeated = frame[['supply', 'facility']].drop_duplicates().groupby('facility').size()
    used, mapping = set(), []
    for (supply, facility), part in frame.groupby(['supply', 'facility'], sort=False):
        name = sheet_name(supply, facility, repeated[facility] > 1, used)
        sheet = workbook.create_sheet(name)
        sheet.append(HEADERS)
        values = part[FIELDS].copy()
        values['day'] = pd.to_datetime(values.day, format='%Y%m%d').dt.date
        values['amount'] = pd.to_numeric(values.amount, errors='raise')
        for row in values.itertuples(index=False, name=None):
            sheet.append(row)
        mapping.append({'name': name, 'supply': supply, 'facility': facility, 'rows': len(part), 'end': len(part) + 1})
    workbook.save(path)
    return mapping


def export_pending(con, root):
    root = Path(root)
    pending = con.execute('SELECT year,branch_id FROM dirty_exports ORDER BY year,branch_id').fetchall()
    mappings, replacements = {}, []
    with tempfile.TemporaryDirectory(prefix='.kdh_stage_', dir=root) as temporary:
        stage = Path(temporary)
        for year, branch_id in pending:
            frame = pd.read_sql_query('SELECT * FROM records WHERE branch_id=? AND day>=? AND day<?', con,
                                      params=(branch_id, year+'0101', str(int(year)+1)+'0101')).sort_values(ORDER)
            branch = frame.branch.iloc[0]
            safe_branch = re.sub(r'[\\/:*?"<>|]', '_', branch)
            folder = f'{branch_id}({safe_branch})'
            basename = f'{year}_kdh_{safe_branch}_production'
            csv_path, xlsx_path = stage/(basename+'.csv'), stage/(basename+'.xlsx')
            frame[FIELDS].set_axis(HEADERS, axis=1).to_csv(csv_path, index=False, encoding='utf-8-sig')
            sheets = write_excel(frame, xlsx_path)
            mappings[f'{year}:{branch_id}'] = {'branch': branch, 'folder': folder, 'file': xlsx_path.name, 'rows': len(frame), 'sheets': sheets}
            replacements.extend([(csv_path, root/folder/csv_path.name), (xlsx_path, root/folder/xlsx_path.name)])
        for year in sorted({item[0] for item in pending}):
            target = stage/f'{year}_kdh_전체_production.csv'
            query = f"SELECT {','.join(FIELDS)} FROM records WHERE day>=? AND day<? ORDER BY {','.join(ORDER)}"
            for number, frame in enumerate(pd.read_sql_query(query, con, params=(year+'0101', str(int(year)+1)+'0101'), chunksize=10000)):
                frame.set_axis(HEADERS, axis=1).to_csv(target, mode='w' if number==0 else 'a', header=number==0, index=False,
                                                     encoding='utf-8-sig' if number==0 else 'utf-8')
            replacements.append((target, root/target.name))
        for source, target in replacements:
            target.parent.mkdir(parents=True, exist_ok=True)
            source.replace(target)
    return mappings


def collect(root, db_path, service_key, run_day, fetcher=fetch_pages, clock=lambda: datetime.now(KST)):
    if clock().strftime('%Y-%m-%d') != run_day:
        raise ValueError('실행 날짜가 바뀌었습니다. 다시 실행하세요.')
    rows = fetcher(service_key)
    book = read_codebook(root)
    frame, unmapped = decode(rows, book)
    if clock().strftime('%Y-%m-%d') != run_day:
        raise ValueError('수집 중 날짜가 바뀌어 저장을 중단했습니다.')
    with database(db_path) as con:
        initialize(con)
        seed_existing(con, root, book)
        upsert(con, frame)
        partitions = frame[['day', 'branch_id']].assign(year=lambda d: d.day.str[:4])[['year', 'branch_id']].drop_duplicates()
        con.executemany('INSERT OR IGNORE INTO dirty_exports VALUES (?,?)', partitions.itertuples(index=False, name=None))
        con.commit()  # 파일 저장 실패 시 다음 실행에서 미완료 내보내기를 다시 수행한다.
        mappings = export_pending(con, root)
        summary_path = Path(root)/'kdh_production_summary.json'
        summary = json.loads(summary_path.read_text()) if summary_path.exists() else {}
        total = con.execute('SELECT COUNT(*) FROM records').fetchone()[0]
        summary.update(rows=total, processed_at_kst=clock().isoformat(), raw_files_retained=False)
        summary['collected_at_kst'] = clock().isoformat()
        summary['api_total_count'] = len(frame)
        summary['first_date'], summary['last_date'] = con.execute('SELECT MIN(day),MAX(day) FROM records').fetchone()
        summary['rows_by_date'] = dict(con.execute('SELECT day,COUNT(*) FROM records GROUP BY day'))
        summary['branches'] = {code: {'name': name, 'rows': count} for code, name, count in
                               con.execute('SELECT branch_id,branch,COUNT(*) FROM records GROUP BY branch_id,branch')}
        summary['branch_count'] = len(summary['branches'])
        summary['production_items'] = dict(con.execute('SELECT item,COUNT(*) FROM records GROUP BY item'))
        summary['excel_layout'] = {'header_row': 1, 'first_data_row': 2, 'first_column': 'A', 'gridlines': True, 'tables': False, 'decorative_formatting': False}
        summary['annual_excel_worksheet_mapping'] = {**summary.get('annual_excel_worksheet_mapping', {}), **mappings}
        result = {'fetched_rows': len(frame), 'stored_rows': total, 'years': sorted(partitions.year.unique().tolist()),
                  'rows_by_date': frame.groupby('day').size().to_dict(), 'unmapped_codes': unmapped}
        summary['last_automation'] = result
        temporary = summary_path.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        temporary.replace(summary_path)
        con.execute('DELETE FROM dirty_exports')
    return result
