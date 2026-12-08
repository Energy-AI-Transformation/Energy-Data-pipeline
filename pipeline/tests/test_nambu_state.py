from datetime import date, datetime
from importlib import import_module
from pathlib import Path

import pandas as pd


def collection_start(last_dt, hours, today):
    return import_module("pipeline.fetch_data.pv.nambu_state").collection_start(
        last_dt, hours, today
    )


def test_retries_incomplete_latest_day():
    assert collection_start(
        datetime(2026, 8, 2, 23), 23, date(2026, 8, 4)
    ) == datetime(2026, 8, 2)


def test_starts_after_complete_latest_day():
    assert collection_start(
        datetime(2026, 8, 2, 23), 24, date(2026, 8, 4)
    ) == datetime(2026, 8, 3)


def test_skips_inactive_legacy_plant():
    assert collection_start(
        datetime(2023, 10, 20), 24, date(2026, 8, 4)
    ) is None


def test_new_plant_defaults_to_one_year_back():
    assert collection_start(None, 0, date(2026, 8, 4)) == datetime(2025, 8, 4)


def test_collectors_do_not_query_deleted_nambu_table():
    for path in ("pipeline/fetch_data/pv/nambu_collect.py", "pipeline/fetch_data/pv/nambu_backfill.py"):
        assert "nambu_generation" not in Path(path).read_text(encoding="utf-8")



# =========================================================
# 최근 결손일 되메우기 (earliest_start)
# =========================================================
def test_결손일이_없으면_시작일을_그대로_둔다():
    from datetime import datetime as _dt
    from pipeline.fetch_data.pv.nambu_state import earliest_start
    start = _dt(2026, 9, 1)
    assert earliest_start(start, []) == start


def test_최근_결손일이_있으면_그_날부터_다시_받는다():
    """하루치 API 실패가 영구 구멍이 되던 회귀. 가장 이른 결손일로 당겨야 한다."""
    from datetime import date as _d, datetime as _dt
    from pipeline.fetch_data.pv.nambu_state import earliest_start
    gaps = [_d(2026, 8, 30), _d(2026, 8, 22)]  # 정렬돼 있지 않아도 가장 이른 날
    assert earliest_start(_dt(2026, 9, 1), gaps) == _dt(2026, 8, 22)


def test_결손일이_시작일보다_뒤면_시작일이_이긴다():
    from datetime import date as _d, datetime as _dt
    from pipeline.fetch_data.pv.nambu_state import earliest_start
    assert earliest_start(_dt(2026, 8, 1), [_d(2026, 8, 20)]) == _dt(2026, 8, 1)


class StateEngine:
    """실제 상태 함수의 SELECT 경계를 가로채 운영 DB 접근을 차단한다."""

    def __init__(self):
        self.queries = []
        self.targets = [{"plant_id": pid, "gencd": str(pid), "hogi": 1,
                         "plant_name": f"태양광{pid}", "last_dt": datetime(2026, 8, 31, 23)}
                        for pid in range(1, 19)]
        self.hours = {(pid, day.date()): 24 for pid in range(1, 19)
                      for day in pd.date_range("2026-08-18", "2026-08-31")}
        self.hours[3, date(2026, 8, 28)] = 23
        del self.hours[4, date(2026, 8, 30)]

    def connect(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execute(self, sql, params=None):
        self.queries.append((str(sql), params))
        return self

    def scalar(self):
        params = self.queries[-1][1]
        return self.hours.get((params["plant_id"], params["day_start"].date()), 0)

    def mappings(self):
        return self

    def all(self):
        return self.targets

    def __iter__(self):
        params = self.queries[-1][1]
        return iter({"plant_id": pid, "day": day, "hours": hours}
                    for (pid, day), hours in self.hours.items()
                    if pid in params.get("plant_ids", [params.get("plant_id")])
                    and params["start_dt"].date() <= day < params["end_dt"].date())


def test_18개소_상태조회_시작일_고정(monkeypatch):
    from pipeline.fetch_data.pv import nambu_collect

    engine = StateEngine()
    monkeypatch.setattr(nambu_collect, "now_kst", lambda: datetime(2026, 9, 1))
    monkeypatch.setattr(nambu_collect, "HEAL_DAYS", 14)
    targets = nambu_collect.get_active_targets(engine)
    assert [(t["plant_id"], t["start_dt"]) for t in targets] == [
        (3, datetime(2026, 8, 28)), (4, datetime(2026, 8, 30)),
    ]
    print(f"남부 18개소 상태 SELECT 수: {len(engine.queries)}")
    assert len(engine.queries) == 2
