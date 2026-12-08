"""제주 10분 동기화는 월 경계와 전월 월간 백필을 빠뜨리지 않는다."""
from datetime import datetime

import pandas as pd
import pytest

from pipeline.fetch_data.jeju import load_jeju_demand_db as loader
from pipeline.prefect_flows import jeju_flow


@pytest.mark.parametrize("now", [datetime(2026, 1, 1, 0, 5), datetime(2026, 1, 1, 1, 10),
                                  datetime(2026, 1, 2, 0, 5), datetime(2026, 1, 15, 0, 5)])
def test_sync_includes_previous_month_at_boundary_and_late_backfill(monkeypatch, tmp_path, now):
    latest = pd.Timestamp(now) - pd.Timedelta(minutes=5)
    for month, timestamp in [("202512", "2025-12-31 23:55"), ("202601", latest)]:
        pd.DataFrame({"timestamp": [pd.Timestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")],
                      **{column: [1.0] for column in loader._COLS[1:]}}).to_csv(
            tmp_path / f"jeju_sukub_{month}.csv", index=False)
    monkeypatch.setattr(loader, "SUKUB_DIR", tmp_path)
    monkeypatch.setattr(jeju_flow, "get_run_logger", lambda: loader.logger)
    loaded = []

    def fake_run(months_back):
        assert months_back == 2
        frame = loader._read_sukub(months_back)
        loaded.extend(frame["ts"])
        return len(frame)

    monkeypatch.setattr(jeju_flow, "_jeju_demand_db_run", fake_run)
    assert jeju_flow.sync_jeju_supply_demand.fn() == 2
    assert pd.Timestamp("2025-12-31 23:55") in loaded
    assert latest in loaded
