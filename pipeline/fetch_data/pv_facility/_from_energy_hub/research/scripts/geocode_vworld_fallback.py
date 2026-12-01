"""
카카오 지오코딩 실패건에 대해 Vworld API로 fallback 지오코딩.
산번지 부번지 제거 재시도 포함.

사용법:
    uv run python research/scripts/geocode_vworld_fallback.py
"""

import csv
import glob
import logging
import os
import re
import time
from pathlib import Path

import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("vworld_fb")

NORM_DIR = Path("research/data/raw_csv_normalized")
VWORLD_KEY = os.environ.get("VWORLD_API_KEY", "")  # 원본엔 평문 키가 박혀 있었음
VWORLD_URL = "https://api.vworld.kr/req/address"
KAKAO_API_KEY = os.environ.get("KAKAO_API_KEY", "")
KAKAO_API_URL = "https://dapi.kakao.com/v2/local/search/address.json"

STANDARD_COLS = [
    "태양광발전시설명", "소재지도로명주소", "소재지지번주소", "위도", "경도",
    "설치상세위치구분명", "가동상태구분명", "설비용량", "공급전압", "주파수",
    "설치연도", "세부용도", "허가일자", "허가기관", "설치면적", "데이터기준일자",
    "source_file",
]


def has_valid_coord(row):
    lat = row.get("위도", "").strip()
    lon = row.get("경도", "").strip()
    if not lat or not lon:
        return False
    try:
        la, lo = float(lat), float(lon)
        return 33.0 <= la <= 39.0 and 124.0 <= lo <= 132.0
    except (ValueError, TypeError):
        return False


def clean_addr(addr):
    """Vworld용 주소 정제 (강화)."""
    if not addr:
        return ""
    s = addr.strip()
    # 1) 괄호 안 부가정보 완전 제거: (건물 위), (토지 위), (1필지), (주1,2동) 등
    s = re.sub(r"\(.*?\)", "", s)
    # 2) "외 N필지" 제거
    s = re.sub(r"\s*외\s*\d+\s*필지", "", s)
    # 3) "N번지" → "N"
    s = re.sub(r"(\d)번지", r"\1", s)
    # 4) 복수필지: 첫 번째 필지만 남기기
    #    "251-2,251-3" → "251-2"
    #    "663-1, 662-1, 666-4" → "663-1"
    #    "유현리, 이령리" → "유현리" (동/리 복수)
    s = re.sub(r"(\d+-?\d*)\s*,\s*[\d\-,\s]+", r"\1", s)
    s = re.sub(r"([가-힣]+[동리면읍])\s*,\s*[가-힣,\s]+", r"\1", s)
    # 5) 뒤쪽 부가정보 제거: 건물위, 토지 위, 지붕, 옥상
    s = re.sub(r"\s*(건물\s*위|토지\s*위|지붕|옥상).*$", "", s)
    # 6) 시도명 오타 보정
    s = s.replace("특별지치도", "특별자치도")
    # 7) 공백 정리
    s = re.sub(r"\s+", " ", s).strip()
    return s


def remove_sub_lot(addr):
    """산번지 부번지 제거: '산5-14' → '산5'"""
    return re.sub(r"(산\d+)-\d+", r"\1", addr)


def vworld_geocode(query):
    """Vworld API 호출."""
    try:
        resp = requests.get(
            VWORLD_URL,
            params={
                "service": "address",
                "request": "getcoord",
                "version": "2.0",
                "crs": "epsg:4326",
                "address": query,
                "refine": "true",
                "simple": "false",
                "format": "json",
                "type": "PARCEL",
                "key": VWORLD_KEY,
            },
            timeout=10,
        )
        data = resp.json()
        result = data.get("response", {}).get("result")
        if result and result.get("point"):
            pt = result["point"]
            return float(pt["x"]), float(pt["y"])
    except Exception as e:
        log.debug(f"API error: {e}")
    return None


def kakao_geocode(query):
    """Kakao API 호출."""
    try:
        resp = requests.get(
            KAKAO_API_URL,
            headers={"Authorization": f"KakaoAK {KAKAO_API_KEY}"},
            params={"query": query},
            timeout=10,
        )
        if resp.status_code != 200:
            return None
        docs = resp.json().get("documents", [])
        if docs:
            return float(docs[0]["x"]), float(docs[0]["y"])
    except Exception as e:
        log.debug(f"Kakao error: {e}")
    return None


def try_geocode(addr):
    """정제 → Kakao → Vworld → 부번지 제거 재시도."""
    cleaned = clean_addr(addr)
    if not cleaned:
        return None

    # 번지 없이 읍면동까지만 있으면 스킵 (주소불완전)
    if not re.search(r"\d", cleaned.split()[-1] if cleaned.split() else ""):
        # 마지막 토큰에 숫자가 없으면 = 번지 없음
        parts = cleaned.split()
        if len(parts) >= 2 and not re.search(r"\d", parts[-1]):
            return None

    # 1차: Kakao (정제된 주소)
    coord = kakao_geocode(cleaned)
    if coord:
        return coord

    # 2차: Vworld (정제된 주소)
    coord = vworld_geocode(cleaned)
    if coord:
        return coord

    # 3차: 산번지 부번지 제거 → Kakao → Vworld
    no_sub = remove_sub_lot(cleaned)
    if no_sub != cleaned:
        coord = kakao_geocode(no_sub)
        if coord:
            return coord
        coord = vworld_geocode(no_sub)
        if coord:
            return coord

    return None


def process_file(filepath):
    """단일 파일의 실패건 Vworld 재시도."""
    bn = os.path.basename(filepath)

    with open(filepath, encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    need = [i for i, row in enumerate(rows) if not has_valid_coord(row)]
    if not need:
        return 0, 0

    geocoded = 0
    failed = 0

    for idx in need:
        row = rows[idx]
        road = row.get("소재지도로명주소", "").strip()
        jibun = row.get("소재지지번주소", "").strip()

        coord = None
        # 도로명 먼저, 지번 fallback
        for addr in [road, jibun]:
            if addr:
                coord = try_geocode(addr)
                if coord:
                    break

        if coord:
            lon, lat = coord
            rows[idx]["위도"] = str(lat)
            rows[idx]["경도"] = str(lon)
            geocoded += 1
        else:
            failed += 1

        # rate limit 방지
        time.sleep(0.05)

    if geocoded > 0:
        with open(filepath, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=STANDARD_COLS)
            writer.writeheader()
            writer.writerows(rows)

    if geocoded > 0 or failed > 0:
        log.info(f"  {bn[:50]}: +{geocoded} 성공, {failed} 실패")

    return geocoded, failed


def main():
    files = sorted(glob.glob(str(NORM_DIR / "*.csv")))

    # 사전 집계
    total_need = 0
    for f in files:
        with open(f, encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                if not has_valid_coord(row):
                    total_need += 1
    log.info(f"Vworld fallback 대상: {total_need:,}건 ({len(files)}개 파일)")

    if total_need == 0:
        log.info("처리할 것 없음.")
        return

    t0 = time.time()
    total_ok = 0
    total_fail = 0

    for f in files:
        ok, fail = process_file(f)
        total_ok += ok
        total_fail += fail

    elapsed = time.time() - t0
    log.info(f"완료: 성공 {total_ok:,} / 실패 {total_fail:,} ({elapsed:.0f}초)")


if __name__ == "__main__":
    main()
