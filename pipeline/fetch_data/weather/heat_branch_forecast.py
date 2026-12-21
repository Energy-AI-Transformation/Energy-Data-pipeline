"""지역난방 지사 격자의 단기예보(기온·습도·풍속)를 NAS CSV 에서 모아 parquet 하나로 NAS 에 적재한다.

원천 CSV 에는 하루치가 통째로 깨진 블록이 있다(day 라벨이 -971917344 이고 값이 전부 0, 또는 다른 날 자료).
깨진 날은 파일마다 달라서, 블록의 Start 날짜와 day 라벨이 다르면 버리고 같은 격자의 다른 동 파일로 메운다.
원천 시각은 UTC 라 +9h 해서 KST 로 저장한다.

실행: uv run python -m pipeline.fetch_data.weather.heat_branch_forecast
결과: nas-weather/열수요_단기예보/{short_term_forecast.parquet,branches.csv}
"""
import os
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

ROOT = Path("/mnt/nvme/weather-data")
NAS = ROOT / "nas-weather"
OUT = NAS / "열수요_단기예보"
# 좌표는 2026-12-18 에 한국지역난방공사 공식 주소로 검증(오차 0.3km 이내). 격자는 기상청 LCC 5km.
BRANCHES = {
    "고양": (37.645384, 126.799643, "57_128"), "삼송": (37.647917, 126.905148, "59_128"),
    "중앙": (37.544265, 126.916442, "59_126"), "강남": (37.493289, 127.095150, "62_125"),
    "판교": (37.393817, 127.103150, "62_123"), "분당": (37.365620, 127.146567, "63_122"),
    "용인": (37.315451, 127.089477, "62_121"), "광교": (37.298337, 127.057515, "61_121"),
    "수원": (37.256112, 127.067725, "61_120"), "동탄": (37.175769, 127.093036, "62_118"),
}
ELEMENTS = {"1시간기온": ("temp_c", -40, 45), "습도": ("humidity_pct", 1, 100), "풍속": ("wind_ms", 0, 60)}
FILES_PER_MONTH = 5  # 같은 격자라 값이 같다. 깨진 날을 메우고 다수결할 만큼만 읽는다.


def parse(path: Path, grid: str) -> pd.DataFrame:
    lines = path.read_text("euc-kr").splitlines()
    if not lines or not re.search(rf"location:\s*{grid}\s", lines[0] + " "):
        raise ValueError(f"격자가 다르다: {path}")
    rows, start = [], None
    for line in lines:
        if "Start" in line:
            start = re.search(r"Start\s*:\s*(\d{8})", line)[1]
            continue
        c = line.split(",")
        if len(c) == 4 and int(c[0]) == int(start[6:]):  # 라벨이 어긋난 블록은 버린다
            rows.append((start + c[1].strip(), int(c[2]), float(c[3])))
    return pd.DataFrame(rows, columns=["base", "lead", "v"])


def vote(df: pd.DataFrame) -> tuple[pd.DataFrame, int, int]:
    """(발표시각, 리드) 별 다수결. 동률이면 믿을 값이 없으므로 버린다. → (결과, 불일치 수, 동률로 버린 수)"""
    key = ["base", "lead"]
    n = df.groupby(key + ["v"]).size().rename("n").reset_index().sort_values("n", ascending=False, kind="stable")
    n["rank"] = n.groupby(key).cumcount()
    top = n[n["rank"] == 0].set_index(key)
    second = n[n["rank"] == 1].set_index(key)["n"].reindex(top.index).fillna(0)
    tie = top["n"] == second
    return top.loc[~tie, ["v"]].reset_index(), int((second > 0).sum()), int(tie.sum())


def build(branch: str) -> tuple[pd.DataFrame, list[str]]:
    lat, lon, grid = BRANCHES[branch]
    regions = pd.concat([pd.read_csv(ROOT / f, encoding="utf-8-sig", dtype=str)
                         for f in ("지역코드 copy.csv", "지역코드.csv")])
    dongs = regions[regions["ReqList_Last"] == grid][["Level1", "Level2", "Level3"]].drop_duplicates()
    wide, log = None, []
    for element, (col, lo, hi) in ELEMENTS.items():
        months: dict[str, list] = {}
        for d in dongs.itertuples(index=False):
            for f in (NAS / "단기예보").joinpath(*d, element).glob("*.csv"):
                months.setdefault(re.search(r"_(\d{6})", f.name)[1], []).append((f.stat().st_size, f))
        files = [f for fs in months.values() for _, f in sorted(fs, reverse=True)[:FILES_PER_MONTH]]
        raw = pd.concat([parse(f, grid) for f in files])
        ok = raw["v"].between(lo, hi)
        out, conflict, tie = vote(raw[ok])
        log.append(f"{branch} {element}: 파일 {len(files)}, 범위밖 {int((~ok).sum())}, 불일치 {conflict}, 동률제거 {tie}, 결과 {len(out)}")
        out = out.rename(columns={"v": col}).set_index(["base", "lead"])
        wide = out if wide is None else wide.join(out, how="outer")
    wide = wide.reset_index()
    issued = pd.to_datetime(wide["base"], format="%Y%m%d%H%M") + pd.Timedelta(hours=9)
    wide.insert(0, "branch", branch)
    wide.insert(1, "grid", grid)
    wide.insert(2, "issued_at_kst", issued)
    wide.insert(3, "target_at_kst", issued + pd.to_timedelta(wide["lead"], unit="h"))
    return wide.drop(columns="base").rename(columns={"lead": "lead_hours"}), log


def main():
    if not os.path.ismount(NAS):
        raise SystemExit(f"NAS 가 마운트되어 있지 않다: {NAS}")
    with ProcessPoolExecutor(6) as pool:
        results = list(pool.map(build, BRANCHES))
    for _, log in results:
        print("\n".join(log))
    df = pd.concat([r[0] for r in results]).sort_values(["branch", "issued_at_kst", "lead_hours"], ignore_index=True)
    assert not df.duplicated(["branch", "issued_at_kst", "lead_hours"]).any()
    OUT.mkdir(exist_ok=True)
    tmp = OUT / ".short_term_forecast.tmp"
    df.to_parquet(tmp, index=False)
    os.replace(tmp, OUT / "short_term_forecast.parquet")
    pd.DataFrame([(b, *v) for b, v in BRANCHES.items()], columns=["branch", "lat", "lon", "grid"]).to_csv(
        OUT / "branches.csv", index=False, encoding="utf-8-sig")
    print(len(df), "행 →", OUT)


if __name__ == "__main__":
    main()
