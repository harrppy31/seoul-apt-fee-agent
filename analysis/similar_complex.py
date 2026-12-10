"""유사단지 분석: KNN(가워거리) vs K-prototypes 비교
- 변수셋: core 13개 + 분양형태 (14개) - 회귀용 AIC 변수(건물구조/음식물처리방법)는 제외
- 범주형은 원-핫 안 하고 원본 라벨 그대로 사용
"""
from pathlib import Path

import gower
import numpy as np
import pandas as pd
from kmodes.kprototypes import KPrototypes

BASE = Path(__file__).resolve().parent.parent  # 저장소 루트
# gower(KNN)는 NaN을 그 쌍의 거리계산에서 자동으로 제외하므로, median으로 채운 값 대신 결측을
# 보존한 원본을 씀 - median으로 채우면 결측이 "평범한 단지"처럼 보이는 왜곡이 생김 (팀원 피드백)
# K-prototypes는 반대로 NaN을 전혀 허용하지 않으므로(수치형 평균을 계산해야 함) median 대체본을 그대로 씀
IN_FILE_RAW = BASE / "data" / "complex_analysis_dataset.csv"
IN_FILE_IMPUTED = BASE / "data" / "complex_analysis_dataset_imputed.csv"

NUMERIC_COLS = [
    "세대수_log", "세대당_평균전용면적", "건축연령", "최고층수",
    "관리인원_100세대당", "경비인원_100세대당", "청소인원_100세대당",
    "승강기_100세대당", "주차대수_100세대당",
]
CATEGORICAL_COLS = ["단지유형", "난방방식", "복도유형", "관리방식", "분양형태"]
ID_COLS = ["단지코드", "단지명"]

K_NEIGHBORS = 5
N_CLUSTERS = 5  # K-prototypes 클러스터 수 (추후 조정 가능)


def build_feature_table(use):
    raw_numeric = [c if c != "세대수_log" else "세대수" for c in NUMERIC_COLS]
    feat = use[ID_COLS + raw_numeric + CATEGORICAL_COLS].copy()
    feat["세대수"] = np.log(feat["세대수"])  # 로그변환
    feat = feat.rename(columns={"세대수": "세대수_log"})
    return feat


def run_knn_gower(feat, query_name):
    X = feat.drop(columns=ID_COLS)
    cat_mask = [c in CATEGORICAL_COLS for c in X.columns]
    dist = gower.gower_matrix(X, cat_features=cat_mask)

    idx = feat.index[feat["단지명"] == query_name][0]
    pos = feat.index.get_loc(idx)
    d = dist[pos]
    order = np.argsort(d)
    order = order[order != pos][:K_NEIGHBORS]

    print(f"=== KNN(가워거리) - '{query_name}' 최근접 {K_NEIGHBORS}개 ===")
    result = feat.iloc[order][ID_COLS + NUMERIC_COLS + CATEGORICAL_COLS].copy()
    result.insert(0, "gower_dist", d[order].round(4))
    print(result.to_string(index=False))
    print()
    return dist, feat.iloc[order]["단지코드"].tolist()


def elbow_kprototypes(feat, k_range=range(2, 11)):
    X = feat.drop(columns=ID_COLS).copy()
    num_cols = [c for c in X.columns if c not in CATEGORICAL_COLS]
    cat_idx = [X.columns.get_loc(c) for c in CATEGORICAL_COLS]

    X_scaled = X.copy()
    for c in num_cols:
        X_scaled[c] = (X_scaled[c] - X_scaled[c].mean()) / X_scaled[c].std()
    matrix = X_scaled.to_numpy()

    print("=== K-prototypes elbow (cost vs k) ===")
    costs = {}
    prev = None
    for k in k_range:
        kp = KPrototypes(n_clusters=k, init="Huang", n_init=3, random_state=42, verbose=0)
        kp.fit_predict(matrix, categorical=cat_idx)
        cost = kp.cost_
        drop = "" if prev is None else f"  (-{(1 - cost/prev)*100:.1f}%)"
        print(f"  k={k}: cost={cost:.1f}{drop}")
        costs[k] = cost
        prev = cost
    print()
    return costs


def run_kprototypes(feat):
    X = feat.drop(columns=ID_COLS).copy()
    num_cols = [c for c in X.columns if c not in CATEGORICAL_COLS]
    cat_idx = [X.columns.get_loc(c) for c in CATEGORICAL_COLS]

    X_scaled = X.copy()
    for c in num_cols:
        X_scaled[c] = (X_scaled[c] - X_scaled[c].mean()) / X_scaled[c].std()

    matrix = X_scaled.to_numpy()
    kp = KPrototypes(n_clusters=N_CLUSTERS, init="Huang", n_init=5, random_state=42, verbose=0)
    clusters = kp.fit_predict(matrix, categorical=cat_idx)

    print(f"=== K-prototypes (k={N_CLUSTERS}) 클러스터별 크기 ===")
    print(pd.Series(clusters).value_counts().sort_index())
    print()
    return clusters


def main():
    df_raw = pd.read_csv(IN_FILE_RAW, low_memory=False)
    df_imp = pd.read_csv(IN_FILE_IMPUTED, low_memory=False)
    use_raw = df_raw[df_raw["분석사용"] == True].reset_index(drop=True)
    use_imp = df_imp[df_imp["분석사용"] == True].reset_index(drop=True)
    assert (use_raw["단지코드"] == use_imp["단지코드"]).all(), "raw/imputed 행 순서가 다름"

    feat_raw = build_feature_table(use_raw)   # 결측 보존 - Gower거리 KNN용
    feat = build_feature_table(use_imp)       # median 대체 - K-prototypes용

    elbow_kprototypes(feat)

    query_name = "은마"
    dist, knn_codes = run_knn_gower(feat_raw, query_name)
    clusters = run_kprototypes(feat)

    feat["cluster"] = clusters
    q_cluster = feat.loc[feat["단지명"] == query_name, "cluster"].iloc[0]
    knn_clusters = feat[feat["단지코드"].isin(knn_codes)]["cluster"].tolist()

    print(f"=== 비교: '{query_name}' ===")
    print(f"K-prototypes 클러스터: {q_cluster}")
    print(f"KNN 최근접 {K_NEIGHBORS}개의 K-prototypes 클러스터: {knn_clusters}")
    n_match = sum(1 for c in knn_clusters if c == q_cluster)
    print(f"일치: {n_match}/{K_NEIGHBORS}")


if __name__ == "__main__":
    main()
