"""KDH SafetyData API client and source-code validation (PR #14)."""
import json
import ssl
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

import pandas as pd

ENDPOINT = 'https://www.safetydata.go.kr/V2/api/DSSP-IF-20392'
RAW = ['BROF_ID', 'HT_SPLY_FCLT_ID', 'HTSCE_FCLT_ID', 'PRDCTN_ARTCL_CD',
       'PRFMNC_DT', 'PRFMNC_HR', 'HT_PRDCTN_AMNT', 'CRT_DT', 'MDFCN_DT']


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



def decode(rows):
    """Preserve all source IDs, dates, hours and exact numeric amounts."""
    book = json.loads(Path(__file__).with_name('codebook.json').read_text())
    data = pd.DataFrame(rows)
    if data.empty or not set(RAW).issubset(data.columns) or data[RAW].isna().any().any():
        raise ValueError('KDH 필수 원천 자료 누락')
    data = data[RAW].astype(str)
    if (data == '').any().any():
        raise ValueError('KDH 빈 필수 값')
    if not data.PRFMNC_DT.str.fullmatch(r'\d{8}').all():
        raise ValueError('KDH 실적일자 형식 오류')
    dates = pd.to_datetime(data.PRFMNC_DT, format='%Y%m%d', errors='raise').dt.date
    hours = pd.to_numeric(data.PRFMNC_HR, errors='raise')
    if not (hours.between(1, 24) & hours.eq(hours.astype(int))).all():
        raise ValueError('KDH 원천 시간 코드 범위 오류')
    dates_format = '%Y/%m/%d %H:%M:%S.%f'
    pd.to_datetime(data.CRT_DT, format=dates_format, errors='raise')
    revisions = pd.to_datetime(data.MDFCN_DT, format=dates_format, errors='raise').astype('datetime64[ns]').astype('int64')
    branches, facilities, records = {}, {}, {}
    for raw, day, hour, revision in zip(data.itertuples(index=False, name=None), dates, hours, revisions):
        branch, supply, facility, item, _, _, amount, created, modified = raw
        # Keep unmatched identifiers verbatim so a later codebook can name them.
        branches[branch] = book['BROF_ID'].get(branch, f'미등록 코드({branch})')
        key = (branch, supply, facility)
        facilities[key] = (book['HT_SPLY_FCLT_ID'].get(supply, f'미등록 코드({supply})'),
                           book['HTSCE_FCLT_ID'].get(facility, f'미등록 코드({facility})'))
        try:
            value = Decimal(amount)
        except InvalidOperation as exc:
            raise ValueError('KDH 생산량 형식 오류') from exc
        if not value.is_finite():
            raise ValueError('KDH 생산량이 유한하지 않음')
        record_key = (*key, item, day, int(hour))
        if record_key in records:
            raise ValueError(f'KDH 원천 실적 키 중복: {record_key}')
        records[record_key] = (value, created, modified, int(revision))
    return branches, facilities, records
