import asyncio
import threading

from energy_mcp import hints, server
from energy_mcp.weather import ForecastRequest


def tool_names(mcp):
    return {tool.name for tool in asyncio.run(mcp.list_tools())}


def tools_by_name(mcp):
    return {tool.name: tool for tool in asyncio.run(mcp.list_tools())}


def resource_uris(mcp):
    return {str(resource.uri) for resource in asyncio.run(mcp.list_resources())}


def test_server_exposes_run_sql_weather_collection_and_schema_resource():
    assert tool_names(server.mcp) == {
        "run_sql", "describe_data", "collect_forecast", "forecast_collection_status"
    }
    assert resource_uris(server.mcp) == {server.RESOURCE_URI}


def test_instructions_give_a_data_map_and_do_not_demand_approval():
    assert server.mcp.settings.stateless_http is True
    text = server.mcp.instructions
    # 데이터 지도: 사용자가 보는 모든 mcp 뷰가 한 번은 나와야 "무슨 데이터가 있어?" 에 답한다.
    for view in hints.KNOWN_VIEWS.split("(")[0].replace("mcp.", "").split(","):
        view = view.strip()
        if view:
            assert view in text, view
    assert "되묻거나 허락받지 말고 바로" in text
    assert "승인" not in text


def test_run_sql_guide_matches_the_database():
    description = tools_by_name(server.mcp)["run_sql"].description

    assert "oil_hourly" in description
    assert "demand_weather_1h" not in description  # 존재하지 않는 뷰
    assert "2021-01~2023-12" in description  # heat_demand 의 실제 범위
    assert "91기" not in server.KNOWN_PITFALLS_MD
    assert "96기" not in server.KNOWN_PITFALLS_MD
    for private in ("kepco_grid", "oil_hourly_raw"):
        assert private not in description + server.INSTRUCTIONS + hints.KNOWN_VIEWS


def test_run_sql_explains_forecast_sigungu_discovery():
    description = tools_by_name(server.mcp)["run_sql"].description

    assert "forecast_regions" in description
    assert "시군구를 `dong` 인자로 넣지 마라" in description
    assert "데이터 존재 여부" in description
    assert "전체 읍면동인지 특정 읍면동인지" in description


DOCS = str(__import__("pathlib").Path(__file__).resolve().parents[3] / "docs" / "gitbook")


def test_describe_data_serves_the_catalog_page_and_live_ranges(monkeypatch):
    monkeypatch.setenv(server.DOCS_DIR_ENV, DOCS)
    monkeypatch.setattr(server, "_view_range", lambda view: [{"first": "A", "last": "B"}])

    result = asyncio.run(server.describe_data("heat_demand"))  # 뷰 이름으로 물어도 주제로 연결된다

    assert result["topic"] == "heat-demand"
    assert "열수요" in result["document"]
    assert "{%" not in result["document"]  # GitBook 전용 지시문은 걷어낸다
    assert result["live_ranges"]["heat_demand"] == [{"first": "A", "last": "B"}]


def test_describe_data_gis_page_says_which_sources_cannot_be_queried(monkeypatch):
    monkeypatch.setenv(server.DOCS_DIR_ENV, DOCS)

    result = asyncio.run(server.describe_data("gis"))

    assert result["topic"] == "gis"
    assert "조회할 수 없" in result["document"] and "토지피복도" in result["document"]
    assert result["live_ranges"] == {}  # 정적 자료라 기간 실측 대상이 없다


def test_describe_data_overview_covers_every_ranged_view_and_unknown_topic_lists_topics(monkeypatch):
    monkeypatch.setenv(server.DOCS_DIR_ENV, DOCS)
    monkeypatch.setattr(server, "_view_range", lambda view: [])

    assert set(asyncio.run(server.describe_data())["live_ranges"]) == set(server.RANGE_SPECS)
    bad = asyncio.run(server.describe_data("없는주제"))
    assert "error" in bad and "smp" in bad["topics"]
    assert list(bad["categories"]) == ["GIS", "기상", "전력데이터", "열수요", "기타"]


def test_every_topic_points_at_an_existing_catalog_page():
    import os
    for doc, views in server.DATA_TOPICS.values():
        assert os.path.exists(os.path.join(DOCS, doc)), doc
        assert set(views) <= set(server.RANGE_SPECS)


def test_categories_mirror_the_catalog_tree_and_each_category_page_links_its_children():
    import os
    assert list(server.CATALOG_TREE) == ["GIS", "기상", "전력데이터", "열수요", "기타"]
    for doc, subtopics in server.DATA_CATEGORIES.values():
        text = (__import__("pathlib").Path(DOCS) / doc).read_text(encoding="utf-8")
        for sub in subtopics:
            assert sub in server.DATA_TOPICS
            # 분류 페이지가 세부 페이지를 실제로 가리켜야 문서 계층과 도구 계층이 어긋나지 않는다
            assert os.path.basename(server.DATA_TOPICS[sub][0]) in text, (doc, sub)


def test_describe_data_category_returns_intro_subtopics_and_all_their_ranges(monkeypatch):
    monkeypatch.setenv(server.DOCS_DIR_ENV, DOCS)
    monkeypatch.setattr(server, "_view_range", lambda view: [{"first": "A", "last": "B"}])

    result = asyncio.run(server.describe_data("기상"))

    assert result["topic"] == "기상"
    assert result["document"].startswith("# 2. 기상")
    # 분류만 물어도 목록이 아니라 내용이 있어야 한다: 뷰 이름·기간·핵심 주의점
    assert "mcp.weather_asos" in result["document"] and "UTC" in result["document"]
    assert "2019-01-01" in result["document"]
    assert result["subtopics"] == ["weather", "forecast", "forecast-collect"]
    assert set(result["live_ranges"]) == {"weather_asos", "aws_obs_daily"}
    assert result["categories"]["전력데이터"] == ["generation", "smp", "demand"]
    assert asyncio.run(server.describe_data("GIS"))["topic"] == "gis"  # 대소문자를 가리지 않는다
    assert "subtopics" not in asyncio.run(server.describe_data("oil"))  # 세부 주제에는 하위 목록이 없다


def test_view_range_caches_success_and_does_not_cache_failure(monkeypatch):
    server._range_cache.clear()
    calls = []

    class Cur:
        description = [("first",), ("last",)]
        def execute(self, sql): calls.append(sql)
        def fetchall(self): return [("2021", "2023")]

    class Ctx:
        def __enter__(self): return Cur()
        def __exit__(self, *a): return False

    monkeypatch.setattr(server, "_require_dsn", lambda: "dsn")
    monkeypatch.setattr(server, "_readonly_cursor", lambda dsn, t: Ctx())
    assert server._view_range("heat_demand") == [{"first": "2021", "last": "2023"}]
    server._view_range("heat_demand")
    assert len(calls) == 1  # 두 번째는 캐시

    def boom(dsn, t): raise RuntimeError("DB 연결 실패")
    monkeypatch.setattr(server, "_readonly_cursor", boom)
    assert "error" in server._view_range("oil_hourly")
    assert "oil_hourly" not in server._range_cache
    server._range_cache.clear()


def test_tools_run_blocking_io_off_the_event_loop(monkeypatch):
    # DB·NAS·Mongo 호출이 이벤트 루프를 막으면 한 사람의 긴 조회 동안 다른 사람의 요청이 모두 멈춘다.
    threads = []

    def record(*args):
        threads.append(threading.get_ident())
        return {}

    monkeypatch.setattr(server, "_execute", record)
    monkeypatch.setattr(server, "_describe_data", record)
    monkeypatch.setattr(server, "_collect_forecast", record)
    monkeypatch.setattr(server.weather, "collection_status", record)
    forecast = ForecastRequest(forecast_type="단기예보", sido="서울특별시", sigungu="중구", dong="필동",
                               element="1시간기온", from_ym="202301", to_ym="202301").model_dump()

    async def call_every_tool():
        await server.mcp.call_tool("run_sql", {"query": "SELECT 1"})
        await server.mcp.call_tool("describe_data", {})
        await server.mcp.call_tool("collect_forecast", {"forecast": forecast})
        await server.mcp.call_tool("forecast_collection_status", {"job_id": "f" * 32})
        return threading.get_ident()

    loop_thread = asyncio.run(call_every_tool())

    assert len(threads) == 4
    assert loop_thread not in threads
