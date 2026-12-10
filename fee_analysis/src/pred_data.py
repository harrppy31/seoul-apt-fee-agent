"""신축 예측 공통 (predict.py에서 사용): DB에서 학습·예측 데이터 읽기, 입력 행렬, Gower 유사단지"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sqlalchemy import text

import config as cfg
from db import engine

Y_COL = "fee_m2_median"


def load_train() -> pd.DataFrame:
    """학습: 관리비 대표값이 있는 분석 단지 (DB 기준)"""
    cols = ", ".join(f"c.{c}" for c in cfg.PRED_NUM + cfg.PRED_CAT)
    q = f"""SELECT c.complex_key, c.complex_code, c.complex_name, c.sale_type, c.elevator_100,
                   {cols}, f.{Y_COL}
            FROM dim_complex c JOIN mart_complex_fee f ON f.complex_key = c.complex_key
            WHERE c.is_current = 1 AND c.use_flag = 1"""
    with engine().begin() as con:
        df = pd.DataFrame(con.execute(text(q)).mappings().all())
    return clean(df)


def load_new() -> pd.DataFrame:
    """예측 대상: 신축 단지 (건축연령은 0으로 고정)"""
    cols = ", ".join(f"c.{c}" for c in cfg.PRED_NUM + cfg.PRED_CAT)
    q = f"""SELECT c.complex_key, c.complex_code, c.complex_name, c.sale_type, c.elevator_100, {cols}
            FROM dim_complex c WHERE c.is_current = 1 AND c.complex_status = '신축'"""
    with engine().begin() as con:
        df = pd.DataFrame(con.execute(text(q)).mappings().all())
    df = clean(df)
    df["building_age"] = 0.0
    return df


def clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for c in cfg.PRED_NUM + ["elevator_100"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in cfg.PRED_CAT:
        df[c] = df[c].replace(cfg.NA_STRINGS, np.nan).fillna("NA").astype(str)
    return df


# ── 모델별 입력 형태 ──────────────────────────────────────
class Design:
    """학습 데이터 기준으로 결측 대체값·더미 열을 정해 두고, 예측 데이터에도 같은 열을 만든다"""

    def __init__(self, train: pd.DataFrame):
        self.med = train[cfg.PRED_NUM].median()
        self.dummy_cols = pd.get_dummies(train[cfg.PRED_CAT]).columns

    def dummies(self, df) -> pd.DataFrame:
        x = pd.concat([df[cfg.PRED_NUM].fillna(self.med), pd.get_dummies(df[cfg.PRED_CAT])], axis=1)
        return x.reindex(columns=cfg.PRED_NUM + list(self.dummy_cols), fill_value=0).astype(float)


# ── Gower 유사단지 (knn.py 와 같은 변수·같은 방식) ─────────────
KNN_NUM = ["avg_priv_area", "households", "building_age", "ratio_le60", "elevator_100"]
KNN_LOG = ["households"]
KNN_CAT = ["complex_type"]


def gower_neighbors(train: pd.DataFrame, query: pd.DataFrame, k: int = 10, exclude_self: bool = False):
    """query 각 행의 train 내 최근접 k개 (위치 인덱스, 거리). 임대는 임대끼리 비교."""
    def num(df):
        x = df[KNN_NUM].astype(float).copy()
        for c in KNN_LOG:
            x[c] = np.log(x[c].clip(lower=1))
        return x.to_numpy()
    T, Q = num(train), num(query)
    lo, hi = np.nanquantile(T, [cfg.KNN_TRIM, 1 - cfg.KNN_TRIM], axis=0)
    rng = np.where(hi - lo > 0, hi - lo, 1.0)
    part = np.zeros((len(Q), len(T))); w = np.zeros_like(part)
    for j in range(T.shape[1]):
        d = np.minimum(np.abs(Q[:, j][:, None] - T[:, j][None, :]) / rng[j], 1.0)
        ok = ~np.isnan(d); part += np.where(ok, d, 0); w += ok
    for c in KNN_CAT:
        a, b = query[c].to_numpy(), train[c].to_numpy()
        na = (a[:, None] == "NA") | (b[None, :] == "NA")
        part += np.where(na, 0, a[:, None] != b[None, :]); w += ~na
    with np.errstate(invalid="ignore"):
        D = part / w
    D = np.where(np.isnan(D), np.inf, D)
    rent_q = (query["sale_type"] == cfg.RENT_VALUE).to_numpy()
    rent_t = (train["sale_type"] == cfg.RENT_VALUE).to_numpy()
    D[rent_q[:, None] != rent_t[None, :]] = np.inf
    if exclude_self:
        np.fill_diagonal(D, np.inf)
    idx = np.argsort(D, axis=1, kind="stable")[:, :k]
    return idx, np.take_along_axis(D, idx, axis=1)
