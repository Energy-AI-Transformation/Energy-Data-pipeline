from __future__ import annotations

import re
from typing import List

import pandas as pd

from pipeline.fetch_data.common.koen import read_csv_flexible  # noqa: F401  (기존 소비자 호환 재-export)


def hour_columns(df: pd.DataFrame) -> List[str]:
    # 예: "1시 발전량(KWh)" / "10시 발전량(KWh)" 등
    cols = [c for c in df.columns if re.search(r"^\d+\s*시\s*발전량", c)]
    return cols


def extract_hour(col: str) -> int:
    m = re.search(r"^(\d+)\s*시", col)
    if not m:
        raise ValueError(f"시간 컬럼 파싱 실패: {col}")
    return int(m.group(1))
