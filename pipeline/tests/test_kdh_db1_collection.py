from datetime import date
from decimal import Decimal
import json

import pytest

from pipeline.fetch_data.heat.collector import decode, fetch_pages


def record(facility='00000078', hour='24', amount='-1.25', modified='2026/12/15 01:00:00.123456789'):
    return dict(BROF_ID='308', HT_SPLY_FCLT_ID='722', HTSCE_FCLT_ID=facility,
                PRDCTN_ARTCL_CD='001', PRFMNC_DT='20261214', PRFMNC_HR=hour,
                HT_PRDCTN_AMNT=amount, CRT_DT='2026/12/15 01:00:00.000', MDFCN_DT=modified)


def test_same_name_facility_codes_remain_distinct():
    branches, facilities, records = decode([record(), record('00000085', amount='0')])
    assert branches == {'308': '파주'}
    assert len(facilities) == 2
    assert facilities['308', '722', '00000078'][1] == facilities['308', '722', '00000085'][1] == 'GT#1'
    assert records['308', '722', '00000078', '001', date(2026, 12, 14), 24][0] == Decimal('-1.25')
    assert records['308', '722', '00000085', '001', date(2026, 12, 14), 24][0] == 0
    old = records['308', '722', '00000078', '001', date(2026, 12, 14), 24][3]
    new = next(iter(decode([record(modified='2026/12/15 01:00:00.123456790')])[2].values()))[3]
    assert new - old == 1


def test_invalid_source_values_and_duplicate_key():
    for rows in ([record(hour='0')], [record(amount='NaN')], [record(), record()]):
        with pytest.raises(ValueError):
            decode(rows)


def test_api_pagination_preserves_codes_and_rows():
    data = [record(facility=str(i).zfill(8)) for i in range(1001)]
    class Response:
        def __init__(self, body):
            self.body = body
        def __enter__(self):
            return self
        def __exit__(self, *_):
            pass
        def read(self):
            return json.dumps({'header': {'resultCode': '00'}, 'totalCount': len(data), 'body': self.body}).encode()
    def opener(url, **kwargs):
        return Response(data[:1000] if 'pageNo=1&' in url else data[1000:])
    assert fetch_pages('test-key', opener=opener) == data


def test_distinct_production_items_have_distinct_keys():
    _, _, records = decode([record(), record() | {'PRDCTN_ARTCL_CD': '003'}])
    assert len(records) == 2
    assert {key[3] for key in records} == {'001', '003'}


def test_empty_api_response_is_rejected():
    import io
    body = json.dumps({'header': {'resultCode': '00'}, 'totalCount': 0, 'body': []})
    with pytest.raises(ValueError, match='0행'):
        fetch_pages('test-key', opener=lambda *_args, **_kwargs: io.BytesIO(body.encode()))


def test_snapshot_acknowledged_only_after_db_commit(tmp_path, monkeypatch):
    import gzip
    from pipeline.fetch_data.heat import pipeline

    class Connection:
        fail_commit = True
        def __enter__(self):
            return self
        def __exit__(self, *_):
            if self.fail_commit:
                raise RuntimeError('commit failed')
        def cursor(self):
            return Cursor()
    class Cursor:
        def __enter__(self):
            return self
        def __exit__(self, *_):
            pass

    monkeypatch.setattr(pipeline, 'ROOT', tmp_path)
    monkeypatch.setattr(pipeline, 'store', lambda *_: 1)
    pending = tmp_path / 'pending'
    pending.mkdir()
    path = pending / '20261221T130000000000.json.gz'
    with gzip.open(path, 'wt', encoding='utf-8') as f:
        json.dump({'source': 'DSSP-IF-20392', 'rows': [record()]}, f)
    conn = Connection()
    with pytest.raises(RuntimeError, match='commit failed'):
        pipeline.sync_snapshot(conn, path)
    assert path.exists()
    conn.fail_commit = False
    assert pipeline.sync_snapshot(conn, path) == 1
    assert not path.exists()
    assert (tmp_path / 'raw/2026/12' / path.name).exists()
