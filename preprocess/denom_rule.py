# -*- coding: utf-8 -*-
"""관리비(㎡당) 계산용 분모 면적 결정 규칙 (2026-11-24 팀 확정안).
세 산출물(complex_analysis_dataset.csv, _imputed.csv, complex_monthly_dataset_imputed.csv)이
전부 이 모듈의 결과를 공유해서 서로 다른 결과가 나오지 않게 한다.

규칙
1) 기본은 privArea (관리비 데이터 자체에 딸려오는 면적)
2) privArea가 전용면적합계의 정확히 2배(검증상태="불일치_연면적초과로면적정보채택", 5개)
   -> 전용면적합계 사용, 분모출처="2배보정"
3) 그 외 5% 넘게 차이나는 단지는 실거래 전용면적(rent_area_by_complex.csv) 범위로 판정
   -> 한쪽만 범위 안이면 그쪽 채택, 분모출처="실거래판정"
   -> 둘 다 범위 안/밖이거나 거래 자체가 없으면 판별불가 -> privArea 유지 + 분모확인필요=1
4) privArea가 결측인 달(또는 대표값 계산 시 결측)은 "단지 면적정보"의 평형별 세부값
   재계산 총전용면적으로 보완 -> 분모출처="면적정보"
"""
from pathlib import Path
import numpy as np
import pandas as pd
import warnings
warnings.filterwarnings("ignore")

BASE = Path(__file__).resolve().parent.parent  # 저장소 루트
DATA = BASE / "data"

DIFF_THRESHOLD_PCT = 5.0


def _to_num(s):
    return pd.to_numeric(s.astype(str).str.replace(",", "", regex=False), errors="coerce")


def load_priv_area_median():
    """단지별 privArea 대표값(최근12개월, status=ok, 비이상치 중앙값) — '다른 값과 2배/5% 비교'용 대표치."""
    monthly = pd.read_csv(DATA / "fee_monthly_flagged.csv",
                           usecols=["kaptCode", "privArea", "in_recent12", "status", "is_outlier"],
                           low_memory=False)
    monthly["privArea"] = _to_num(monthly["privArea"])
    use = monthly[(monthly["status"] == "ok") & (monthly["is_outlier"] == 0) & (monthly["in_recent12"] == 1)]
    return use.groupby("kaptCode")["privArea"].median()


def load_recompute_area():
    """단지 면적정보 평형별 세부값으로 재계산한 단지 전체 전용면적 합(결측 보완 전용)."""
    area_detail = pd.read_excel(DATA / "20261106_단지_면적정보.xlsx", sheet_name=0, header=1)
    area_detail = area_detail[area_detail["시도"] == "서울특별시"].copy()
    area_detail["세부x세대"] = area_detail["주거전용면적(세부)"] * area_detail["세대수"]
    recompute = area_detail.groupby("단지코드")["세부x세대"].sum()
    return recompute


def load_rent_range():
    df = pd.read_csv(DATA / "rent_area_by_complex.csv")
    return df.set_index("단지코드")[["전용_최소", "전용_최대", "거래건수"]]


def build_denom_table(complex_info: pd.DataFrame) -> pd.DataFrame:
    """단지코드별 분모 결정 테이블 반환.
    컬럼: 단지코드, 분모_모드(fixed/privArea), 분모_고정값, 분모출처, 분모확인필요
    분모_모드="fixed"면 분모_고정값(전용면적합계 기반)을 항상 쓰고,
    분모_모드="privArea"면 매달 privArea를 쓰되 결측 시 재계산값으로 보완한다(이건 호출부에서 처리).
    """
    priv_med = load_priv_area_median()
    rent = load_rent_range()

    info = complex_info[["단지코드", "단지명", "세대수", "전용면적합계", "전용면적합계_검증상태"]].copy()
    info["privArea_med"] = info["단지코드"].map(priv_med)
    info["diff_pct"] = (info["privArea_med"] - info["전용면적합계"]).abs() / info["전용면적합계"] * 100

    info["분모_모드"] = "privArea"
    info["분모_고정값"] = np.nan
    info["분모출처"] = "privArea"
    info["분모확인필요"] = 0

    # 규칙 2: 2배 오류
    is_2x = info["전용면적합계_검증상태"] == "불일치_연면적초과로면적정보채택"
    info.loc[is_2x, "분모_모드"] = "fixed"
    info.loc[is_2x, "분모_고정값"] = info.loc[is_2x, "전용면적합계"]
    info.loc[is_2x, "분모출처"] = "2배보정"

    # 규칙 3: 5% 초과 -> 실거래 판정. 팀원이 검토한 범위(검증상태="불일치_확인필요")로 한정
    # ("일치"/"단일값"/"값없음"은 애초에 비교 대상이 아니거나 이미 신뢰할 수 있다고 분류된 것들)
    is_ambiguous = info["전용면적합계_검증상태"] == "불일치_확인필요"
    need_check = is_ambiguous & (info["diff_pct"] > DIFF_THRESHOLD_PCT) & info["privArea_med"].notna()
    for idx in info[need_check].index:
        code = info.at[idx, "단지코드"]
        hh = info.at[idx, "세대수"]
        priv_per_hh = info.at[idx, "privArea_med"] / hh
        area_per_hh = info.at[idx, "전용면적합계"] / hh
        if code in rent.index:
            lo, hi = rent.at[code, "전용_최소"], rent.at[code, "전용_최대"]
            priv_in = lo <= priv_per_hh <= hi
            area_in = lo <= area_per_hh <= hi
        else:
            priv_in = area_in = False

        if priv_in and not area_in:
            info.at[idx, "분모출처"] = "실거래판정"
            # 분모_모드는 privArea 그대로(매달 변동값 사용), 고정값 지정 안 함
        elif area_in and not priv_in:
            info.at[idx, "분모_모드"] = "fixed"
            info.at[idx, "분모_고정값"] = info.at[idx, "전용면적합계"]
            info.at[idx, "분모출처"] = "실거래판정"
        else:
            info.at[idx, "분모확인필요"] = 1  # privArea 유지 + 플래그

    return info[["단지코드", "단지명", "분모_모드", "분모_고정값", "분모출처", "분모확인필요"]]
