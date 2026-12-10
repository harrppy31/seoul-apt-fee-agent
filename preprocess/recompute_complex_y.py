# -*- coding: utf-8 -*-
"""denom_rule.py의 분모 규칙으로 단지 파일(원본/imputed) 두 개의 Y값(공용관리비_전용당 계열)을
다시 계산하고, 분모면적/분모출처/분모확인필요 3개 컬럼을 추가한다."""
from pathlib import Path
import numpy as np
import pandas as pd
import sys
import warnings
warnings.filterwarnings("ignore")

sys.path.insert(0, str(Path(__file__).parent))
from denom_rule import build_denom_table, load_recompute_area

BASE = Path(__file__).resolve().parent.parent  # 저장소 루트
DATA = BASE / "data"

RAW_FULL = DATA / "seoul_raw_full.csv"
RECENT12_START, RECENT12_END = "202508", "202607"

ITEM_COLS = ["인건비", "제사무비", "제세공과금", "피복비", "교육훈련비", "차량유지비", "그밖의부대비용",
             "청소비", "경비비", "소독비", "승강기유지비", "지능형네트워크유지비",
             "수선비", "시설유지비", "안전점검비", "재해예방비", "위탁관리수수료"]


def to_num(s):
    return pd.to_numeric(s.astype(str).str.replace(",", "", regex=False), errors="coerce")


def compute_new_y(denom_table, recompute_area):
    """fee_monthly_flagged.csv를 다시 읽어 새 분모로 단지별 대표값(agg)을 재계산."""
    df = pd.read_csv(DATA / "fee_monthly_flagged.csv", low_memory=False)
    for c in ITEM_COLS:
        df[c] = to_num(df[c])
    df["항목합"] = df[ITEM_COLS].sum(axis=1, skipna=True)
    df["privArea"] = to_num(df["privArea"])

    use_rows = df[(df["status"] == "ok") & (df["is_outlier"] == 0) & (df["in_recent12"] == 1)].copy()
    use_rows = use_rows.merge(denom_table, left_on="kaptCode", right_on="단지코드", how="left")
    use_rows["재계산값"] = use_rows["단지코드"].map(recompute_area)

    # 분모 결정: fixed 모드면 고정값, 아니면 privArea(결측시 재계산값 보완)
    denom = np.where(use_rows["분모_모드"] == "fixed", use_rows["분모_고정값"], use_rows["privArea"])
    denom = pd.Series(denom, index=use_rows.index)
    denom = denom.where(denom.notna(), use_rows["재계산값"])
    use_rows["관리비_분모_면적"] = denom

    use_rows["per_area"] = use_rows["항목합"] / use_rows["관리비_분모_면적"]
    for c in ITEM_COLS:
        use_rows[f"{c}_per_area"] = use_rows[c] / use_rows["관리비_분모_면적"]

    agg = use_rows.groupby("kaptCode").agg(
        공용관리비_전용당_median=("per_area", "median"),
        공용관리비_전용당_p25=("per_area", lambda s: s.quantile(0.25)),
        공용관리비_전용당_p75=("per_area", lambda s: s.quantile(0.75)),
        대표값_개월수=("per_area", "count"),
        분모면적_대표값=("관리비_분모_면적", "median"),
    )
    for c in ITEM_COLS:
        agg[f"{c}_전용당_median"] = use_rows.groupby("kaptCode")[f"{c}_per_area"].median()
    return agg


def apply_to_file(path, denom_table, agg):
    df = pd.read_csv(path, low_memory=False)
    before_shape = df.shape

    y_cols = [c for c in df.columns if c == "대표값_개월수" or c.startswith("공용관리비_전용당")
              or c.endswith("_전용당_median")]
    df = df.drop(columns=[c for c in y_cols if c in df.columns])

    df = df.merge(agg, left_on="단지코드", right_index=True, how="left")
    df = df.merge(denom_table[["단지코드", "분모출처", "분모확인필요"]], on="단지코드", how="left")
    df = df.rename(columns={"분모면적_대표값": "분모면적"})

    # 분석사용 재판정: 대표값_개월수가 10 미만이면 기존처럼 제외사유에 반영
    if "제외사유" in df.columns:
        low_month = df["대표값_개월수"].fillna(0) < 10
        already_flagged = df["제외사유"].fillna("").str.contains("최근12개월10개월미만")
        newly_low = low_month & ~already_flagged
        df.loc[newly_low, "제외사유"] = df.loc[newly_low, "제외사유"].fillna("") + "최근12개월10개월미만;"
        no_longer_low = ~low_month & already_flagged
        df.loc[no_longer_low, "제외사유"] = df.loc[no_longer_low, "제외사유"].str.replace("최근12개월10개월미만;", "", regex=False)
        df["분석사용"] = df["제외사유"].fillna("") == ""

    assert df.shape[0] == before_shape[0], f"행 수 변경됨: {before_shape[0]} -> {df.shape[0]}"
    df.to_csv(path, index=False, encoding="utf-8-sig")
    print(f"saved: {path.name} {df.shape}  분석사용={df['분석사용'].sum() if '분석사용' in df.columns else 'NA'}")


def main():
    complex_raw = pd.read_csv(DATA / "complex_analysis_dataset.csv", low_memory=False)
    denom_table = build_denom_table(complex_raw)
    recompute_area = load_recompute_area()
    agg = compute_new_y(denom_table, recompute_area)

    print("분모출처 분포:")
    print(denom_table["분모출처"].value_counts())
    print("분모확인필요=1:", (denom_table["분모확인필요"] == 1).sum())
    print()

    apply_to_file(DATA / "complex_analysis_dataset.csv", denom_table, agg)
    apply_to_file(DATA / "complex_analysis_dataset_imputed.csv", denom_table, agg)


if __name__ == "__main__":
    main()
