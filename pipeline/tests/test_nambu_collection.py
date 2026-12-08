"""남부 수집의 적재 경계와 요청 수를 DB/네트워크 없이 고정한다."""

import asyncio
from datetime import date, datetime
from unittest.mock import AsyncMock

import aiohttp
import pandas as pd
import pytest

from pipeline.fetch_data.pv import nambu_collect as collect


class Response:
    def __init__(self, status=200, body="<response><body/></response>"):
        self.status = status
        self.body = body
        self.headers = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def text(self):
        return self.body


class Session:
    def __init__(self, responses=None):
        self.calls = []
        self.responses = iter(responses) if responses is not None else None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    def get(self, url, *, params, timeout):
        self.calls.append(params.copy())
        if self.responses is not None:
            response = next(self.responses)
            if isinstance(response, Exception):
                raise response
            return response
        # 실제 API처럼 최신 날짜부터 반복 <items> 태그로 응답한다.
        rows = []
        for day in reversed(pd.date_range(params["strSdate"], params["strEdate"])):
            fields = {
                "ymd": day.strftime("%Y-%m-%d"), "gencd": "997D", "hogi": "1",
                "ipptnm": "API 이름", "qvodgen": "99", "qvodavg": "4",
                "qvodmax": "8", "qvodmin": "0",
                **{f"qhorgen{h:02}": str(h) for h in range(1, 25)},
                "qhorgen01": "11.5", "qhorgen02": "", "qhorgen03": "잘못된 값",
            }
            rows.append("<items>" + "".join(f"<{k}>{v}</{k}>" for k, v in fields.items()) + "</items>")
        return Response(body="<response><body>" + "".join(rows) + "</body></response>")


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(collect, "_get_api_key", lambda: "test-key")
    monkeypatch.setattr(collect, "now_kst", lambda: datetime(2026, 9, 1))
    monkeypatch.setattr(collect.asyncio, "sleep", AsyncMock())


def test_일일수집_적재직전_dataframe_고정(monkeypatch, offline):
    session = Session()
    monkeypatch.setattr(collect.aiohttp, "ClientSession", lambda: session)
    saved = []
    monkeypatch.setattr(collect, "upsert_generation", lambda df, **kw: saved.append(df.copy()))
    targets = [{"plant_id": 3, "plant_name": "등록된 발전소명", "gencd": "997D",
                "hogi": 1, "start_dt": datetime(2026, 8, 1)}]

    asyncio.run(collect.collect_and_save(object(), targets))

    # plant_code는 generation_core가 읽지 않는 컬럼이다. 실제 적재 입력을 비교한다.
    actual = pd.concat(saved).drop(columns="plant_code", errors="ignore").sort_values("timestamp").reset_index(drop=True)
    expected = pd.DataFrame({
        "timestamp": pd.date_range("2026-08-01", periods=744, freq="h"),
        "plant_name": "등록된 발전소명",
        "unit_no": pd.array([1] * 744, dtype="Int64"),
        "generation": ([11.5, 0.0, 0.0] + list(map(float, range(4, 25)))) * 31,
    })
    pd.testing.assert_frame_equal(actual, expected)
    print(f"남부 31일 요청 수: {len(session.calls)}, 적재 입력: {len(actual)}행")
    assert len(session.calls) == 1


@pytest.mark.parametrize("failure", [Response(429), Response(503), aiohttp.ClientConnectionError("연결 종료"), asyncio.TimeoutError()])
def test_일시오류는_재시도한다(offline, failure):
    session = Session([failure, Response(body="<response><items><ymd>2026-08-01</ymd></items></response>")])
    rows = asyncio.run(collect.fetch_api_data(session, "20260801", "997D", 1))
    assert rows == [{"ymd": "2026-08-01"}]
    assert len(session.calls) == 2


def test_재시도_소진은_실패를_전달한다(offline):
    session = Session([Response(503)] * 3)
    with pytest.raises(RuntimeError, match="503"):
        asyncio.run(collect.fetch_api_data(session, "20260801", "997D", 1))
    assert len(session.calls) == 3


def test_영구오류는_재시도하지_않는다(offline):
    session = Session([Response(403)])
    with pytest.raises(RuntimeError, match="403"):
        asyncio.run(collect.fetch_api_data(session, "20260801", "997D", 1))
    assert len(session.calls) == 1


@pytest.mark.parametrize("body", [
    "<response><resultCode>30</resultCode></response>",
    "<OpenAPI_ServiceResponse><cmmMsgHeader><returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>",
    "깨진 XML",
])
def test_HTTP200_오류본문은_빈_자료로_삼키지_않는다(offline, body):
    session = Session([Response(body=body)])
    with pytest.raises(RuntimeError):
        asyncio.run(collect.fetch_api_data(session, "20260801", "997D", 1))
    assert len(session.calls) == 1


def test_실제_정상코드_800은_자료를_돌려준다(offline):
    # 2026-12-08 실 API 확인: 자료 있음·없음 모두 resultCode 800 NORMAL_SERVICE.
    body = ("<response><header><resultCode>800</resultCode><resultMsg>NORMAL_SERVICE.</resultMsg></header>"
            "<body><items><ymd>2026-11-02</ymd><qhorgen01>1</qhorgen01></items>"
            "<items><ymd>2026-11-01</ymd><qhorgen01>2</qhorgen01></items></body></response>")
    rows = asyncio.run(collect.fetch_api_data(Session([Response(body=body)]), "20261101", "997D", 1, "20261102"))
    assert [r["ymd"] for r in rows] == ["2026-11-02", "2026-11-01"]


def test_원천_공백은_정상_빈_결과다(offline):
    session = Session([Response(body="<response><resultCode>03</resultCode><body><items/></body></response>")])
    assert asyncio.run(collect.fetch_api_data(session, "20260801", "997D", 1)) == []
    assert len(session.calls) == 1


def test_인코딩키와_RetryAfter를_처리한다(monkeypatch, offline):
    monkeypatch.setattr(collect, "_get_api_key", lambda: "test%2Bkey%2F%3D")
    limited = Response(429)
    limited.headers["Retry-After"] = "4"
    session = Session([limited, Response()])
    assert asyncio.run(collect.fetch_api_data(session, "20260801", "997D", 1)) == []
    assert session.calls[0]["serviceKey"] == "test+key/="
    collect.asyncio.sleep.assert_awaited_once_with(4)


def test_윤년_월경계를_나눠_모든_날짜를_적재한다(monkeypatch, offline):
    session = Session()
    monkeypatch.setattr(collect.aiohttp, "ClientSession", lambda: session)
    saved = []
    monkeypatch.setattr(collect, "upsert_generation", lambda df, **kw: saved.append(df.copy()))
    targets = [{"plant_name": "태양광", "gencd": "997D", "hogi": 1,
                "start_dt": datetime(2024, 2, 28)}]
    assert asyncio.run(collect.collect_and_save(object(), targets, date(2024, 3, 1))) == 72
    assert [(p["strSdate"], p["strEdate"]) for p in session.calls] == [
        ("20240228", "20240229"), ("20240301", "20240301"),
    ]
    assert sorted(saved[0]["timestamp"].unique()) == list(pd.date_range("2024-02-28", periods=72, freq="h"))


def test_중간_요청이_실패하면_해당_발전소를_부분적재하지_않는다(monkeypatch, offline):
    session = Session([Response(body="<response><items><ymd>2026-07-31</ymd></items></response>")] + [Response(503)] * 3)
    monkeypatch.setattr(collect.aiohttp, "ClientSession", lambda: session)
    saved = []
    monkeypatch.setattr(collect, "upsert_generation", lambda df, **kw: saved.append(df))
    targets = [{"plant_name": "태양광", "gencd": "997D", "hogi": 1,
                "start_dt": datetime(2026, 7, 31)}]
    with pytest.raises(RuntimeError, match="503"):
        asyncio.run(collect.collect_and_save(object(), targets))
    assert saved == []


def test_백필_CLI도_공용경로로_결손만_적재한다(monkeypatch, offline):
    from pipeline.fetch_data.pv import nambu_backfill
    from pipeline.tests.test_nambu_state import StateEngine

    engine = StateEngine()
    engine.hours[3, date(2026, 8, 20)] = 1
    session = Session()
    saved = []
    monkeypatch.setattr(collect.aiohttp, "ClientSession", lambda: session)
    monkeypatch.setattr(collect, "upsert_generation", lambda df, **kw: saved.append(df.copy()))
    monkeypatch.setattr(nambu_backfill, "get_engine", lambda url: engine)
    monkeypatch.setattr(nambu_backfill, "get_nambu_api_key", lambda: "test-key")
    monkeypatch.setattr(nambu_backfill, "resolve_db_url", lambda url: "postgresql://test:secret@localhost/test")
    monkeypatch.setattr("sys.argv", ["nambu_backfill", "--start", "20260818", "--end", "20260831", "--gencd", "3", "--hogi", "1"])
    nambu_backfill.main()
    assert len(engine.queries) == 2
    assert len(session.calls) == 1
    assert len(saved[0]) == 48
    assert set(saved[0]["timestamp"].dt.date) == {date(2026, 8, 20), date(2026, 8, 28)}
    assert saved[0]["plant_name"].unique().tolist() == ["태양광3"]


def test_일일_진입점은_기존대로_적재행수를_반환한다(monkeypatch, offline):
    from pipeline.tests.test_nambu_state import StateEngine

    monkeypatch.setattr(collect, "get_engine", StateEngine)
    monkeypatch.setattr(collect.aiohttp, "ClientSession", Session)
    saved = []
    monkeypatch.setattr(collect, "upsert_generation", lambda df, **kw: saved.append(df.copy()))
    assert collect.solar_automation_flow() == 144
    assert sum(map(len, saved)) == 144


def test_잘못된_기간은_DB_접근_전에_거부한다(monkeypatch, offline):
    def unexpected_db():
        pytest.fail("잘못된 기간으로 DB에 접근함")
    monkeypatch.setattr(collect, "get_engine", unexpected_db)
    with pytest.raises(ValueError):
        collect.run(date(2026, 9, 2), date(2026, 9, 1))
    with pytest.raises(ValueError):
        collect.run(end=date(2026, 9, 1))


def test_한_발전소가_실패해도_나머지는_적재하고_끝에서_실패한다(monkeypatch, offline):
    ok = "<response><body><items><ymd>2026-08-31</ymd><qhorgen01>1</qhorgen01></items></body></response>"
    session = Session([Response(400), Response(body=ok)])
    monkeypatch.setattr(collect.aiohttp, "ClientSession", lambda: session)
    saved = []
    monkeypatch.setattr(collect, "upsert_generation", lambda df, **kw: saved.append(df["plant_name"].iloc[0]))
    targets = [{"plant_name": name, "gencd": code, "hogi": 1, "start_dt": datetime(2026, 8, 31)}
               for name, code in (("실패", "997A"), ("정상", "997B"))]
    with pytest.raises(RuntimeError, match="1개 발전소 수집 실패"):
        asyncio.run(collect.collect_and_save(object(), targets))
    assert saved == ["정상"]
