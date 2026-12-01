"""
미수집 99개 시군구 태양광 전기사업허가 데이터 수집
- 47개: data.go.kr 자동 검색 후 다운로드
- 52개: 기존 dataset_id 보유, 바로 다운로드
- 각 파일의 data.go.kr 수정일(최신업데이트일) 기록
- 결과: research/data/raw_csv_extra/download_metadata.csv
"""

import csv
import re
import time
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

SAVE_DIR = Path("/mnt/nvme/Energy-hub/research/data/raw_csv_extra")
SAVE_DIR.mkdir(parents=True, exist_ok=True)
METADATA_CSV = SAVE_DIR / "download_metadata.csv"

# ── 기존 dataset_id 보유 목록 ────────────────────────────────
KNOWN_DATASETS = [
    ("15069152", "전북특별자치도", "김제시"),
    ("15033893", "전북특별자치도", "정읍시"),
    ("15138724", "경상북도",       "상주시"),
    ("15043342", "전라남도",       "나주시"),
    ("15048670", "경상북도",       "김천시"),
    ("15138753", "경상북도",       "구미시"),
    ("15041997", "전북특별자치도", "군산시"),
    ("15138502", "경기도",         "포천시"),
    ("15099334", "경상북도",       "경주시"),
    ("15138595", "경상북도",       "칠곡군"),
    ("15034002", "충청남도",       "예산군"),
    ("15033981", "충청남도",       "공주시"),
    ("15099372", "경상북도",       "의성군"),
    ("15034047", "경상북도",       "군위군"),
    ("15034460", "전라남도",       "무안군"),
    ("15113952", "충청남도",       "보령시"),
    ("15113391", "경상남도",       "함안군"),
    ("15033979", "충청북도",       "괴산군"),
    ("15039430", "전라남도",       "담양군"),
    ("15029908", "전라남도",       "장성군"),
    ("15113404", "전북특별자치도", "순창군"),
    ("15141820", "강원특별자치도", "철원군"),
    ("15099354", "경상북도",       "포항시"),
    ("15116207", "강원특별자치도", "횡성군"),
    ("15039459", "전라남도",       "여수시"),
    ("15138677", "세종특별자치시", "세종특별자치시"),
    ("15033958", "충청남도",       "청양군"),
    ("15138606", "전라남도",       "광양시"),
    ("15033936", "전라남도",       "신안군"),
    ("15033902", "경상남도",       "양산시"),
    ("15033947", "강원특별자치도", "속초시"),
    ("15043298", "인천광역시",     "남동구"),
    ("15048667", "서울특별시",     "광진구"),
    ("15095606", "인천광역시",     "계양구"),
    ("15096207", "서울특별시",     "노원구"),
    ("15034094", "서울특별시",     "송파구"),
    ("15039865", "서울특별시",     "중랑구"),
    ("15040069", "서울특별시",     "관악구"),
    ("15080863", "서울특별시",     "은평구"),
    ("15126221", "서울특별시",     "성북구"),
    ("15043264", "인천광역시",     "옹진군"),
    ("15068368", "서울특별시",     "강남구"),
    ("15033892", "서울특별시",     "강북구"),
    ("15096603", "서울특별시",     "서대문구"),
    ("15048972", "서울특별시",     "동작구"),
    ("15096104", "서울특별시",     "금천구"),
    ("15096100", "인천광역시",     "연수구"),
    ("15033942", "서울특별시",     "영등포구"),
    ("15048675", "서울특별시",     "양천구"),
    ("15095493", "서울특별시",     "성동구"),
    ("15126211", "서울특별시",     "마포구"),
    ("15080830", "서울특별시",     "종로구"),
    ("15098655", "서울특별시",     "용산구"),
]

# ── dataset_id 모르는 47개 (data.go.kr 검색 필요) ──────────────
UNKNOWN_SIGUNGU = [
    ("서울특별시",     "중구"),
    ("서울특별시",     "도봉구"),
    ("부산광역시",     "중구"),
    ("부산광역시",     "영도구"),
    ("부산광역시",     "부산진구"),
    ("부산광역시",     "동래구"),
    ("부산광역시",     "남구"),
    ("부산광역시",     "해운대구"),
    ("부산광역시",     "사하구"),
    ("부산광역시",     "금정구"),
    ("부산광역시",     "연제구"),
    ("부산광역시",     "수영구"),
    ("부산광역시",     "사상구"),
    ("부산광역시",     "기장군"),
    ("대구광역시",     "중구"),
    ("대구광역시",     "남구"),
    ("대구광역시",     "수성구"),
    ("대구광역시",     "달서구"),
    ("대구광역시",     "달성군"),
    ("인천광역시",     "중구"),
    ("인천광역시",     "미추홀구"),
    ("인천광역시",     "부평구"),
    ("인천광역시",     "강화군"),
    ("광주광역시",     "남구"),
    ("대전광역시",     "중구"),
    ("대전광역시",     "유성구"),
    ("대전광역시",     "대덕구"),
    ("울산광역시",     "중구"),
    ("울산광역시",     "남구"),
    ("울산광역시",     "울주군"),
    ("세종특별자치시", "세종시"),
    ("경기도",         "수원시 장안구"),
    ("경기도",         "성남시 수정구"),
    ("경기도",         "안양시 만안구"),
    ("경기도",         "안산시 상록구"),
    ("경기도",         "고양시 덕양구"),
    ("경기도",         "용인시 처인구"),
    ("경기도",         "이천시"),
    ("충청북도",       "청주시 상당구"),
    ("충청북도",       "영동군"),
    ("충청남도",       "천안시 동남구"),
    ("경상북도",       "포항시 남구"),
    ("경상북도",       "울릉군"),
    ("경상남도",       "창원시 의창구"),
    ("제주특별자치도", "제주시"),
    ("제주특별자치도", "서귀포시"),
    ("전북특별자치도", "전주시 완산구"),
]

# 검색 키워드 우선순위
SEARCH_KEYWORDS = [
    "태양광발전소전기사업허가정보",
    "태양광전기사업허가",
    "태양광발전 허가",
    "태양광 허가",
    "태양광",
]


def load_metadata() -> dict:
    """기존 메타데이터 로드."""
    result = {}
    if METADATA_CSV.exists():
        with METADATA_CSV.open(encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                result[row["sigungu"]] = row
    return result


def save_metadata(rows: list[dict]):
    fields = ["sido", "sigungu", "dataset_id", "filename", "data_modified", "downloaded_at", "status"]
    with METADATA_CSV.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def fetch_data_modified(content: str) -> str:
    """페이지 HTML에서 최종수정일 추출."""
    # 다양한 패턴 시도
    patterns = [
        r'수정일\s*</[^>]+>\s*<[^>]+>\s*(\d{4}[-./]\d{2}[-./]\d{2})',
        r'(?:수정일|갱신일|최종수정)[자]?[^<\d]{0,20}(\d{4}[-./]\d{2}[-./]\d{2})',
        r'"modifiedDate"\s*:\s*"(\d{4}-\d{2}-\d{2})',
        r'lastModified["\s:]+(\d{4}-\d{2}-\d{2})',
    ]
    for pat in patterns:
        m = re.search(pat, content)
        if m:
            return m.group(1).replace('/', '-').replace('.', '-')

    # th-td 테이블 탐색
    for m in re.finditer(r'<th[^>]*>([^<]*(?:수정일|갱신일)[^<]*)</th>\s*<td[^>]*>([^<]+)</td>', content):
        d = re.search(r'(\d{4}[-./]\d{2}[-./]\d{2})', m.group(2))
        if d:
            return d.group(1).replace('/', '-').replace('.', '-')
    return ""


def search_dataset(page, sido: str, sigungu: str) -> tuple[str, str]:
    """data.go.kr에서 시군구 데이터셋 검색. (dataset_id, title) 반환."""
    sgg_short = re.search(r'([가-힣]+(?:시|군|구))$', sigungu)
    key = sgg_short.group(1) if sgg_short else sigungu

    # 시도 약칭 (검색 결과 필터용)
    sido_short = sido.replace("특별시","").replace("광역시","").replace("특별자치시","") \
                     .replace("특별자치도","").replace("도","").strip()

    for kw in SEARCH_KEYWORDS:
        query = f"{key} {kw}"
        url = (
            f"https://www.data.go.kr/tcs/dss/selectDataSetList.do"
            f"?dType=FILE&keyword={query}&currentPage=1&perPage=20"
        )
        try:
            page.goto(url, timeout=20000)
            page.wait_for_load_state("networkidle", timeout=15000)

            links = page.query_selector_all("a[href*='/data/'][href*='/fileData.do']")
            candidates = []
            for link in links:
                href = link.get_attribute("href") or ""
                m = re.search(r'/data/(\d+)/fileData\.do', href)
                if not m:
                    continue
                did = m.group(1)
                title = link.inner_text().strip()

                # 필수 조건: 반드시 "태양광" 포함
                if "태양광" not in title:
                    continue

                score = 0
                if key in title: score += 10        # 시군구명 일치
                if sigungu in title: score += 5     # 전체 명칭 일치 (e.g. 고양시 덕양구)
                if sido_short in title: score += 3  # 시도 일치
                if "허가" in title: score += 3
                if "발전소" in title: score += 2
                if "전기사업" in title: score += 2
                candidates.append((score, did, title))

            if candidates:
                candidates.sort(reverse=True)
                best = candidates[0]
                if best[0] >= 10:  # 시군구명 일치 필수
                    print(f"  [검색완료] '{query}' → {best[1]} ({best[2][:55]})")
                    return best[1], best[2]

        except Exception as e:
            print(f"  [검색오류] {query}: {e}")
        time.sleep(0.5)

    return "", ""


def download_by_id(page, dataset_id: str, sigungu: str) -> tuple[bool, str, str]:
    """dataset_id로 다운로드. (성공, 파일명, 수정일) 반환."""
    url = f"https://www.data.go.kr/data/{dataset_id}/fileData.do"
    try:
        page.goto(url, timeout=20000)
        page.wait_for_load_state("networkidle", timeout=15000)
        content = page.content()
        data_modified = fetch_data_modified(content)

        with page.expect_download(timeout=30000) as dl_info:
            btn = page.query_selector("button[onclick*='fileDataDown']")
            if btn is None:
                btn = page.query_selector("a[onclick*='fileDataDown']")
            if btn is None:
                btn = page.locator("button:has-text('다운로드')").first
            if btn is None:
                print(f"  [FAIL] 다운로드 버튼 없음 ({dataset_id})")
                return False, "", ""
            btn.click()

        dl = dl_info.value
        fname = dl.suggested_filename or f"{sigungu}_태양광.csv"
        save_path = SAVE_DIR / fname
        dl.save_as(save_path)
        print(f"  [OK] {fname}  (수정일: {data_modified or '미확인'})")
        return True, fname, data_modified

    except Exception as e:
        print(f"  [FAIL] {dataset_id} / {sigungu}: {e}")
        return False, "", ""


def main():
    meta = load_metadata()
    meta_rows = list(meta.values())
    done_sggs = {r["sigungu"] for r in meta_rows}

    today = datetime.now().strftime("%Y-%m-%d")
    success = fail = skip = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(accept_downloads=True)
        page = ctx.new_page()

        # ── 1단계: 기존 dataset_id 보유 52개 ─────────────────────────
        print(f"\n{'='*60}")
        print(f"[1단계] 기존 dataset_id 52개 다운로드")
        print(f"{'='*60}")

        for i, (did, sido, sgg) in enumerate(KNOWN_DATASETS, 1):
            print(f"[{i:02d}/{len(KNOWN_DATASETS)}] {sido} {sgg}")
            if sgg in done_sggs:
                print(f"  [SKIP] 이미 수집됨")
                skip += 1
                continue

            ok, fname, modified = download_by_id(page, did, sgg)
            row = {
                "sido": sido, "sigungu": sgg, "dataset_id": did,
                "filename": fname, "data_modified": modified,
                "downloaded_at": today,
                "status": "ok" if ok else "fail_download",
            }
            meta_rows.append(row)
            save_metadata(meta_rows)
            done_sggs.add(sgg)
            if ok: success += 1
            else: fail += 1
            time.sleep(1.5)

        # ── 2단계: 검색 필요 47개 ─────────────────────────────────────
        print(f"\n{'='*60}")
        print(f"[2단계] 검색 후 다운로드 47개")
        print(f"{'='*60}")

        for i, (sido, sgg) in enumerate(UNKNOWN_SIGUNGU, 1):
            print(f"[{i:02d}/{len(UNKNOWN_SIGUNGU)}] {sido} {sgg}")
            if sgg in done_sggs:
                print(f"  [SKIP] 이미 수집됨")
                skip += 1
                continue

            # 검색
            did, title = search_dataset(page, sido, sgg)
            if not did:
                print(f"  [NOTFOUND] 검색 결과 없음")
                row = {
                    "sido": sido, "sigungu": sgg, "dataset_id": "",
                    "filename": "", "data_modified": "",
                    "downloaded_at": today, "status": "not_found",
                }
                meta_rows.append(row)
                save_metadata(meta_rows)
                done_sggs.add(sgg)
                fail += 1
                continue

            # 다운로드
            ok, fname, modified = download_by_id(page, did, sgg)
            row = {
                "sido": sido, "sigungu": sgg, "dataset_id": did,
                "filename": fname, "data_modified": modified,
                "downloaded_at": today,
                "status": "ok" if ok else "fail_download",
            }
            meta_rows.append(row)
            save_metadata(meta_rows)
            done_sggs.add(sgg)
            if ok: success += 1
            else: fail += 1
            time.sleep(1.5)

        ctx.close()
        browser.close()

    print(f"\n{'='*60}")
    print(f"완료: 성공={success}  실패/미발견={fail}  스킵={skip}")
    print(f"메타데이터: {METADATA_CSV}")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
