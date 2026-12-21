import pandas as pd

from pipeline.fetch_data.weather.heat_branch_forecast import parse, vote


def test_parse_drops_mislabelled_blocks(tmp_path):
    f = tmp_path / "a.csv"
    f.write_text(" format: day,hour,forecast,value  location:62_125 Start : 20230101 \n 1,0200,+6,1.0 \n"
                 " Start : 20230102 \n -971917344,0200,+6,0.0 \n Start : 20230103 \n 3,0500,+7,-2.0 \n", "euc-kr")
    assert parse(f, "62_125").values.tolist() == [["202301010200", 6, 1.0], ["202301030500", 7, -2.0]]


def test_vote_takes_majority_and_drops_ties():
    df = pd.DataFrame([("a", 6, 1.0), ("a", 6, 1.0), ("a", 6, 9.0), ("b", 6, 1.0), ("b", 6, 2.0), ("c", 6, 5.0)],
                      columns=["base", "lead", "v"])
    out, conflict, tie = vote(df)
    assert dict(zip(out["base"], out["v"])) == {"a": 1.0, "c": 5.0} and (conflict, tie) == (2, 1)
