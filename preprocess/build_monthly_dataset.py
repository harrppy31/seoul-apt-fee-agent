# -*- coding: utf-8 -*-
"""DB 적재(fact_fee)용 월별 전처리 데이터셋 생성.
- fee_monthly_flagged.csv(월별 원자료 + QA플래그)와 complex_analysis_dataset_imputed.csv(단지별
  정제 구조변수)를 단지코드 기준으로 조인해서 '단지 x 월' grain의 데이터셋을 만든다.
- 관리비/㎡ 분모 규칙은 denom_rule.py를 공유한다(단지 파일들과 동일 규칙 보장).
- 분모면적/분모출처/분모확인필요 3개 컬럼을 추가한다.
"""
from pathlib import Path
import sys
import numpy as np
import pandas as pd
import warnings
warnings.filterwarnings("ignore")

sys.path.insert(0, str(Path(__file__).parent))
from denom_rule import build_denom_table, load_recompute_area

BASE = Path(__file__).resolve().parent.parent  # 저장소 루트
DATA = BASE / "data"

MONTHLY_IN = DATA / "fee_monthly_flagged.csv"
COMPLEX_IN = DATA / "complex_analysis_dataset_imputed.csv"
OUT_FILE = DATA / "complex_monthly_dataset_imputed.csv"

ITEM_COLS = ["인건비", "제사무비", "제세공과금", "피복비", "교육훈련비", "차량유지비", "그밖의부대비용",
             "청소비", "경비비", "소독비", "승강기유지비", "지능형네트워크유지비",
             "수선비", "시설유지비", "안전점검비", "재해예방비", "위탁관리수수료"]

MONTHLY_COLS = (
    ["kaptCode", "발생년월(YYYYMM)", "공용관리비(합계)", "일반관리비(합계)", "수선유지비(합계)",
     "privArea", "항목합", "status", "is_mismatch", "is_outlier", "all_zero",
     "has_negative", "in_recent12"]
    + ITEM_COLS
)


def to_num(s):
    return pd.to_numeric(s.astype(str).str.replace(",", "", regex=False), errors="coerce")


def main():
    complex_info_raw = pd.read_csv(DATA / "complex_analysis_dataset.csv", low_memory=False)
    denom_table = build_denom_table(complex_info_raw)
    recompute_area = load_recompute_area()
    # 단지 파일에서 이미 확정된 "그 단지의 대표 분모"(결측 없는 달들로 집계된 값) — 같은 단지는
    # 항상 같은 분모를 써야 하므로, 월별 결측을 메울 때 면적정보가 아니라 이 값을 우선 쓴다
    complex_denom = complex_info_raw.set_index("단지코드")["분모면적"]

    monthly = pd.read_csv(MONTHLY_IN, usecols=MONTHLY_COLS, low_memory=False)
    monthly["privArea"] = to_num(monthly["privArea"])
    monthly = monthly.rename(columns={"kaptCode": "단지코드", "발생년월(YYYYMM)": "발생년월"})

    # 단지별로 privArea가 "한 번이라도" 있는지(전체 기간 기준) — 이게 전혀 없을 때만 면적정보를 씀
    has_any_priv = monthly.groupby("단지코드")["privArea"].apply(lambda s: s.notna().any())

    monthly = monthly.merge(denom_table, on="단지코드", how="left")
    monthly["단지대표분모"] = monthly["단지코드"].map(complex_denom)
    monthly["재계산값"] = monthly["단지코드"].map(recompute_area)
    monthly["privArea_있음"] = monthly["단지코드"].map(has_any_priv)

    # 분모 결정
    # 1) fixed 모드(2배보정/실거래판정-전용면적합계): 항상 고정값
    # 2) 그 외(privArea 모드): 그 달 privArea가 있으면 그대로, 없으면
    #    - 단지에 privArea가 한 번이라도 있었다면 -> 단지대표분모(같은 단지는 분모 통일)
    #    - 단지에 privArea가 아예 없었다면 -> 재계산값(면적정보)
    denom = np.where(monthly["분모_모드"] == "fixed", monthly["분모_고정값"], monthly["privArea"])
    denom = pd.Series(denom, index=monthly.index)

    need_fill = denom.isna() & (monthly["분모_모드"] != "fixed")
    fill_with_repr = need_fill & monthly["privArea_있음"]
    fill_with_area_info = need_fill & ~monthly["privArea_있음"]

    denom = denom.where(~fill_with_repr, monthly["단지대표분모"])
    denom = denom.where(~fill_with_area_info, monthly["재계산값"])
    monthly["관리비_분모_면적"] = denom

    # privArea가 단지 안에서 한 번도 없어서 면적정보로 채운 경우만 출처 라벨을 "면적정보"로 변경.
    # 단지대표분모로 메운 경우는 "같은 단지의 원래 분모를 썼을 뿐"이라 기존 라벨(privArea/실거래판정) 유지.
    monthly.loc[fill_with_area_info, "분모출처"] = "면적정보"

    monthly["공용관리비_전용당"] = monthly["항목합"] / monthly["관리비_분모_면적"]
    for c in ITEM_COLS:
        monthly[f"{c}_전용당"] = monthly[c] / monthly["관리비_분모_면적"]

    monthly = monthly.rename(columns={"관리비_분모_면적": "분모면적"})
    monthly = monthly.drop(columns=["분모_모드", "분모_고정값", "재계산값", "단지대표분모", "privArea_있음", "단지명"])

    complex_info = pd.read_csv(COMPLEX_IN, low_memory=False)
    y_like = [c for c in complex_info.columns
              if c == "대표값_개월수" or c.startswith("공용관리비_전용당") or c.endswith("_전용당_median")
              or c in ("분모면적", "분모출처", "분모확인필요")]
    struct_cols = [c for c in complex_info.columns if c not in y_like]

    merged = monthly.merge(complex_info[struct_cols], on="단지코드", how="left")

    front = ["단지코드", "단지명"]
    merged = merged[front + [c for c in merged.columns if c not in front]]
    merged = merged.sort_values(["발생년월", "단지코드"]).reset_index(drop=True)

    merged.to_csv(OUT_FILE, index=False, encoding="utf-8-sig")
    print("saved:", OUT_FILE, merged.shape)
    print("단지 수:", merged["단지코드"].nunique())
    print("월 범위:", merged["발생년월"].min(), "~", merged["발생년월"].max())
    print("분석사용=True 단지의 행 수:", merged[merged["분석사용"] == True].shape[0])
    print("\n분모출처 분포:")
    print(merged["분모출처"].value_counts(dropna=False))
    print("\n분모확인필요=1 행 수:", (merged["분모확인필요"] == 1).sum())
    print("공용관리비_전용당 결측:", merged["공용관리비_전용당"].isna().sum())


if __name__ == "__main__":
    main()
