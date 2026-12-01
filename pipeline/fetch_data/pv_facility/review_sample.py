"""중복 판정 표본 검증용 파일: 묶인 쌍 100개 + 같은 번지·비슷한 용량인데 안 묶인 쌍 100개.

판정 칸에 '같음/다름/모름' 을 적어 정확도를 낸다. 실행: uv run python -m pipeline.fetch_data.pv_facility.review_sample [--date 20261201]
결과: data/pv_facility/normalized/<date>/review_sample.csv
"""
import argparse
import csv
import random
from collections import defaultdict
from pathlib import Path

from pipeline.fetch_data.pv_facility.dedupe import cap_close, cap_val, parse_addr

FIELDS = ("source_org", "name", "jibun", "road", "capacity", "permit_date")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="20261201")
    ap.add_argument("--n", type=int, default=100)
    a = ap.parse_args()
    d = Path("data/pv_facility/normalized") / a.date
    rnd = random.Random(20261201)
    M = list(csv.DictReader((d / "facilities_members.csv").open(encoding="utf-8-sig")))
    by_fid = defaultdict(list)
    for r in M:
        by_fid[r["facility_id"]].append(r)

    merged = []
    for v in by_fid.values():
        if len(v) >= 2:
            x, y = rnd.sample(v, 2)
            merged.append(("묶임", x, y))
    merged = rnd.sample(merged, a.n)

    groups = defaultdict(list)
    for r in M:
        p = parse_addr(r["jibun"] or r["road"])
        if p["num"]:
            groups[(p["sido"], p["sgg"], p["dong"], p["num"])].append(r)
    near = []
    for g in groups.values():
        for i in range(len(g)):
            for j in range(i + 1, len(g)):
                x, y = g[i], g[j]
                cx, cy = cap_val(x["capacity"]), cap_val(y["capacity"])
                if (x["facility_id"] != y["facility_id"] and x["source_file"] != y["source_file"]
                        and cx is not None and cy is not None and cap_close(cx, cy)):
                    near.append(("안묶임", x, y))
    near = rnd.sample(near, min(a.n, len(near)))

    with (d / "review_sample.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["번호", "유형"] + [f"A_{c}" for c in FIELDS] + [f"B_{c}" for c in FIELDS] + ["판정(같음/다름/모름)", "메모"])
        for k, (kind, x, y) in enumerate(merged + near, 1):
            w.writerow([k, kind] + [x[c] for c in FIELDS] + [y[c] for c in FIELDS] + ["", ""])
    print(f"묶임 {len(merged)} + 안묶임 {len(near)} (후보 전체 {len(near) if len(near) < a.n else '100+'}) → {d / 'review_sample.csv'}")


if __name__ == "__main__":
    main()
