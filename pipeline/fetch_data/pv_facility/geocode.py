"""coord=geocode 인 설비에 카카오 주소검색으로 좌표를 붙인다. 주소 정제·API 호출은 Energy-hub preprocess.py 를 그대로 쓴다.

- 지번 → 도로명 순으로 시도, 정제한 주소 문자열 단위로 캐시(data/pv_facility/geocode_cache.csv)에 쌓아 다시 부르지 않는다.
- 카카오 일일 한도(약 10만 건)에 걸리면(HTTP 429/한도 오류) 멈춘다 → 다음 날 다시 실행하면 캐시 덕에 이어서 한다.
- Energy-hub 때 만든 캐시(geocode_cache_kakao_raw.csv)가 있으면 처음에 한 번 읽어 들인다(--seed).
키: 환경변수 KAKAO_REST_API_KEY (.env)

실행: uv run python -m pipeline.fetch_data.pv_facility.geocode [--date 20261201] [--limit N] [--seed <energy-hub cache csv>]
결과: data/pv_facility/normalized/<date>/facilities_geocoded.csv (lat·lon·coord 갱신)
"""
import argparse
import csv
import importlib.util
import os
import time
from datetime import datetime
from pathlib import Path

ROOT = Path("data/pv_facility")
CACHE = ROOT / "geocode_cache.csv"
_spec = importlib.util.spec_from_file_location(
    "hub_pre", Path(__file__).parent / "_from_energy_hub/source_code/src/preprocessing/preprocess.py")
hub = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hub)


def load_cache(seed: Path | None) -> dict[str, dict]:
    cache = {}
    for p in ([seed] if seed else []) + [CACHE]:
        if p and p.exists():
            for r in csv.DictReader(p.open(encoding="utf-8-sig")):
                cache[r["geo_addr"]] = r
    return cache


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="20261201")
    ap.add_argument("--limit", type=int, default=0, help="이번 실행의 API 호출 상한 (0=무제한)")
    ap.add_argument("--seed", type=Path, default=None)
    a = ap.parse_args()
    key = os.environ.get("KAKAO_REST_API_KEY", "").strip()
    if not key:
        raise SystemExit("KAKAO_REST_API_KEY 가 없습니다 (.env 에 넣어 주세요)")
    d = ROOT / "normalized" / a.date
    rows = list(csv.DictReader((d / "facilities_dedup.csv").open(encoding="utf-8-sig")))
    cache = load_cache(a.seed)
    new_cache = CACHE.open("a", newline="", encoding="utf-8-sig")
    cw = csv.DictWriter(new_cache, fieldnames=["geo_addr", "lon", "lat", "status", "updated_at"])
    if CACHE.stat().st_size == 0:
        cw.writeheader()

    calls = hit = ok = 0
    stopped = ""
    for r in rows:
        if r["coord"] != "geocode":
            continue
        for raw in (r["소재지지번주소"], r["소재지도로명주소"]):
            if not raw:
                continue
            q = hub.clean_addr_for_geocode(raw)
            c = cache.get(q)
            if c is None:
                if a.limit and calls >= a.limit:
                    stopped = f"--limit {a.limit} 도달"
                    break
                res = hub.kakao_geocode(q, key)
                calls += 1
                if res and res.get("error"):
                    if res["error"] != "http_400":  # 한도·네트워크 오류: 캐시에 안 남기고 멈춘다
                        stopped = res["error"]
                        break
                    c = {"geo_addr": q, "lon": "", "lat": "", "status": "http_400"}
                elif res:
                    c = {"geo_addr": q, "lon": res["lon"], "lat": res["lat"], "status": "ok"}
                else:
                    c = {"geo_addr": q, "lon": "", "lat": "", "status": "no_result"}
                c["updated_at"] = datetime.now().isoformat(timespec="seconds")
                cache[q] = c
                cw.writerow(c)
                time.sleep(0.03)
            else:
                hit += 1
            if c["status"] == "ok":
                r["위도"], r["경도"], r["coord"] = c["lat"], c["lon"], "kakao"
                ok += 1
                break
        if stopped:
            break
    new_cache.close()

    for r in rows:
        if r["coord"] == "geocode" and stopped == "":
            r["coord"] = "failed"  # 지번·도로명 모두 실패
    with (d / "facilities_geocoded.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    from collections import Counter
    print(f"API 호출 {calls:,} · 캐시 적중 {hit:,} · 성공 {ok:,} · 멈춤: {stopped or '없음(전부 처리)'}")
    print(f"좌표 상태 {dict(Counter(r['coord'] for r in rows))}")


if __name__ == "__main__":
    main()
