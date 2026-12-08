"""적재 결과를 고정하고 불필요한 전체 조회·파일 재읽기를 검출한다."""

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pandas as pd
import polars as pl
import pytest

from pipeline.fetch_data.common import db_base, generation_core as core
from pipeline.fetch_data.gen import load_gen
from pipeline.fetch_data.oil import oil_hourly as oil
from pipeline.fetch_data.smp import _common as smp


def test_load_category_preserves_records_and_rejects_unknown(tmp_path):
    frame = pd.DataFrame({
        "timestamp": ["2026-01-01", "2026-01-02", "invalid"],
        "plant_name": [" 발전소 ", "발전소", "미등록"],
        "generation": ["12.5", None, "3"],
    })
    frame.to_parquet(tmp_path / "wind_long.parquet")
    engine = MagicMock()
    conn = engine.begin.return_value.__enter__.return_value
    conn.execute.return_value.fetchall.return_value = [("발전소", 7)]
    conn.execute.return_value.scalar.return_value = 10
    conn.execute.return_value.rowcount = 2
    assert load_gen.load_category(engine, "wind", tmp_path) == 2
    inserts = [c for c in conn.execute.call_args_list if "INSERT" in str(c.args[0])]
    assert len(inserts) == 1
    assert inserts[0].args[1] == [
        {"ts": pd.Timestamp("2026-01-01"), "pid": 7, "kwh": 12.5, "src": "api"},
        {"ts": pd.Timestamp("2026-01-02"), "pid": 7, "kwh": None, "src": "api"},
    ]
    assert "source =" not in str(inserts[0].args[0]).split("DO UPDATE")[1]
    conn.execute.reset_mock()
    frame.loc[0, "plant_name"] = "미등록"
    frame.to_parquet(tmp_path / "wind_long.parquet")
    with pytest.raises(RuntimeError, match="plants 에 없는 설비"):
        load_gen.load_category(engine, "wind", tmp_path)
    assert len(conn.execute.call_args_list) == 1


def test_load_category_does_not_count_generation(tmp_path):
    pd.DataFrame({"timestamp": ["2026-01-01"], "plant_name": ["발전소"],
                  "generation": [1.0]}).to_parquet(tmp_path / "wind_long.parquet")
    engine = MagicMock()
    conn = engine.begin.return_value.__enter__.return_value
    conn.execute.return_value.fetchall.return_value = [("발전소", 7)]
    conn.execute.return_value.scalar.return_value = 1
    conn.execute.return_value.rowcount = 1
    assert load_gen.load_category(engine, "wind", tmp_path) == 1
    assert not any("count(*)" in str(c.args[0]) for c in conn.execute.call_args_list)


@pytest.mark.parametrize("function,record", [
    (smp.upsert_hourly, {"timestamp": datetime(2026, 1, 1), "region": "jeju", "price": 12.5}),
    (smp.upsert_weighted_avg, {"period_type": "daily", "period": "2026-01-01",
                               "region": "jeju", "weighted_avg": 12.5}),
    (smp.upsert_realtime_jeju, {"timestamp": datetime(2026, 1, 1), "region": "jeju",
                                "price": 12.5, "is_confirmed": False}),
])
def test_smp_preserves_upsert_records_without_mirror(function, record, monkeypatch):
    engine = MagicMock()
    read = MagicMock(return_value=pd.DataFrame())
    monkeypatch.setattr(smp.pd, "read_sql", read)
    frame = pd.DataFrame([record])
    assert function(frame, engine=engine) == 1
    call = engine.begin.return_value.__enter__.return_value.execute.call_args
    expected = dict(record)
    if function is smp.upsert_weighted_avg:
        expected["price_type"] = "smp"
    assert call.args[1] == [expected]
    assert "ON CONFLICT" in str(call.args[0])
    read.assert_not_called()


def test_generation_core_reuses_default_engine(monkeypatch):
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value.execute.return_value.scalar.return_value = None
    conn = engine.begin.return_value.__enter__.return_value
    conn.execute.return_value.fetchall.return_value = [
        SimpleNamespace(plant_name="발전소", unit_no="1", plant_id=7)]
    factory = MagicMock(return_value=engine)
    monkeypatch.setattr(db_base, "_engine", None)
    monkeypatch.setattr(db_base, "create_engine", factory)
    monkeypatch.setattr(db_base, "resolve_db_url", lambda: "sqlite://")
    for _ in range(2):
        assert core.latest_generation_date(operator="namdong", fuel_type="wind") is None
    assert core.upsert_generation(pd.DataFrame({"timestamp": [datetime(2026, 1, 1)],
        "plant_name": ["발전소"], "generation": [12.5]}),
        operator="namdong", fuel_type="wind") == 1
    assert factory.call_count == 1


def test_generation_core_preserves_explicit_url_and_engine(monkeypatch):
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value.execute.return_value.scalar.return_value = None
    factory = MagicMock(return_value=engine)
    monkeypatch.setattr(db_base, "create_engine", factory)
    core.latest_generation_date(operator="namdong", fuel_type="wind", db_url="sqlite://")
    factory.assert_called_once_with("sqlite://", echo=False)
    factory.reset_mock()
    core.latest_generation_date(operator="namdong", fuel_type="wind", engine=engine)
    factory.assert_not_called()


def test_oil_run_reads_existing_once(tmp_path, monkeypatch):
    existing = pl.DataFrame({"t": [1000], "wti_c": [80.0]})
    existing.write_csv(tmp_path / oil.CUMULATIVE_FILE)
    read = MagicMock(wraps=oil.load_existing)
    monkeypatch.setattr(oil, "load_existing", read)

    async def collect(*args):
        return pl.DataFrame({"t": [1000, 2000], "wti_c": [81.0, 82.0]})

    monkeypatch.setattr(oil, "collect_all_coins", collect)
    assert asyncio.run(oil.run_once(tmp_path)) == 2
    assert read.call_count == 1
    assert pl.read_csv(tmp_path / oil.CUMULATIVE_FILE)["wti_c"].to_list() == [82.0, 81.0]


@pytest.mark.parametrize("failure", ["write", "replace"])
def test_oil_failed_save_keeps_previous_csv(tmp_path, monkeypatch, failure):
    path = tmp_path / oil.CUMULATIVE_FILE
    path.write_text("t,wti_c\n1,80.0\n")
    previous = path.read_bytes()

    def fail(*args, **kwargs):
        if failure == "write":
            args[1].write_text("partial")
        raise OSError("저장 실패")

    if failure == "write":
        monkeypatch.setattr(pl.DataFrame, "write_csv", fail)
    else:
        monkeypatch.setattr(oil.os, "replace", fail)
    with pytest.raises(OSError, match="저장 실패"):
        oil.merge_and_save(pl.DataFrame({"t": [2], "wti_c": [81.0]}),
                           pl.DataFrame(schema={"t": pl.Int64}), tmp_path)
    assert path.read_bytes() == previous
    assert list(tmp_path.iterdir()) == [path]


def test_oil_replaces_complete_readable_csv(tmp_path, monkeypatch):
    path = tmp_path / oil.CUMULATIVE_FILE
    path.write_text("t,wti_c\n1,80.0\n")
    previous = path.read_bytes()
    replace = oil.os.replace

    def check_replace(source, destination):
        assert destination == path
        assert source.parent == path.parent
        assert path.read_bytes() == previous
        assert source.read_bytes() == b"t,wti_c\n2,81.0\n"
        assert source.stat().st_mode & 0o777 == 0o644
        replace(source, destination)

    monkeypatch.setattr(oil.os, "replace", check_replace)
    assert oil.merge_and_save(pl.DataFrame({"t": [2], "wti_c": [81.0]}),
                              pl.DataFrame(schema={"t": pl.Int64}), tmp_path) == path
    assert path.read_bytes() == b"t,wti_c\n2,81.0\n"
    assert list(tmp_path.iterdir()) == [path]
