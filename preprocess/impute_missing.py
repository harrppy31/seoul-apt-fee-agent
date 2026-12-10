"""complex_analysis_dataset.csv의 수치형 독립변수 결측치 대체 -> complex_analysis_dataset_imputed.csv
(원본 파일은 그대로 둠, 모델링 직전용)

- 관리/경비/청소인원_100세대당: 세대수 구간별 median (작은 단지일수록 100세대당 인원이 높은 패턴 반영)
- 나머지: 전체 median
- 전부 "_결측" 플래그 컬럼을 추가해서 원래 값과 채운 값을 구분 가능하게 함
"""
from pathlib import Path

import pandas as pd

BASE = Path(__file__).resolve().parent.parent  # 저장소 루트
IN_FILE = BASE / "data" / "complex_analysis_dataset.csv"
OUT_FILE = BASE / "data" / "complex_analysis_dataset_imputed.csv"

NUMERIC_VARS = [
    # 원본 16
    "연면적", "동수", "세대수", "전용면적합계", "최고층수", "지하층수", "수전용량", "CCTV대수",
    "버스정류장_도보분", "지하철역_도보분", "지상전기차충전기수", "지하전기차충전기수",
    "전용60이하세대수_비율", "전용60초과85이하세대수_비율", "전용85초과135이하세대수_비율", "전용136이상세대수_비율",
    # 파생 7
    "건축연령", "관리인원_100세대당", "경비인원_100세대당", "청소인원_100세대당",
    "승강기_100세대당", "주차대수_100세대당", "전기차충전기_100세대당",
]

# 세대수 구간별 median (실제 데이터에서 검증됨: 작은 단지일수록 100세대당 인원 비율이 높음)
STAFF_COLS = ["관리인원_100세대당", "경비인원_100세대당", "청소인원_100세대당"]
SIZE_BINS = [0, 150, 300, 500, 1000, float("inf")]
SIZE_LABELS = ["150미만", "150~299", "300~499", "500~999", "1000이상"]


def main():
    df = pd.read_csv(IN_FILE, low_memory=False)
    use = df[df["분석사용"] == True]

    print(f"{'변수':<20} {'결측(전체)':>10} {'결측(분석대상)':>12} {'채운값':>20}")
    for c in NUMERIC_VARS:
        n_missing_all = df[c].isna().sum()
        n_missing_use = use[c].isna().sum()

        # 원래 값과 채운 값을 구분하는 플래그 (채우기 전에 기록). 끝에 안 붙이고 원래 변수 바로 옆에 끼워넣음
        flag = df[c].isna().astype(int)
        df.insert(df.columns.get_loc(c) + 1, f"{c}_결측", flag)

        if c in STAFF_COLS:
            size_bin = pd.cut(df["세대수"], bins=SIZE_BINS, labels=SIZE_LABELS, right=False)
            use_bin = pd.cut(use["세대수"], bins=SIZE_BINS, labels=SIZE_LABELS, right=False)
            med_by_bin = use.groupby(use_bin, observed=True)[c].median()
            fill_series = size_bin.map(med_by_bin)
            df[c] = df[c].fillna(fill_series)
            fill_val = ", ".join(f"{k}:{v:.2f}" for k, v in med_by_bin.items())
        else:
            fill_val = use[c].median()
            df[c] = df[c].fillna(fill_val)

        if n_missing_all > 0:
            print(f"{c:<20} {n_missing_all:>10} {n_missing_use:>12} {str(fill_val):>20}")

    df.to_csv(OUT_FILE, index=False, encoding="utf-8-sig")
    print()
    print("saved:", OUT_FILE, df.shape)
    remaining_na = df[NUMERIC_VARS].isna().sum().sum()
    print(f"대체 후 수치형 {len(NUMERIC_VARS)}개 남은 결측 총합:", remaining_na)


if __name__ == "__main__":
    main()
