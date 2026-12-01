"""지자체가 표준데이터와 별도로 올린 태양광 허가 '파일데이터' 검색·다운로드 (공공데이터포털, 키 불필요).

1) search : 키워드별 파일데이터 검색 결과 전 페이지 → <out>/_candidates.csv (id·제목·기관·수정일)
2) download: 후보 중 keep=1 인 것만 받는다. 데이터셋 페이지 → selectFileDataDownload.do → fileDownload.do

실행:
  uv run python -m pipeline.fetch_data.pv_facility.download_local search
  uv run python -m pipeline.fetch_data.pv_facility.download_local download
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
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
KEYWORDS = ["태양광 허가", "태양광발전", "태양광 발전소", "전기사업 허가", "발전사업 허가", "신재생에너지 발전"]
SLEEP = 0.5
# 제목에 '태양광' 또는 '발전사업/전기사업 허가' 가 있어야 후보로 본다. 보조금·지원사업·공공시설 설치 등은 keep=0 으로 둔다.
KEEP = re.compile(r"태양광|태앙광|발전사업|전기사업|신재생에너지발전|신재생에너지산업")
DROP = re.compile(r"매매|거래|양수|개발행위|사업부지|보조금|지원사업|주택지원|보급사업|공공시설|공공기관|청사|학교|발전량|모니터링|민원|가로등|충전")


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s))).strip()


def search(s: requests.Session, out: Path) -> None:
    found: dict[str, dict] = {}
    for kw in KEYWORDS:
        page = 1
        while True:
            r = s.get(f"{BASE}/tcs/dss/selectDataSetList.do",
                      params={"keyword": kw, "dType": "FILE", "perPage": 40, "currentPage": page})
            r.raise_for_status()
            items = r.text.split('<div class="apply-result-item">')[1:]
            new = 0
            for it in items:
                m = re.search(r'href="/data/(\d+)/fileData\.do">(.*?)</a>', it, re.S)
                if not m or m.group(1) in found:
                    continue
                title = clean(m.group(2))
                org = clean((re.search(r"<strong>제공기관</strong>(.*?)</li>", it, re.S) or [None, ""])[1])
                mod = (re.search(r"<strong>수정일</strong>\s*([\d-]+)", it) or [None, ""])[1]
                keep = int(bool(KEEP.search(title)) and not DROP.search(title))
                found[m.group(1)] = {"id": m.group(1), "title": title, "org": org, "modified": mod, "keyword": kw, "keep": keep}
                new += 1
            print(f"{kw} p{page}: {len(items)}건 (신규 {new})")
            if len(items) < 40:
                break
            page += 1
            time.sleep(SLEEP)
    rows = sorted(found.values(), key=lambda r: (-r["keep"], r["org"]))
    with (out / "_candidates.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"후보 {len(rows)}건, keep {sum(r['keep'] for r in rows)}건 → {out / '_candidates.csv'}")


def download(s: requests.Session, out: Path) -> None:
    cands = [r for r in csv.DictReader((out / "_candidates.csv").open(encoding="utf-8-sig")) if r["keep"] == "1"]
    log = []
    for i, c in enumerate(cands, 1):
        status, name = "ok", ""
        try:
            page = s.get(f"{BASE}/data/{c['id']}/fileData.do")
            page.raise_for_status()
            m = re.search(r"fn_fileDataDown\('(\d+)',\s*'([^']+)',\s*'[^']*',\s*'(\d+)'", page.text)
            if not m:
                raise ValueError("다운로드 버튼 없음")
            meta = s.post(f"{BASE}/tcs/dss/selectFileDataDownload.do",
                          data={"publicDataDetailPk": m.group(2), "publicDataPk": m.group(1), "atchFileId": "",
                                "fileDetailSn": m.group(3), "publicDataTyCode": "PR0051"},
                          headers={"X-Requested-With": "XMLHttpRequest",
                                   "Referer": f"{BASE}/data/{c['id']}/fileData.do"}).json()
            if not meta.get("status"):
                raise ValueError(meta.get("error", "다운로드 거부"))
            r = s.get(f"{BASE}/cmm/cmm/fileDownload.do",
                      params={"atchFileId": meta["atchFileId"], "fileDetailSn": meta["fileDetailSn"]}, timeout=120)
            r.raise_for_status()
            cd = r.headers.get("Content-Disposition", "")
            name = unquote(re.search(r'filename="?([^";]+)', cd).group(1)) if "filename" in cd else f"{c['id']}.csv"
            name = f"{c['id']}_{name.replace('/', '_')}"
            (out / name).write_bytes(r.content)
        except (requests.RequestException, ValueError, KeyError) as e:
            status = f"error:{e}"[:120]
        log.append({**c, "file": name, "status": status})
        print(f"[{i}/{len(cands)}] {status[:40]} {c['org']} | {c['title']}")
        time.sleep(SLEEP)
    with (out / "_manifest.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(log[0]))
        w.writeheader()
        w.writerows(log)
    print(f"완료: ok {sum(r['status'] == 'ok' for r in log)}/{len(log)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["search", "download"])
    ap.add_argument("--out", type=Path, default=Path("data/pv_facility/local") / date.today().strftime("%Y%m%d"))
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Referer": f"{BASE}/index.do"})
    s.get(f"{BASE}/index.do").raise_for_status()
    (search if args.step == "search" else download)(s, args.out)


if __name__ == "__main__":
    main()
