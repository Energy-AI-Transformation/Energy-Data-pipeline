import asyncio
from unittest.mock import AsyncMock

import pytest

from pipeline.prefect_flows import db1_sync as sync


def test_sync_covers_all_migrated_tables_once():
    assert sync.REALTIME.keys().isdisjoint(sync.DAILY)
    assert sync.REALTIME.keys() | sync.DAILY.keys() == sync.SERIES.keys()
    assert {db for db, _ in sync.SOURCES.values()} == {sync.PV, sync.DEMAND}
    assert all("FROM research." in sync.SOURCES[name][1] for name in (
        "weather_aws_1d", "jeju_demand_1h", "jeju_generation_mix_1h"
    ))


def test_sync_deployments_isolate_credentials(monkeypatch):
    build = AsyncMock()
    monkeypatch.setattr(sync.Deployment, "build_from_flow", build)
    asyncio.run(sync.deploy("image:sync", "/private/sync.json"))
    assert build.await_count == 2
    for call in build.await_args_list:
        config = call.kwargs
        job = config["job_variables"]
        assert job["volumes"] == ["/private/sync.json:/run/secrets/db1-sync.json:ro"]
        assert set(job["env"]) == {"PREFECT_API_URL", "TZ"}
        assert job["image_pull_policy"] == "Never"
        assert config["schedules"][0].timezone == "Asia/Seoul"
        assert config["parameters"]["daily"] == (config["name"] == "db1-sync-daily")


def test_sync_refuses_an_unexpected_database(monkeypatch, tmp_path):
    from unittest.mock import MagicMock
    from contextlib import nullcontext

    secret = tmp_path / "test.json"
    secret.write_text('{"writer": "test"}')
    monkeypatch.setattr(sync, "SECRET", str(secret))
    conn = MagicMock()
    cur = MagicMock()
    cur.fetchone.return_value = ("pv", "pv", True)
    conn.cursor.return_value = nullcontext(cur)
    monkeypatch.setattr(sync.psycopg2, "connect", lambda *args, **kwargs: conn)
    with pytest.raises(RuntimeError, match="Wrong DB1"):
        sync.sync_db1.fn()
    conn.close.assert_called_once()
