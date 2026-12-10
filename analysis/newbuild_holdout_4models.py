# -*- coding: utf-8 -*-
"""신축 예측 모델 4종 홀드아웃 비교 (보고서 6장·표1·표8의 수치)

- 테스트: 사용승인일 2021-07-01 이후 단지(최근 5년 이내 준공), 학습: 그 이전 단지
- 변수: 입주 전에도 알 수 있는 8개 (세대수, 세대당 평균전용면적, 평형 비율 3개, 건축연령, 단지유형, 시군구)
- y = log(㎡당 공용관리비), 평가는 원 단위로 되돌려 오차율 중앙값·MAE
- LightGBM은 서비스 모델(fee_analysis/src/predict.py)과 같은 설정
- 모든 모델 random_state=0

실행: python analysis/newbuild_holdout_4models.py   (data/complex_analysis_dataset_imputed.csv 필요)
"""
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder
from xgboost import XGBRegressor

BASE = Path(__file__).resolve().parent.parent
DATA_FILE = BASE / "data" / "complex_analysis_dataset_imputed.csv"

TARGET = "공용관리비_전용당_median"
NUM_COLS = ["세대수", "세대당_평균전용면적", "전용60이하세대수_비율",
            "전용60초과85이하세대수_비율", "전용85초과135이하세대수_비율", "건축연령"]
CAT_COLS = ["단지유형", "시군구"]
FEATS = NUM_COLS + CAT_COLS
CUTOFF = "20210701"

SEED = 0
MODELS = {
    "다중회귀": lambda s: LinearRegression(),
    "XGBoost": lambda s: XGBRegressor(n_estimators=300, random_state=s, verbosity=0),
    "LightGBM": lambda s: lgb.LGBMRegressor(n_estimators=600, learning_rate=0.03, num_leaves=31,
                                            min_child_samples=20, subsample=0.8, subsample_freq=1,
                                            colsample_bytree=0.8, verbose=-1, random_state=s),
    "RandomForest": lambda s: RandomForestRegressor(500, min_samples_leaf=3, n_jobs=-1, random_state=s),
}


def main():
    df = pd.read_csv(DATA_FILE, low_memory=False)
    use = df[df["분석사용"] == True].dropna(subset=FEATS + [TARGET, "사용승인일"]).copy()
    use["사용승인일"] = use["사용승인일"].astype(str).str.replace(r"\.0$", "", regex=True)
    test, train = use[use["사용승인일"] >= CUTOFF], use[use["사용승인일"] < CUTOFF]
    print(f"학습 {len(train)}개 / 테스트(사용승인 {CUTOFF} 이후) {len(test)}개\n")
    y = test[TARGET].to_numpy()

    rows = []
    for name, make in MODELS.items():
        pre = ColumnTransformer([("cat", OneHotEncoder(handle_unknown="ignore"), CAT_COLS)],
                                remainder="passthrough")
        pipe = Pipeline([("pre", pre), ("model", make(SEED))]).fit(train[FEATS], np.log(train[TARGET]))
        pred = np.exp(pipe.predict(test[FEATS]))
        rows.append({"모델": name, "오차율 중앙값(%)": np.median(np.abs(pred - y) / y) * 100,
                     "MAE(원)": np.mean(np.abs(pred - y))})
    print(pd.DataFrame(rows).set_index("모델").round(1).to_string())


if __name__ == "__main__":
    main()
