"""결정요인 회귀 (OLS, 최종 13개 변수) → 진단 → mart_factor 적재

실행:  python src/regression.py
- y = log(공용관리비_전용당_median), 결측 대체본(complex_analysis_dataset_imputed.csv) 사용
- 변수 선택은 analysis/stepwise_bic.py 결과를 쓰고, 여기서는 최종 모델만 적합·검증
출력: outputs/reg_coef.csv, outputs/reg_metrics.csv, outputs/reg_residuals.png
"""
from __future__ import annotations
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import statsmodels.formula.api as smf
from sklearn.model_selection import RepeatedKFold
from statsmodels.stats.diagnostic import het_breuschpagan
from statsmodels.stats.outliers_influence import variance_inflation_factor

import config as cfg
from sqlalchemy import text

from db import engine

VERSION = "ols13_v1"
cfg.setup_korean_font()


def load() -> pd.DataFrame:
    df = pd.read_csv(cfg.IMPUTED_FILE, dtype={cfg.ID: str})
    df = df[df[cfg.USE].astype(str).isin(["1", "True", "1.0"])].reset_index(drop=True).copy()
    df["y"] = np.log(df[cfg.Y])
    for c in cfg.REG_LOG1P:
        df[f"log_{c}"] = np.log1p(df[c])
    return df


def formula() -> str:
    terms = [f"Q('{c}')" for c in cfg.REG_NUM] + [f"Q('log_{c}')" for c in cfg.REG_LOG1P] \
          + [f"C(Q('{c}'))" for c in cfg.REG_CAT]
    return "y ~ " + " + ".join(terms)


def repeated_cv(df: pd.DataFrame) -> np.ndarray:
    """변수 고정 반복 CV"""
    scores = []
    for tr, te in RepeatedKFold(n_splits=cfg.CV_FOLDS, n_repeats=cfg.CV_REPEATS,
                                random_state=cfg.SEED).split(df):
        m = smf.ols(formula(), df.iloc[tr]).fit()
        pred = m.predict(df.iloc[te])
        yt = df["y"].iloc[te]
        scores.append(1 - ((yt - pred) ** 2).sum() / ((yt - yt.mean()) ** 2).sum())
    return np.array(scores)


def vif_numeric(df: pd.DataFrame) -> pd.Series:
    cols = cfg.REG_NUM + [f"log_{c}" for c in cfg.REG_LOG1P]
    X = df[cols].assign(const=1.0).to_numpy()
    return pd.Series([variance_inflation_factor(X, i) for i in range(len(cols))], index=cols)


def coef_table(ols, hc3) -> pd.DataFrame:
    t = pd.DataFrame({"coef": ols.params, "se_ols": ols.bse, "p_ols": ols.pvalues,
                      "se_hc3": hc3.bse, "p_hc3": hc3.pvalues})
    t["pct_effect"] = (np.exp(t["coef"]) - 1) * 100
    t["유의성_변화"] = np.where((t.p_ols < .05) != (t.p_hc3 < .05), "바뀜", "")
    return t.drop(index="Intercept")


def parse_term(term: str) -> tuple[str, str]:
    if term.startswith("C(Q("):
        var = term.split("'")[1]
        return var, "dummy"
    var = term.split("'")[1]
    return (var[4:], "log1p") if var.startswith("log_") else (var, "none")


def residual_plot(ols):
    fig, ax = plt.subplots(1, 2, figsize=(10, 4))
    ax[0].scatter(ols.fittedvalues, ols.resid, s=4, alpha=.4)
    ax[0].axhline(0, color="k", lw=.8)
    ax[0].set(xlabel="예측값 (log)", ylabel="잔차", title="예측값 vs 잔차")
    import scipy.stats as st
    st.probplot(ols.resid, plot=ax[1]); ax[1].set_title("잔차 Q-Q")
    fig.tight_layout(); fig.savefig(cfg.OUT / "reg_residuals.png", dpi=130); plt.close(fig)


def save_db(tab: pd.DataFrame, metrics: dict):
    rows = []
    for term, r in tab.iterrows():
        var, tr = parse_term(term)
        rows.append(dict(t=term, v=var, tr=tr, c=float(r.coef), pe=float(r.pct_effect),
                         se=float(r.se_hc3), p=float(r.p_hc3), ver=VERSION))
    with engine().begin() as con:
        con.execute(text("DELETE FROM mart_factor"))
        con.execute(text("INSERT INTO mart_factor VALUES (:t, :v, :tr, :c, :pe, :se, :p, :ver)"), rows)
        con.execute(text("DELETE FROM mart_model_metric WHERE model_version = :v"), dict(v=VERSION))
        con.execute(text("INSERT INTO mart_model_metric VALUES (:ver, :m, :val)"),
                    [dict(ver=VERSION, m=k, val=float(v)) for k, v in metrics.items()])


def main():
    df = load()
    ols = smf.ols(formula(), df).fit()
    hc3 = smf.ols(formula(), df).fit(cov_type="HC3")
    bp_lm, bp_p, _, _ = het_breuschpagan(ols.resid, ols.model.exog)
    cv = repeated_cv(df)
    vif = vif_numeric(df)
    tab = coef_table(ols, hc3)

    metrics = {"n": ols.nobs, "adj_R2": ols.rsquared_adj, "BIC": ols.bic,
               "CV_R2_mean": cv.mean(), "CV_R2_sd": cv.std(),
               "VIF_max": vif.max(), "BP_pvalue": bp_p,
               "resid_skew": pd.Series(ols.resid).skew(),
               "유의성_바뀐_항": int((tab["유의성_변화"] == "바뀜").sum())}
    print("결정요인 회귀 (13개 변수)")
    for k, v in metrics.items():
        print(f"  {k}: {v:,.4f}" if isinstance(v, float) else f"  {k}: {v}")
    print("\n수치형 VIF:\n" + vif.round(2).to_string())
    print("\nHC3에서 유의성(0.05)이 바뀐 항:")
    print(tab.loc[tab["유의성_변화"] == "바뀜", ["coef", "p_ols", "p_hc3"]].round(4).to_string()
          if metrics["유의성_바뀐_항"] else "  없음")

    cfg.OUT.mkdir(exist_ok=True)
    tab.to_csv(cfg.OUT / "reg_coef.csv", encoding="utf-8-sig")
    pd.Series(metrics).to_csv(cfg.OUT / "reg_metrics.csv", encoding="utf-8-sig", header=["값"])
    residual_plot(ols)
    if "--no-db" not in sys.argv:
        save_db(tab, metrics)
        print(f"\nmart_factor 적재: {len(tab)}행")


if __name__ == "__main__":
    main()
