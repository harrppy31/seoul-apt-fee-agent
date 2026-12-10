"""유사단지 KNN (Gower 거리, 6개 변수) → 백테스트 → mart_similar 적재

실행:
    python src/knn.py                 # 백테스트 + 전 단지 Top-10 → DB/CSV
    python src/knn.py --mix-rent      # (비교용) 임대 분리 끄기
    python src/knn.py --query 목동    # 단지 하나 조회

이전 버전 대비 수정
  1) 단지유형 '결측' 문자열을 결측으로 처리 (기존엔 '결측'끼리 같은 범주로 계산)
  2) 임대 단지는 임대끼리, 그 외는 그 외끼리 비교
"""
from __future__ import annotations
import argparse

import numpy as np
import pandas as pd

import config as C
from sqlalchemy import text

from db import complex_keys, engine

VERSION = "knn_v2"


def load() -> pd.DataFrame:
    df = pd.read_csv(C.RAW_FILE, dtype={C.ID: str})
    df = df[df[C.USE].astype(str).isin(["1", "True", "1.0"])].reset_index(drop=True).copy()
    df[C.KNN_CAT] = df[C.KNN_CAT].replace(C.NA_STRINGS, np.nan)
    df["임대그룹"] = (df[C.RENT_COL] == C.RENT_VALUE).astype(int)
    return df


class GowerKNN:
    def fit(self, df: pd.DataFrame):
        self.df = df.reset_index(drop=True)
        num = self.df[C.KNN_NUM].astype(float).copy()
        for c in C.KNN_LOG:
            num[c] = np.log(num[c].clip(lower=1))
        self.num = num.to_numpy()
        lo, hi = np.nanquantile(self.num, [C.KNN_TRIM, 1 - C.KNN_TRIM], axis=0)
        self.rng = np.where(hi - lo > 0, hi - lo, 1.0)
        self.cat = self.df[C.KNN_CAT].to_numpy(dtype=object)
        self.cat_na = self.df[C.KNN_CAT].isna().to_numpy()
        return self

    def distance_matrix(self) -> np.ndarray:
        """전 단지 쌍 거리 (n×n). 2,800개면 메모리 문제없음."""
        n = len(self.df)
        parts, w = np.zeros((n, n)), np.zeros((n, n))
        for j in range(self.num.shape[1]):
            v = self.num[:, j]
            d = np.minimum(np.abs(v[:, None] - v[None, :]) / self.rng[j], 1.0)
            ok = ~np.isnan(d)
            parts += np.where(ok, d, 0); w += ok
        for j in range(self.cat.shape[1]):
            v, na = self.cat[:, j], self.cat_na[:, j]
            d = (v[:, None] != v[None, :]).astype(float)
            ok = ~(na[:, None] | na[None, :])
            parts += np.where(ok, d, 0); w += ok
        with np.errstate(invalid="ignore"):
            return parts / w


def neighbors(D: np.ndarray, group: np.ndarray, k: int, separate: bool) -> tuple[np.ndarray, np.ndarray]:
    D = D.copy()
    np.fill_diagonal(D, np.inf)
    if separate:
        D[group[:, None] != group[None, :]] = np.inf
    D = np.where(np.isnan(D), np.inf, D)
    idx = np.argsort(D, axis=1, kind="stable")[:, :k]
    return idx, np.take_along_axis(D, idx, axis=1)


def backtest(y: np.ndarray, idx: np.ndarray, group: np.ndarray) -> dict:
    pred = np.median(y[idx], axis=1)
    err = np.abs(pred - y) / y
    base = np.abs(np.median(y) - y) / y
    r2 = 1 - ((y - pred) ** 2).sum() / ((y - y.mean()) ** 2).sum()
    return {"R2": r2, "오차율_중앙값": np.median(err) * 100,
            "서울중앙값_오차율": np.median(base) * 100,
            "임대단지_오차율": np.median(err[group == 1]) * 100,
            "그외단지_오차율": np.median(err[group == 0]) * 100}


def save_db(df, idx, dist):
    with engine().begin() as con:
        key = complex_keys(con)
        codes = df[C.ID].to_numpy()
        rows = [dict(c=key[codes[i]], r=r + 1, n=key[codes[idx[i, r]]], d=float(dist[i, r]), v=VERSION)
                for i in range(len(df)) for r in range(idx.shape[1])]
        con.execute(text("DELETE FROM mart_similar WHERE model_version = :v"), dict(v=VERSION))
        con.execute(text("INSERT INTO mart_similar VALUES (:c, :r, :n, :d, :v)"), rows)
    return len(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=C.KNN_K)
    ap.add_argument("--mix-rent", action="store_true")
    ap.add_argument("--query")
    ap.add_argument("--no-db", action="store_true", help="DB 저장 안 함")
    a = ap.parse_args()

    df = load()
    D = GowerKNN().fit(df).distance_matrix()
    y = df[C.Y].to_numpy(float)
    g = df["임대그룹"].to_numpy()
    idx, dist = neighbors(D, g, a.k, separate=not a.mix_rent)

    if a.query:
        hit = df.index[df[C.NAME].fillna("").str.contains(a.query) | (df[C.ID] == a.query)]
        for i in hit[:3]:
            print(f"\n■ {df.at[i, C.NAME]} ({df.at[i, C.GU]}) {y[i]:,.0f}원/㎡")
            t = df.loc[idx[i], [C.NAME, C.GU, C.Y]].assign(거리=dist[i].round(3))
            print(t.to_string(index=False))
        return

    m = backtest(y, idx, g)
    print(f"임대 분리={'끔' if a.mix_rent else '켬'}, 결측문자열 처리=켬, k={a.k}")
    for k_, v in m.items():
        print(f"  {k_}: {v:.3f}")
    print(f"  단지유형 결측 처리 단지: {int(df[C.KNN_CAT[0]].isna().sum())}개, 임대 단지: {int(g.sum())}개")

    C.OUT.mkdir(exist_ok=True)
    out = pd.DataFrame({C.ID: np.repeat(df[C.ID].to_numpy(), a.k),
                        "순위": np.tile(np.arange(1, a.k + 1), len(df)),
                        "이웃코드": df[C.ID].to_numpy()[idx].ravel(),
                        "거리": dist.ravel()})
    out.to_csv(C.OUT / "knn_neighbors.csv", index=False, encoding="utf-8-sig")
    pd.Series(m).to_csv(C.OUT / "knn_backtest.csv", encoding="utf-8-sig", header=["값"])
    if not a.mix_rent and not a.no_db:
        print(f"  mart_similar 적재: {save_db(df, idx, dist)}행")


if __name__ == "__main__":
    main()
