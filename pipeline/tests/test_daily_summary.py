from pipeline.prefect_flows.daily_summary_flow import build_summary


def test_실패와_지연만_따로_올리고_예약은_세지_않는다():
    runs = [
        ("daily-nambu-pv-collection", "Nambu/daily-nambu-pv-collection", "COMPLETED", "Completed"),
        ("gen-mix", "Mix/gen-mix", "COMPLETED", "Completed"),
        ("gen-mix", "Mix/gen-mix", "FAILED", "Failed"),
        ("daily-komipo-collection", "K/daily-komipo-collection", "SCHEDULED", "Late"),
        ("hourly-oil-price", "Oil/hourly-oil-price", "SCHEDULED", "Scheduled"),
    ]
    text = build_summary(runs, "2026-12-09")
    assert "❌ gen-mix 1/2 (FAILED 1) → 재실행: prefect deployment run 'Mix/gen-mix'" in text
    assert "❌ daily-komipo-collection 0/1 (Late 1)" in text
    assert "✅ daily-nambu-pv-collection 1/1" in text
    assert "hourly-oil-price" not in text


def test_실패가_없으면_그렇게_적는다():
    assert "❌ 실패 없음" in build_summary([("a", "F/a", "COMPLETED", "Completed")], "2026-12-09")
