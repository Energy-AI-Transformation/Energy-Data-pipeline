"""공공데이터포털 '전국태양광발전소전기사업허가정보표준데이터'(15107742) 기관별 CSV 전량 다운로드.

키 없이 웹 경로로 받는다:
  stdFileList.do (기관별 파일 목록, 페이지) → selectDpkDetailInfo.do (파일 ID·수정일·행 수)
  → cmm/cmm/fileDownload.do (CSV)

실행: uv run python -m pipeline.fetch_data.pv_facility.download_standard [--out data/pv_facility/standard/YYYYMMDD]
결과: <out>/*.csv + <out>/_manifest.csv (기관·수정일·행 수·파일명)
"""
import argparse
import csv
import html
import re
import time
from datetime import date
from pathlib import Path
from urllib.parse import unquote

import requests

BASE = "https://www.data.go.kr"
PK = "15107742"
REFERER = f"{BASE}/data/{PK}/standard.do"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
SLEEP = 0.5


def text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def list_page(s: requests.Session, page: int) -> tuple[list[str], int]:
    r = s.get(f"{BASE}/tcs/dss/stdFileList.do",
              params={"publicDataPk": PK, "searchKeyword2": "", "pageIndex": page},
              headers={"X-Requested-With": "XMLHttpRequest"})
    r.raise_for_status()
    pks = re.findall(r'data-public-pk="([^"]+)"', r.text)
    last = max([int(p) for p in re.findall(r"fn_page(?:Click)?\((\d+)\)", r.text)] + [page])
    return pks, last


def detail(s: requests.Session, dpk: str) -> dict:
    r = s.post(f"{BASE}/tcs/dss/selectDpkDetailInfo.do", data={"publicDataDetailPk": dpk},
               headers={"X-Requested-With": "XMLHttpRequest"})
    r.raise_for_status()
    m = re.search(r"fn_fileDataDown\('\d+',\s*'[^']*',\s*'(FILE_\d+)',\s*'(\d+)'", r.text)
    t = text(r.text)
    pick = lambda pat: (re.search(pat, t) or [None, ""])[1]
    return {
        "detail_pk": dpk,
        "org": pick(r"제공기관 (.+?) 관리부서명"),
        "modified": pick(r"수정일 (\d{4}-\d{2}-\d{2})"),
        "registered": pick(r"등록일 (\d{4}-\d{2}-\d{2})"),
        "rows": pick(r"전체 행 수 ([\d,]+)").replace(",", ""),
        "atch_file_id": m.group(1) if m else "",
        "file_sn": m.group(2) if m else "",
    }


def download(s: requests.Session, info: dict, out: Path) -> str:
    r = s.get(f"{BASE}/cmm/cmm/fileDownload.do",
              params={"atchFileId": info["atch_file_id"], "fileDetailSn": info["file_sn"]}, timeout=120)
    r.raise_for_status()
    cd = r.headers.get("Content-Disposition", "")
    name = unquote(re.search(r'filename="?([^";]+)', cd).group(1)) if "filename" in cd else f"{info['org']}.csv"
    name = name.replace("/", "_")
    (out / name).write_bytes(r.content)
    return name


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("data/pv_facility/standard") / date.today().strftime("%Y%m%d"))
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Referer": REFERER})
    s.get(REFERER).raise_for_status()  # 세션 쿠키

    pks, last, page = [], 1, 1
    while page <= last:
        got, last = list_page(s, page)
        pks += got
        page += 1
        time.sleep(SLEEP)
    pks = list(dict.fromkeys(pks))
    print(f"목록 {len(pks)}건 ({last}페이지)")

    rows = []
    for i, dpk in enumerate(pks, 1):
        info = detail(s, dpk)
        time.sleep(SLEEP)
        try:
            info["file"] = download(s, info, args.out) if info["atch_file_id"] else ""
            info["status"] = "ok" if info["file"] else "no_file_id"
        except requests.RequestException as e:
            info["file"], info["status"] = "", f"error:{type(e).__name__}"
        rows.append(info)
        print(f"[{i}/{len(pks)}] {info['status']} {info['org']} 수정 {info['modified']} 행 {info['rows']}")
        time.sleep(SLEEP)

    with (args.out / "_manifest.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"완료: ok {sum(r['status'] == 'ok' for r in rows)}/{len(rows)} → {args.out}")


if __name__ == "__main__":
    main()
