"""중복 제거한 설비 수를 RE:Cloud 인허가 현황(시군구별 허가 건수)과 나란히 놓는다.

이름 대응(비교용, 데이터는 원문 그대로 둔다):
  - 인천 2026 구 개편: 제물포구·영종구 → 중구(동구 일부 포함), 서해구·검단구 → 서구 (RE:Cloud 는 옛 이름으로 집계)
  - 전주시 덕진구·완산구 → 전주시 (시 아래 구는 시로 묶는다)
  - 군위군: RE:Cloud 에 대구·경북 두 줄로 같은 값이 있어 대구 한 줄만 쓴다
자가용 공공시설(self_use=1)은 뺀다. 허가 대비 비율로 빠짐(<50%)·덜 묶임 의심(≥130%)을 표시한다.

실행: uv run python -m pipeline.fetch_data.pv_facility.compare_recloud --recloud <recloud_license_latest.csv> [--date 20261201]
결과: data/pv_facility/normalized/<date>/compare_recloud.csv
"""
import argparse
import csv
from collections import Counter
from pathlib import Path

from pipeline.fetch_data.pv_facility.dedupe import SIDO

ALIAS = {("인천", "제물포구"): ("인천", "중구"), ("인천", "영종구"): ("인천", "중구"),
         ("인천", "서해구"): ("인천", "서구"), ("인천", "검단구"): ("인천", "서구"),
         ("전북", "덕진구"): ("전북", "전주시"), ("전북", "완산구"): ("전북", "전주시"),
         ("경북", "군위군"): ("대구", "군위군")}


def short(s: str) -> str:
    return next((v for k, v in SIDO if s.startswith(k)), "")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recloud", type=Path, required=True)
    ap.add_argument("--date", default="20261201")
    a = ap.parse_args()
    d = Path("data/pv_facility/normalized") / a.date

    ref = {}
    for r in csv.DictReader(a.recloud.open(encoding="utf-8-sig")):
        k = (short(r["sido_name"]), r["query_name"].split()[0])
        if ALIAS.get(k, k) == k:
            ref[k] = r
    ours = Counter()
    std = Counter()
    for r in csv.DictReader((d / "facilities_dedup.csv").open(encoding="utf-8-sig")):
        if r["self_use"] == "1":
            continue
        k = (r["sido"], r["sgg"])
        k = ALIAS.get(k, k)
        ours[k] += 1
        std[k] += int(r["in_standard"])

    out = []
    for k, r in ref.items():
        permit, report = int(r["permit_cnt_total"]), int(r["report_cnt_total"])
        n = ours.get(k, 0)
        ratio = n / permit if permit else 0
        flag = "빠짐 의심" if permit >= 50 and ratio < 0.5 else "덜 묶임 의심" if permit >= 50 and ratio >= 1.3 else ""
        out.append({"sido": k[0], "sgg": k[1], "permit": permit, "report": report, "ours": n, "ours_in_standard": std.get(k, 0),
                    "ratio": round(ratio, 2), "flag": flag})
    unmatched = {f"{k[0]} {k[1]}": v for k, v in ours.items() if k not in ref}
    out.sort(key=lambda x: (x["flag"] == "", -x["permit"]))
    with (d / "compare_recloud.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    tp, to = sum(x["permit"] for x in out), sum(x["ours"] for x in out)
    print(f"허가 {tp:,} / 우리 {to:,} ({to / tp:.0%}) | 시군구 {len(out)} 중 빠짐 의심 "
          f"{sum(x['flag'] == '빠짐 의심' for x in out)}, 덜 묶임 의심 {sum(x['flag'] == '덜 묶임 의심' for x in out)}")
    print(f"RE:Cloud 와 안 맞는 시군구 {sum(unmatched.values()):,}행: {Counter(unmatched).most_common(8)}")


if __name__ == "__main__":
    main()
