"""
미수집 27개 시군구 태양광 데이터 수집
- 부산광역시 통합파일 우선 시도
- 나머지 개별 시군구 검색
- download_metadata.csv 업데이트
"""

import csv
import re
import time
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

SAVE_DIR = Path("/mnt/nvme/Energy-hub/research/data/raw_csv_extra")
METADATA_CSV = SAVE_DIR / "download_metadata.csv"

# ── 부산광역시: 통합파일 먼저 시도 후 구별 개별 검색 ──────────────────
BUSAN_GUGU = [
    "중구", "영도구", "부산진구", "동래구", "남구",
    "해운대구", "사하구", "금정구", "연제구", "수영구", "사상구", "기장군",
]

# dataset_id 이미 알려진 항목
KNOWN = [
    # 은평구 재시도
    ("서울특별시", "은평구", "15126210"),
    # 인천 부평구 재시도
    ("인천광역시", "부평구", "15062390"),
]

# 검색 필요 항목 (sido, sigungu)
SEARCH_TARGETS = [
    ("서울특별시",     "중구"),
    ("서울특별시",     "도봉구"),
    ("인천광역시",     "미추홀구"),
    ("인천광역시",     "강화군"),
    ("울산광역시",     "울주군"),
    ("경기도",         "안산시"),
    ("경기도",         "용인시"),
    ("경기도",         "이천시"),
    ("충청남도",       "천안시"),
    ("경상북도",       "울릉군"),
    ("전북특별자치도", "김제시"),
]

SEARCH_KEYWORDS = [
    "태양광발전소전기사업허가정보",
    "태양광전기사업허가",
    "태양광발전 허가",
    "태양광 허가",
    "태양광",
]


def load_metadata() -> list[dict]:
    if METADATA_CSV.exists():
        with METADATA_CSV.open(encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    return []


def save_metadata(rows: list[dict]):
    fields = ["sido", "sigungu", "dataset_id", "filename", "data_modified", "downloaded_at", "status"]
    with METADATA_CSV.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def fetch_data_modified(content: str) -> str:
    patterns = [
        r'수정일\s*</[^>]+>\s*<[^>]+>\s*(\d{4}[-./]\d{2}[-./]\d{2})',
        r'(?:수정일|갱신일|최종수정)[자]?[^<\d]{0,20}(\d{4}[-./]\d{2}[-./]\d{2})',
        r'"modifiedDate"\s*:\s*"(\d{4}-\d{2}-\d{2})',
    ]
    for pat in patterns:
        m = re.search(pat, content)
        if m:
            return m.group(1).replace('/', '-').replace('.', '-')
    for m in re.finditer(r'<th[^>]*>([^<]*(?:수정일|갱신일)[^<]*)</th>\s*<td[^>]*>([^<]+)</td>', content):
        d = re.search(r'(\d{4}[-./]\d{2}[-./]\d{2})', m.group(2))
        if d:
            return d.group(1).replace('/', '-').replace('.', '-')
    return ""


def search_dataset(page, sido: str, sigungu: str) -> tuple[str, str]:
    """data.go.kr 검색. (dataset_id, title) 반환."""
    sgg_short = re.search(r'([가-힣]+(?:시|군|구))$', sigungu)
    key = sgg_short.group(1) if sgg_short else sigungu

    sido_short = sido.replace("특별시", "").replace("광역시", "").replace("특별자치시", "") \
                     .replace("특별자치도", "").replace("도", "").strip()

    # 중구/남구/동구 등 중복 행정구명은 시도 약칭 포함해서 검색
    GENERIC_GU = {"중구", "남구", "동구", "서구", "북구"}
    use_sido_in_query = key in GENERIC_GU

    for kw in SEARCH_KEYWORDS:
        query = f"{sido_short} {key} {kw}" if use_sido_in_query else f"{key} {kw}"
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

                if "태양광" not in title:
                    continue

                score = 0
                if key in title:    score += 10
                if sigungu in title: score += 5
                if sido_short in title: score += 3
                if "허가" in title: score += 3
                if "발전소" in title: score += 2
                if "전기사업" in title: score += 2
                if "발전실적" in title or "발전량" in title: score -= 20
                # 중복 행정구명: 시도 불일치 시 강한 패널티
                if use_sido_in_query and sido_short not in title: score -= 15
                candidates.append((score, did, title))

            if candidates:
                candidates.sort(reverse=True)
                best = candidates[0]
                if best[0] >= 10:
                    print(f"  [검색완료] '{query}' → {best[1]} ({best[2][:55]})")
                    return best[1], best[2]

        except Exception as e:
            print(f"  [검색오류] {query}: {e}")
        time.sleep(0.5)

    return "", ""


def search_busan_aggregate(page) -> tuple[str, str]:
    """부산광역시 통합 태양광 파일 검색."""
    queries = [
        "부산광역시 태양광 전기사업허가",
        "부산광역시 태양광 허가",
        "부산광역시 태양광",
    ]
    for query in queries:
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
                if "태양광" not in title:
                    continue
                if "부산" not in title:
                    continue
                score = 0
                if "부산광역시" in title: score += 10
                if "허가" in title: score += 3
                if "전기사업" in title: score += 2
                if "발전실적" in title or "발전량" in title: score -= 20
                # 구 단위가 아닌 광역시 전체 파일 우선
                individual_gu = any(g in title for g in ["중구", "영도구", "부산진구", "동래구"])
                if individual_gu: score -= 5
                candidates.append((score, did, title))

            if candidates:
                candidates.sort(reverse=True)
                best = candidates[0]
                if best[0] >= 10:
                    print(f"  [부산통합 검색완료] '{query}' → {best[1]} ({best[2][:55]})")
                    return best[1], best[2]
        except Exception as e:
            print(f"  [검색오류] {query}: {e}")
        time.sleep(0.5)
    return "", ""


def download_by_id(page, dataset_id: str, label: str) -> tuple[bool, str, str]:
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
        fname = dl.suggested_filename or f"{label}_태양광.csv"
        save_path = SAVE_DIR / fname
        dl.save_as(save_path)
        print(f"  [OK] {fname}  (수정일: {data_modified or '미확인'})")
        return True, fname, data_modified

    except Exception as e:
        print(f"  [FAIL] {dataset_id} / {label}: {e}")
        return False, "", ""


def main():
    meta_rows = load_metadata()
    done_map = {(r["sido"], r["sigungu"]): r for r in meta_rows}
    today = datetime.now().strftime("%Y-%m-%d")
    success = fail = skip = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(accept_downloads=True)
        page = ctx.new_page()

        # ── 1단계: 부산광역시 통합파일 검색 ────────────────────────────
        print(f"\n{'='*60}")
        print("[1단계] 부산광역시 통합 태양광 파일 검색")
        print(f"{'='*60}")

        busan_agg_did = ""
        busan_agg_fname = ""
        busan_agg_modified = ""

        did, title = search_busan_aggregate(page)
        if did:
            ok, fname, modified = download_by_id(page, did, "부산광역시")
            if ok:
                busan_agg_did = did
                busan_agg_fname = fname
                busan_agg_modified = modified
                # 부산 모든 구에 통합파일로 매핑
                for gu in BUSAN_GUGU:
                    key = ("부산광역시", gu)
                    if key in done_map and done_map[key]["status"] in ("ok", "ok_via_aggregate"):
                        continue
                    row = {
                        "sido": "부산광역시", "sigungu": gu,
                        "dataset_id": did, "filename": fname,
                        "data_modified": modified, "downloaded_at": today,
                        "status": "ok_via_aggregate",
                    }
                    if key in done_map:
                        # 기존 행 업데이트
                        for r in meta_rows:
                            if r["sido"] == "부산광역시" and r["sigungu"] == gu:
                                r.update(row)
                                break
                    else:
                        meta_rows.append(row)
                        done_map[key] = row
                save_metadata(meta_rows)
                success += 1
                print(f"  → 부산 {len(BUSAN_GUGU)}개 구 통합파일로 커버")
            else:
                fail += 1
        else:
            print("  [NOTFOUND] 부산 통합파일 없음 → 구별 개별 검색 시작")
            # 부산 구별 개별 검색
            for gu in BUSAN_GUGU:
                key = ("부산광역시", gu)
                if key in done_map and done_map[key]["status"] in ("ok", "ok_via_aggregate"):
                    skip += 1
                    continue
                print(f"\n  부산 {gu} 검색...")
                s_did, s_title = search_dataset(page, "부산광역시", gu)
                if s_did:
                    ok, fname, modified = download_by_id(page, s_did, gu)
                    row = {
                        "sido": "부산광역시", "sigungu": gu,
                        "dataset_id": s_did, "filename": fname,
                        "data_modified": modified, "downloaded_at": today,
                        "status": "ok" if ok else "fail_download",
                    }
                else:
                    print(f"  [NOTFOUND] 부산 {gu}")
                    row = {
                        "sido": "부산광역시", "sigungu": gu,
                        "dataset_id": "", "filename": "",
                        "data_modified": "", "downloaded_at": today,
                        "status": "not_found",
                    }
                    fail += 1

                if key in done_map:
                    for r in meta_rows:
                        if r["sido"] == "부산광역시" and r["sigungu"] == gu:
                            r.update(row)
                            break
                else:
                    meta_rows.append(row)
                    done_map[key] = row
                save_metadata(meta_rows)
                if s_did and row["status"] == "ok":
                    success += 1
                elif s_did:
                    fail += 1
                time.sleep(1)

        # ── 2단계: 알려진 dataset_id 재시도 ─────────────────────────────
        print(f"\n{'='*60}")
        print("[2단계] 기존 dataset_id 재다운로드")
        print(f"{'='*60}")

        for sido, sgg, did in KNOWN:
            key = (sido, sgg)
            existing = done_map.get(key)
            if existing and existing["status"] in ("ok", "ok_via_aggregate"):
                print(f"  [SKIP] {sido} {sgg}")
                skip += 1
                continue
            print(f"  {sido} {sgg} ({did})")
            ok, fname, modified = download_by_id(page, did, sgg)
            row = {
                "sido": sido, "sigungu": sgg, "dataset_id": did,
                "filename": fname, "data_modified": modified,
                "downloaded_at": today,
                "status": "ok" if ok else "fail_download",
            }
            if key in done_map:
                for r in meta_rows:
                    if r["sido"] == sido and r["sigungu"] == sgg:
                        r.update(row)
                        break
            else:
                meta_rows.append(row)
                done_map[key] = row
            save_metadata(meta_rows)
            if ok: success += 1
            else: fail += 1
            time.sleep(1.5)

        # ── 3단계: 개별 검색 ─────────────────────────────────────────────
        print(f"\n{'='*60}")
        print("[3단계] 개별 시군구 검색")
        print(f"{'='*60}")

        for sido, sgg in SEARCH_TARGETS:
            key = (sido, sgg)
            existing = done_map.get(key)
            if existing and existing["status"] in ("ok", "ok_via_aggregate"):
                print(f"  [SKIP] {sido} {sgg}")
                skip += 1
                continue

            print(f"\n  [{sido} {sgg}]")
            s_did, s_title = search_dataset(page, sido, sgg)
            if not s_did:
                print(f"  [NOTFOUND] {sgg}")
                row = {
                    "sido": sido, "sigungu": sgg, "dataset_id": "",
                    "filename": "", "data_modified": "",
                    "downloaded_at": today, "status": "not_found",
                }
                fail += 1
            else:
                ok, fname, modified = download_by_id(page, s_did, sgg)
                row = {
                    "sido": sido, "sigungu": sgg, "dataset_id": s_did,
                    "filename": fname, "data_modified": modified,
                    "downloaded_at": today,
                    "status": "ok" if ok else "fail_download",
                }
                if ok: success += 1
                else: fail += 1

            if key in done_map:
                for r in meta_rows:
                    if r["sido"] == sido and r["sigungu"] == sgg:
                        r.update(row)
                        break
            else:
                meta_rows.append(row)
                done_map[key] = row
            save_metadata(meta_rows)
            time.sleep(1.5)

        ctx.close()
        browser.close()

    print(f"\n{'='*60}")
    print(f"완료: 성공={success}  실패/미발견={fail}  스킵={skip}")
    final_ok = sum(1 for r in meta_rows if r["status"] in ("ok", "ok_via_aggregate"))
    final_fail = sum(1 for r in meta_rows if r["status"] in ("not_found", "fail_download"))
    print(f"전체: ok={final_ok}  미수집={final_fail}")
    print(f"메타데이터: {METADATA_CSV}")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
