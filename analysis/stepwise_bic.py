"""관리비(공용관리비_전용당_median) 회귀 변수선택
- 13개 core 변수는 고정(AIC/BIC 테스트 안 함)
- 나머지 후보 8개를 forward stepwise로 하나씩 추가, BIC 줄어드는 것만 채택
"""
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm
import statsmodels.formula.api as smf

BASE = Path(__file__).resolve().parent.parent  # 저장소 루트
IN_FILE = BASE / "data" / "complex_analysis_dataset_imputed.csv"

TARGET = "공용관리비_전용당_median"

CORE_NUMERIC = [
    "세대수", "세대당_평균전용면적", "건축연령", "최고층수",
    "관리인원_100세대당", "경비인원_100세대당", "청소인원_100세대당",
    "승강기_100세대당", "주차대수_100세대당",
]
CORE_CATEGORICAL = ["단지유형", "난방방식", "복도유형", "관리방식"]

CANDIDATE_NUMERIC = ["CCTV대수", "지상전기차충전기수", "지하전기차충전기수", "수전용량"]
CANDIDATE_CATEGORICAL = ["분양형태", "건물구조", "급수방식", "생활폐기물처리방법"]


def safe_name(c):
    return c.replace("(", "_").replace(")", "_").replace("+", "_").replace(" ", "_")


def main():
    df = pd.read_csv(IN_FILE, low_memory=False)
    use = df[df["분석사용"] == True].copy()

    use["세대수_log"] = np.log(use["세대수"])

    all_cols = CORE_NUMERIC + CORE_CATEGORICAL + CANDIDATE_NUMERIC + CANDIDATE_CATEGORICAL + [TARGET]
    missing = [c for c in all_cols if c not in use.columns]
    if missing:
        print("데이터셋에 없는 컬럼:", missing)
        return

    rename = {c: safe_name(c) for c in use.columns}
    use = use.rename(columns=rename)
    TARGET_S = safe_name(TARGET)
    CORE_NUMERIC_S = [c if c != "세대수" else "세대수_log" for c in CORE_NUMERIC]
    CORE_NUMERIC_S = [safe_name(c) for c in CORE_NUMERIC_S]
    CORE_CATEGORICAL_S = [safe_name(c) for c in CORE_CATEGORICAL]
    CANDIDATE_NUMERIC_S = [safe_name(c) for c in CANDIDATE_NUMERIC]
    CANDIDATE_CATEGORICAL_S = [safe_name(c) for c in CANDIDATE_CATEGORICAL]

    def term(c, is_cat):
        return f"C({c})" if is_cat else c

    core_terms = [term(c, False) for c in CORE_NUMERIC_S] + [term(c, True) for c in CORE_CATEGORICAL_S]
    candidates = [(c, False) for c in CANDIDATE_NUMERIC_S] + [(c, True) for c in CANDIDATE_CATEGORICAL_S]

    base_formula = f"{TARGET_S} ~ " + " + ".join(core_terms)
    base_model = smf.ols(base_formula, data=use).fit()
    print("=== Base model (core 13개) ===")
    print("AIC:", round(base_model.aic, 1), " BIC:", round(base_model.bic, 1), " R2:", round(base_model.rsquared, 4))
    print()

    current_terms = core_terms[:]
    current_bic = base_model.bic
    remaining = candidates[:]
    selected = []

    print("=== Forward stepwise (BIC 기준) ===")
    while remaining:
        best = None
        for c, is_cat in remaining:
            trial_terms = current_terms + [term(c, is_cat)]
            formula = f"{TARGET_S} ~ " + " + ".join(trial_terms)
            try:
                m = smf.ols(formula, data=use).fit()
            except Exception as e:
                print(f"  {c}: 적합 실패 ({e})")
                continue
            if best is None or m.bic < best[1]:
                best = (c, m.bic, is_cat, m)
        if best is None:
            break
        c, bic, is_cat, m = best
        if bic < current_bic:
            current_terms.append(term(c, is_cat))
            current_bic = bic
            selected.append(c)
            remaining = [(cc, ic) for cc, ic in remaining if cc != c]
            print(f"  + {c:<20} BIC {round(bic,1)} (개선)")
        else:
            print(f"  중단: 남은 후보 중 BIC 개선 없음 (최선={c}, BIC={round(bic,1)} >= 현재 {round(current_bic,1)})")
            break

    print()
    print("채택된 후보:", selected if selected else "없음")
    print()
    final_formula = f"{TARGET_S} ~ " + " + ".join(current_terms)
    final_model = smf.ols(final_formula, data=use).fit()
    print("=== 최종 모델 ===")
    print("AIC:", round(final_model.aic, 1), " BIC:", round(final_model.bic, 1), " R2:", round(final_model.rsquared, 4),
          " adj R2:", round(final_model.rsquared_adj, 4))
    print()
    print(final_model.summary())


if __name__ == "__main__":
    main()
