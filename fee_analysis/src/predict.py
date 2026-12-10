"""신축 단지 예상 관리비 (최종 모델: LightGBM) → mart_prediction, 유사단지 → mart_similar
[B9] 2026-11-26 XGBoost → 랜덤포레스트, 2026-12-10 랜덤포레스트 → LightGBM.
     4개 모델 홀드아웃 비교(analysis/newbuild_holdout_4models.py, random_state=0)에서 오차율이 가장 낮음
     (LightGBM 10.9%, 랜덤포레스트 11.3%, XGBoost 12.4%, 다중회귀 15.5%)

실행:  python src/predict.py            (load_db.py → knn.py 다음에)
      python src/predict.py --no-db    (DB 저장 없이 결과만)

1. 학습: 관리비 이력이 있는 분석 단지, 입주 전에도 알 수 있는 변수 8개 (건축연령 포함), y = log(㎡당 공용관리비)
2. 예측 범위: 건축 5년 이내 단지의 교차검증 결과에서 (실제/예측) 비율의 10~90% 구간을 예측값에 곱함
3. 근거 단지: Gower 거리로 신축과 가장 비슷한 기존 단지 10곳 (knn.py 와 같은 방식)
출력: outputs/newbuild_predictions.csv, outputs/newbuild_feature_importance.csv
"""
from __future__ import annotations

import sys
from datetime import datetime

import numpy as np
import pandas as pd
import lightgbm as lgb
from sklearn.model_selection import KFold
from sqlalchemy import text

import config as cfg
from db import complex_keys, engine
from pred_data import Design, Y_COL, gower_neighbors, load_new, load_train

MODEL_NAME = "LightGBM(입주 전 변수 8개)"
VERSION = "lgbm_new_v1"
KNN_VERSION = "knn_new_v1"


def final_model():
    """[B9] 최종 모델. 설정은 analysis/newbuild_holdout_4models.py의 LightGBM과 같음 (모델 비교 때와 같은 조건)"""
    return lgb.LGBMRegressor(n_estimators=600, learning_rate=0.03, num_leaves=31, min_child_samples=20,
                             subsample=0.8, subsample_freq=1, colsample_bytree=0.8, verbose=-1, random_state=0)


def cv_ratios(df: pd.DataFrame, repeats: int = 3) -> np.ndarray:
    """교차검증 예측 (원 단위, 반복 평균)"""
    y = np.log(df[Y_COL].to_numpy())
    acc = []
    for seed in range(1, repeats + 1):
        p = np.zeros(len(df))
        for tr, te in KFold(cfg.CV_FOLDS, shuffle=True, random_state=seed).split(df):
            d = Design(df.iloc[tr])
            m = final_model().fit(d.dummies(df.iloc[tr]), y[tr])
            p[te] = m.predict(d.dummies(df.iloc[te]))
        acc.append(p)
    return np.exp(np.mean(acc, axis=0))


def main():
    no_db = "--no-db" in sys.argv
    train, new = load_train(), load_new()
    if new.empty:
        print("신축 단지가 없어요. data/newbuild_complexes.csv 를 넣고 load_db.py 를 먼저 실행하세요.")
        return
    y = train[Y_COL].to_numpy()

    # 1) 검증: 5년 이내 단지 기준 오차율·범위
    oof = cv_ratios(train)
    young = train["building_age"].to_numpy() <= cfg.PRED_YOUNG
    ratio = y[young] / oof[young]
    q_lo, q_hi = np.quantile(ratio, cfg.PRED_INTERVAL)
    err_young = np.median(np.abs(oof[young] - y[young]) / y[young]) * 100
    err_all = np.median(np.abs(oof - y) / y) * 100
    bias_young = np.median((oof[young] - y[young]) / y[young]) * 100

    # 2) 최종 학습 → 신축 예측
    design = Design(train)
    model = final_model().fit(design.dummies(train), np.log(y))
    pred = np.exp(model.predict(design.dummies(new)))
    new = new.assign(pred_fee_m2=pred, pred_low=pred * q_lo, pred_high=pred * q_hi)

    # 3) 근거 단지 10곳
    idx, dist = gower_neighbors(train, new, k=cfg.KNN_K)
    nb_fee = y[idx]
    new["유사단지_중앙값"] = np.median(nb_fee, axis=1)
    new["유사단지_범위"] = [f"{a:,.0f}~{b:,.0f}" for a, b in zip(nb_fee.min(1), nb_fee.max(1))]
    new["유사단지"] = [", ".join(train["complex_name"].to_numpy()[r][:5]) + " …" for r in idx]

    # 출력
    lo_p, hi_p = (int(v * 100) for v in cfg.PRED_INTERVAL)
    print(f"학습 {len(train):,}개 단지 / 신축 {len(new)}개")
    print(f"검증 ({cfg.PRED_YOUNG}년 이내 {young.sum()}개): 중앙 오차율 {err_young:.1f}%, 편향 {bias_young:+.1f}% "
          f"| 전체 {err_all:.1f}%")
    print(f"예측 범위: 예측값 × {q_lo:.3f} ~ × {q_hi:.3f} ({lo_p}~{hi_p}%)\n")
    show = new[["complex_code", "complex_name", "households", "pred_fee_m2", "pred_low", "pred_high",
                "유사단지_중앙값"]].sort_values("pred_fee_m2")
    print(show.round(0).to_string(index=False))

    cfg.OUT.mkdir(exist_ok=True)
    new.drop(columns=["elevator_100"]).round(1).to_csv(
        cfg.OUT / "newbuild_predictions.csv", index=False, encoding="utf-8-sig")
    imp = pd.Series(model.feature_importances_, index=design.dummies(train).columns)
    grouped = imp.groupby(lambda c: next((v for v in cfg.PRED_CAT if c.startswith(v + "_")), c)).sum()
    grouped.rename(index=cfg.PRED_LABEL).sort_values(ascending=False).round(4).to_csv(
        cfg.OUT / "newbuild_feature_importance.csv", header=["importance"], encoding="utf-8-sig")

    if no_db:
        return
    now = datetime.now()
    metric = f"{cfg.PRED_YOUNG}년 이내 단지 교차검증 중앙 오차율"
    with engine().begin() as con:
        con.execute(text("DELETE FROM mart_prediction"))
        con.execute(text("""INSERT INTO mart_prediction VALUES
            (:k, :p, :lo, :hi, :lvl, :mn, :mv, :em, :ev, :n, :t)"""),
            [dict(k=int(r.complex_key), p=float(r.pred_fee_m2), lo=float(r.pred_low), hi=float(r.pred_high),
                  lvl=f"{lo_p}~{hi_p}%", mn=MODEL_NAME, mv=VERSION, em=metric, ev=float(err_young),
                  n=len(train), t=now) for r in new.itertuples()])
        key = complex_keys(con)
        codes = train["complex_code"].to_numpy()
        con.execute(text("DELETE FROM mart_similar WHERE model_version = :v"), dict(v=KNN_VERSION))
        con.execute(text("INSERT INTO mart_similar VALUES (:c, :r, :n, :d, :v)"),
                    [dict(c=int(new["complex_key"].iat[i]), r=j + 1, n=key[codes[idx[i, j]]],
                          d=float(dist[i, j]), v=KNN_VERSION)
                     for i in range(len(new)) for j in range(idx.shape[1])])
        con.execute(text("DELETE FROM mart_model_metric WHERE model_version = :v"), dict(v=VERSION))
        con.execute(text("INSERT INTO mart_model_metric VALUES (:v, :m, :x)"),
                    [dict(v=VERSION, m=m_, x=float(x)) for m_, x in {
                        "n_train": len(train), "n_young": int(young.sum()),
                        "err_young_pct": err_young, "bias_young_pct": bias_young, "err_all_pct": err_all,
                        "interval_low_ratio": q_lo, "interval_high_ratio": q_hi}.items()])
    print(f"\nmart_prediction {len(new)}행, mart_similar(신축) {len(new) * cfg.KNN_K}행 적재")


if __name__ == "__main__":
    main()
