"""
recloud.energy.or.kr 전기사업허가 현황 크롤러 (비동기).

연구계획서 v6의 recloud 전기사업허가 API를 이용하여
전국 시군구 단위 허가/사업개시 현황을 수집한다.

데이터 흐름:
  1) area_code/gugun.do      -> 시도별 시군구 5자리 코드 목록
  2) main/pop_cgg_license.do -> 시군구별 허가/사업개시 현황

실행 예시:
  uv run python research/scripts/crawl_recloud_license.py
  uv run python research/scripts/crawl_recloud_license.py --sido 43
  uv run python research/scripts/crawl_recloud_license.py --output-dir research/data/exports/recloud
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote_plus

import aiohttp

BASE_URL = "https://recloud.energy.or.kr"
MAIN_PAGE = f"{BASE_URL}/rps/main/main01.do"
GUGUN_API = f"{BASE_URL}/area_code/gugun.do"
LICENSE_API = f"{BASE_URL}/main/pop_cgg_license.do"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "X-Requested-With": "XMLHttpRequest",
    "Referer": MAIN_PAGE,
    "Origin": BASE_URL,
}

SIDO_CODES: dict[str, str] = {
    "11": "서울특별시",
    "26": "부산광역시",
    "27": "대구광역시",
    "28": "인천광역시",
    "29": "광주광역시",
    "30": "대전광역시",
    "31": "울산광역시",
    "36": "세종특별자치시",
    "41": "경기도",
    "43": "충청북도",
    "44": "충청남도",
    "46": "전라남도",
    "47": "경상북도",
    "48": "경상남도",
    "50": "제주특별자치도",
    "51": "강원특별자치도",
    "52": "전북특별자치도",
}

MAX_CONCURRENCY = 5

CITY_WITH_GU: dict[str, str] = {
    "41110": "4111",  # 수원시
    "41130": "4113",  # 성남시
    "41170": "4117",  # 안양시
    "41270": "4127",  # 안산시
    "41280": "4128",  # 고양시
    "41460": "4146",  # 용인시
    "43110": "4311",  # 청주시
    "44130": "4413",  # 천안시
    "47110": "4711",  # 포항시
    "48120": "4812",  # 창원시
    "52110": "5211",  # 전주시
}

_GU_TO_CITY: dict[str, str] = {}
for city_code, prefix in CITY_WITH_GU.items():
    for suffix in range(1, 10):
        _GU_TO_CITY[prefix + str(suffix)] = city_code

CODE_REMAP: dict[str, tuple[str, str]] = {
    "47720": ("27720", "27"),  # 군위군 -> 대구 코드 보정
}


def default_output_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "data" / "exports" / "recloud"


def to_int(value: str | int | None) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(str(value).replace(",", ""))
    except ValueError:
        return None


async def fetch_gugun_codes(
    session: aiohttp.ClientSession, sido_code: str
) -> list[dict[str, str]]:
    async with session.post(GUGUN_API, data={"sido_code": sido_code}) as resp:
        resp.raise_for_status()
        text = await resp.text()

    decoded = unquote_plus(text)
    items = re.findall(r"value='(\d+)'\s*>([^<]+)<", decoded)
    return [{"code": code, "name": name.strip()} for code, name in items]


def normalize_query_units(guguns: list[dict[str, str]], default_sido_code: str) -> list[dict[str, str]]:
    seen_city_codes: set[str] = set()
    deduped: list[dict[str, str]] = []

    for gugun in guguns:
        code = gugun["code"]
        name = gugun["name"]

        city_code = _GU_TO_CITY.get(code)
        if city_code:
            if city_code in seen_city_codes:
                continue
            seen_city_codes.add(city_code)
            parts = name.split()
            deduped.append(
                {
                    "query_code": city_code,
                    "query_name": parts[0] if len(parts) > 1 else name,
                    "query_type": "city_aggregate",
                    "source_code": code,
                    "source_name": name,
                    "sido_code": default_sido_code,
                }
            )
            continue

        if code in CODE_REMAP:
            remapped_code, remapped_sido = CODE_REMAP[code]
            deduped.append(
                {
                    "query_code": remapped_code,
                    "query_name": name,
                    "query_type": "code_remap",
                    "source_code": code,
                    "source_name": name,
                    "sido_code": remapped_sido,
                }
            )
            continue

        deduped.append(
            {
                "query_code": code,
                "query_name": name,
                "query_type": "direct",
                "source_code": code,
                "source_name": name,
                "sido_code": default_sido_code,
            }
        )

    return deduped


async def fetch_license_row(
    session: aiohttp.ClientSession,
    sem: asyncio.Semaphore,
    query: dict[str, str],
    sido_name: str,
) -> dict | None:
    async with sem:
        async with session.post(LICENSE_API, data={"code": query["query_code"]}) as resp:
            resp.raise_for_status()
            text = (await resp.text()).strip()

    if not text:
        print(f"    [skip] {query['query_name']}({query['query_code']}): 빈 응답")
        return None

    decoded = unquote_plus(text)
    rows = json.loads(decoded)
    if not rows:
        print(f"    [skip] {query['query_name']}({query['query_code']}): 결과 없음")
        return None

    raw = rows[0]
    permit_total = sum(to_int(raw.get(f"permit_cnt_{idx}")) or 0 for idx in range(1, 5))
    report_total = sum(to_int(raw.get(f"report_cnt_{idx}")) or 0 for idx in range(1, 5))

    print(
        f"    {query['query_name']}: 허가={permit_total}, 사업개시={report_total}"
    )

    return {
        "sido_code": query["sido_code"],
        "sido_name": sido_name,
        "query_code": query["query_code"],
        "query_name": query["query_name"],
        "query_type": query["query_type"],
        "source_code": query["source_code"],
        "source_name": query["source_name"],
        "area2_term": raw.get("area2_term", ""),
        "engy_1_tot": to_int(raw.get("engy_1_tot")),
        "engy_2_tot": to_int(raw.get("engy_2_tot")),
        "permit_cnt_1": to_int(raw.get("permit_cnt_1")),
        "report_cnt_1": to_int(raw.get("report_cnt_1")),
        "permit_cnt_2": to_int(raw.get("permit_cnt_2")),
        "report_cnt_2": to_int(raw.get("report_cnt_2")),
        "permit_cnt_3": to_int(raw.get("permit_cnt_3")),
        "report_cnt_3": to_int(raw.get("report_cnt_3")),
        "permit_cnt_4": to_int(raw.get("permit_cnt_4")),
        "report_cnt_4": to_int(raw.get("report_cnt_4")),
        "permit_cnt_total": permit_total,
        "report_cnt_total": report_total,
        "crawled_at_utc": datetime.now(timezone.utc).isoformat(),
    }


async def crawl_sido(
    session: aiohttp.ClientSession,
    sem: asyncio.Semaphore,
    sido_code: str,
    sido_name: str,
) -> list[dict]:
    guguns = await fetch_gugun_codes(session, sido_code)
    queries = normalize_query_units(guguns, sido_code)

    print(
        f"  {sido_name}({sido_code}): {len(guguns)}개 행정구역 -> {len(queries)}개 조회 단위"
    )

    tasks = [fetch_license_row(session, sem, query, sido_name) for query in queries]
    results = await asyncio.gather(*tasks)
    return [row for row in results if row is not None]


async def crawl_all(
    concurrency: int = MAX_CONCURRENCY,
    sido_filter: str | None = None,
) -> list[dict]:
    sem = asyncio.Semaphore(concurrency)
    timeout = aiohttp.ClientTimeout(total=60)

    async with aiohttp.ClientSession(headers=HEADERS, timeout=timeout) as session:
        targets = (
            {sido_filter: SIDO_CODES.get(sido_filter, "")}
            if sido_filter
            else SIDO_CODES
        )
        tasks = [
            crawl_sido(session, sem, sido_code, sido_name)
            for sido_code, sido_name in targets.items()
        ]
        batches = await asyncio.gather(*tasks)
        return [row for batch in batches for row in batch]


def save_csv(rows: list[dict], path: Path) -> None:
    if not rows:
        print("저장할 데이터가 없습니다.")
        return

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"저장: {path} ({len(rows)}건)")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="recloud.energy.or.kr 전기사업허가 현황 크롤러 (비동기)"
    )
    parser.add_argument(
        "--sido",
        default=None,
        help="특정 광역시도만 수집 (2자리 코드, 예: 43=충북)",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=MAX_CONCURRENCY,
        help=f"동시 요청 수 제한 (기본: {MAX_CONCURRENCY})",
    )
    parser.add_argument(
        "--output-dir",
        default=str(default_output_dir()),
        help="출력 디렉토리",
    )
    parser.add_argument(
        "--latest-name",
        default="recloud_license_latest.csv",
        help="최신본 복사 파일명 (기본: recloud_license_latest.csv)",
    )
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    rows = asyncio.run(crawl_all(concurrency=args.concurrency, sido_filter=args.sido))
    suffix = f"_{args.sido}" if args.sido else ""
    timestamped = output_dir / f"recloud_license_{timestamp}{suffix}.csv"
    latest = output_dir / args.latest_name

    save_csv(rows, timestamped)
    save_csv(rows, latest)
    print(f"수집 완료: {len(rows)}건")


if __name__ == "__main__":
    main()
