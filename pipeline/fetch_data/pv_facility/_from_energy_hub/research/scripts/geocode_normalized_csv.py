"""
normalized CSV의 좌표 없는 행에 Kakao API로 지오코딩.

사용법:
    uv run python research/scripts/geocode_normalized_csv.py

    # 진행 확인
    tail -5 research/outputs/geocode_normalized.log

좌표가 이미 있는 행은 건너뛰고, 성공한 좌표는 즉시 CSV에 반영.
일일 한도(10만건)에 걸리면 중단 → 다음 날 다시 실행하면 이어서 진행.
"""

import asyncio
import csv
import glob
import logging
import os
import re
import time
from pathlib import Path

import aiohttp

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("geocode_norm")

NORM_DIR = Path("research/data/raw_csv_normalized")
KAKAO_API_URL = "https://dapi.kakao.com/v2/local/search/address.json"
KAKAO_API_KEY = os.environ.get("KAKAO_API_KEY", "")

STANDARD_COLS = [
    "태양광발전시설명", "소재지도로명주소", "소재지지번주소", "위도", "경도",
    "설치상세위치구분명", "가동상태구분명", "설비용량", "공급전압", "주파수",
    "설치연도", "세부용도", "허가일자", "허가기관", "설치면적", "데이터기준일자",
    "source_file",
]


def clean_addr_for_geocode(addr: str) -> str:
    """지오코딩용 주소 정제."""
    if not addr:
        return ""
    s = addr.strip()
    # 괄호 안 부가정보 제거: (건물 위), (1필지), (주1,2동) 등
    s = re.sub(r"\(.*?\)", "", s)
    # "외 N필지" 제거: "178 외 3필지" → "178"
    s = re.sub(r"\s*외\s*\d+\s*필지", "", s)
    # "N번지" → "N": "515번지" → "515"
    s = re.sub(r"(\d)번지", r"\1", s)
    # 번지 뒤 부가정보 제거: "852-1, 852-3, 852-4" → "852-1"
    s = re.sub(r"(\d+-?\d*)\s*,\s*\d+[-\d,\s]*", r"\1", s)
    # 뒤쪽 부가정보 제거: "건물위", "토지 위", "지붕" 등
    s = re.sub(r"\s*(건물\s*위|토지\s*위|지붕|옥상).*$", "", s)
    # 시도명 오타 보정
    s = s.replace("특별지치도", "특별자치도")
    # 앞뒤 공백, 연속 공백 정리
    s = re.sub(r"\s+", " ", s).strip()
    return s


def has_valid_coord(row: dict) -> bool:
    """유효한 좌표가 있는지 확인."""
    lat = row.get("위도", "").strip()
    lon = row.get("경도", "").strip()
    if not lat or not lon:
        return False
    try:
        la, lo = float(lat), float(lon)
        return 33.0 <= la <= 39.0 and 124.0 <= lo <= 132.0
    except (ValueError, TypeError):
        return False


async def geocode_one(session, sem, query):
    """단일 주소 지오코딩."""
    async with sem:
        headers = {"Authorization": f"KakaoAK {KAKAO_API_KEY}"}
        try:
            async with session.get(
                KAKAO_API_URL,
                headers=headers,
                params={"query": query},
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status == 429:
                    # Rate limit
                    return None, "rate_limit"
                if resp.status != 200:
                    return None, f"http_{resp.status}"
                data = await resp.json()
                docs = data.get("documents", [])
                if not docs:
                    return None, "no_result"
                return (float(docs[0]["x"]), float(docs[0]["y"])), "ok"
        except Exception as e:
            return None, str(e)
        finally:
            await asyncio.sleep(0.05)


async def process_file(session, sem, filepath, stats):
    """단일 CSV 파일 지오코딩."""
    bn = os.path.basename(filepath)

    with open(filepath, encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    need_geocode = []
    for i, row in enumerate(rows):
        if not has_valid_coord(row):
            need_geocode.append(i)

    if not need_geocode:
        stats["skip_files"] += 1
        return

    geocoded = 0
    failed = 0
    rate_limited = False

    for idx in need_geocode:
        row = rows[idx]

        # 도로명 → 지번 순서로 시도
        queries = []
        road = row.get("소재지도로명주소", "").strip()
        jibun = row.get("소재지지번주소", "").strip()
        if road:
            queries.append(clean_addr_for_geocode(road))
        if jibun:
            queries.append(clean_addr_for_geocode(jibun))

        if not queries:
            failed += 1
            continue

        coord = None
        for q in queries:
            if not q:
                continue
            coord, status = await geocode_one(session, sem, q)
            if status == "rate_limit":
                rate_limited = True
                break
            if coord:
                break

        if rate_limited:
            break

        if coord:
            lon, lat = coord
            rows[idx]["위도"] = str(lat)
            rows[idx]["경도"] = str(lon)
            geocoded += 1
        else:
            failed += 1

        stats["total_api_calls"] += 1

    # 파일 덮어쓰기 (좌표 반영)
    if geocoded > 0:
        with open(filepath, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=STANDARD_COLS)
            writer.writeheader()
            writer.writerows(rows)

    stats["geocoded"] += geocoded
    stats["failed"] += failed
    stats["files_done"] += 1

    if geocoded > 0 or failed > 0:
        log.info(f"  {bn[:45]}: +{geocoded} 성공, {failed} 실패")

    if rate_limited:
        stats["rate_limited"] = True


async def main():
    files = sorted(glob.glob(str(NORM_DIR / "*.csv")))
    log.info(f"대상 파일: {len(files)}개")

    # 사전 집계
    total_need = 0
    total_have = 0
    for f in files:
        with open(f, encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                if has_valid_coord(row):
                    total_have += 1
                else:
                    total_need += 1
    log.info(f"좌표 있음: {total_have:,}, 필요: {total_need:,}")

    if total_need == 0:
        log.info("지오코딩 할 것 없음.")
        return

    stats = {
        "geocoded": 0, "failed": 0, "files_done": 0,
        "skip_files": 0, "total_api_calls": 0, "rate_limited": False,
    }
    sem = asyncio.Semaphore(5)
    t0 = time.time()

    async with aiohttp.ClientSession() as session:
        for f in files:
            await process_file(session, sem, f, stats)
            if stats["rate_limited"]:
                log.warning("⚠️ Kakao API 일일 한도 도달. 내일 다시 실행하세요.")
                break

    elapsed = time.time() - t0
    log.info(f"완료: 성공 {stats['geocoded']:,} / 실패 {stats['failed']:,} / "
             f"API호출 {stats['total_api_calls']:,} ({elapsed:.0f}초)")
    log.info(f"파일 {stats['files_done']}개 처리, {stats['skip_files']}개 스킵")


if __name__ == "__main__":
    asyncio.run(main())
