"""전처리 규칙 기준 EDA — preprocess/ 결과가 규칙대로 나왔는지, 기준값이 적절한지 확인

실행:  python src/eda.py
출력:  outputs/eda/  (표 csv, 그림 png, 요약 eda_summary.md)

확인 항목
 1 분석 대상 흐름      전체 → 제외사유별 → 분석사용
 2 개월수 기준(10)     개월수 분포, 기준을 9·11·12로 바꾸면 몇 개가 빠지는지
 3 전용면적 검증       부과/전용 비율, 세대당 전용 분포와 경계 근처 단지 수
 4 교차검증 상태       변수별 일치·불일치·단일값·값없음
 5 목표값 분포         원값·로그 왜도, 극단값 단지, 단지 내 월 변동(p75/p25)
 6 항목 구성           항목별 비중, 0원 비율, 항목합 = 총액 일치 여부
 7 결측               KNN·회귀 변수 결측률, '결측' 문자열 범주
 8 결측 대체 영향      대체된 단지와 아닌 단지의 목표값 차이 (무작위 결측인지)
 9 그룹 차이          분양형태·단지유형·시군구별 목표값 (임대 분리 근거)
10 월별 플래그 (월별 파일이 있을 때만)  상태별 건수, 월별 추이, 단지별 정상 개월수
"""
from __future__ import annotations

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import config as C

OUT = C.OUT / "eda"
C.setup_korean_font()
LINES: list[str] = []


def section(title):  LINES.append(f"\n## {title}\n")
def note(text):      LINES.append(text); print(text)
def table(df, name):
    df.to_csv(OUT / f"{name}.csv", encoding="utf-8-sig")
    LINES.append(df.to_markdown() if hasattr(df, "to_markdown") else df.to_string())
def save(fig, name):
    fig.tight_layout(); fig.savefig(OUT / f"{name}.png", dpi=130); plt.close(fig)
    LINES.append(f"\n![{name}]({name}.png)\n")


def flow(df):
    section("1. 분석 대상 흐름")
    r = df["제외사유"].fillna("").str.rstrip(";").str.split(";").explode()
    t = r[r != ""].value_counts().rename("단지 수(중복 포함)").to_frame()
    note(f"전체 {len(df):,} → 분석사용 {int(df[C.USE].sum()):,} (제외 {int((df[C.USE]==0).sum()):,})")
    table(t, "01_exclusion")


def months(df):
    section("2. 대표값 개월수 (기준 10개월)")
    m = df["대표값_개월수"]
    table(m.value_counts().sort_index().rename("단지 수").to_frame(), "02_months")
    for th in (9, 10, 11, 12):
        note(f"- 기준 {th}개월: 남는 단지 {(m >= th).sum():,}")


def area(df):
    section("3. 전용면적 검증 (부과/전용 1.0~2.0, 세대당 10~300㎡)")
    ratio, per = df["부과면적_전용비율_확인용"], df["세대당_평균전용면적"]
    lo, hi = C.AREA_RATIO
    t = pd.Series({
        "비율 < 1.0": (ratio < lo).sum(), "비율 > 2.0": (ratio > hi).sum(),
        "비율 0.95~1.0 (경계)": ratio.between(.95, lo, inclusive="left").sum(),
        "비율 2.0~2.2 (경계)": ratio.between(hi, 2.2, inclusive="right").sum(),
        "세대당 < 10㎡": (per < C.AREA_PER_HH[0]).sum(), "세대당 > 300㎡": (per > C.AREA_PER_HH[1]).sum(),
    }, name="단지 수").to_frame()
    table(t, "03_area_check")
    fig, ax = plt.subplots(1, 2, figsize=(10, 3.5))
    ax[0].hist(ratio.clip(0.5, 3), bins=80); [ax[0].axvline(v, c="r", ls="--") for v in C.AREA_RATIO]
    ax[0].set_title("부과면적 / 전용면적")
    ax[1].hist(per.clip(0, 350), bins=80); [ax[1].axvline(v, c="r", ls="--") for v in C.AREA_PER_HH]
    ax[1].set_title("세대당 평균 전용면적(㎡)")
    save(fig, "03_area_hist")


def crosscheck(df):
    section("4. 교차검증 상태")
    cols = [c for c in df.columns if c.endswith("_검증상태")]
    t = pd.concat({c.replace("_검증상태", ""): df.loc[df[C.USE] == 1, c].value_counts()
                   for c in cols}, axis=1).fillna(0).astype(int)
    table(t, "04_crosscheck")
    note("- 분석사용 단지 기준. '불일치_확인필요'는 어느 출처 값을 썼는지 팀원에게 확인")


def target(a):
    section("5. 목표값 (전용㎡당 월 공용관리비)")
    y = a[C.Y]
    d = y.describe(percentiles=[.01, .05, .25, .5, .75, .95, .99]).round(1)
    d["왜도"], d["log 왜도"] = round(y.skew(), 3), round(np.log(y).skew(), 3)
    table(d.to_frame("값"), "05_target_stats")
    spread = (a["공용관리비_전용당_p75"] / a["공용관리비_전용당_p25"])
    note(f"- 단지 내 월 변동 p75/p25 중앙값 {spread.median():.3f}, 1.3 초과 단지 {(spread > 1.3).sum()}개")
    ext = a.loc[(y < y.quantile(.005)) | (y > y.quantile(.995)),
                [C.ID, C.NAME, C.GU, "분양형태", "세대수", C.Y]].sort_values(C.Y)
    table(ext.set_index(C.ID), "05_target_extremes")
    fig, ax = plt.subplots(1, 2, figsize=(10, 3.5))
    ax[0].hist(y, bins=80); ax[0].set_title("원값 (원/㎡)")
    ax[1].hist(np.log(y), bins=80); ax[1].set_title("log")
    save(fig, "05_target_hist")


def items(a):
    section("6. 항목 구성")
    cols = [f"{i}_전용당_median" for i in C.ITEMS]
    it = a[cols].rename(columns=lambda c: c.replace("_전용당_median", ""))
    t = pd.DataFrame({"중앙값(원/㎡)": it.median().round(1),
                      "평균 비중(%)": (it.sum() / it.sum().sum() * 100).round(1),
                      "0원 비율(%)": ((it == 0).mean() * 100).round(1),
                      "결측(%)": (it.isna().mean() * 100).round(1)}).sort_values("평균 비중(%)", ascending=False)
    table(t, "06_items")
    gap = (it.sum(axis=1) / a[C.Y] - 1).abs()
    note(f"- 항목 중앙값의 합 vs 총액 중앙값: 차이 중앙값 {gap.median()*100:.1f}%, 10% 넘는 단지 {(gap > .1).sum()}개 "
         "(월별 중앙값끼리라 정확히 같지는 않음. 크게 다르면 집계 확인)")


def missing(raw, a):
    section("7. 결측 (분석 단지, 대체 전 파일)")
    vars_ = list(dict.fromkeys(C.KNN_NUM + C.KNN_CAT + C.REG_NUM + C.REG_LOG1P + C.REG_CAT))
    t = pd.DataFrame({"결측(%)": (a[vars_].isna().mean() * 100).round(2),
                      "'결측' 문자열": [int(a[v].astype(str).eq("결측").sum()) for v in vars_],
                      "사용처": ["KNN" if v in C.KNN_NUM + C.KNN_CAT else "" for v in vars_]})
    t["사용처"] += ["+회귀" if v in C.REG_NUM + C.REG_LOG1P + C.REG_CAT else "" for v in vars_]
    table(t.sort_values("결측(%)", ascending=False), "07_missing")


def imputation(imp):
    section("8. 결측 대체 영향 (대체된 단지의 목표값이 다른가)")
    a = imp[imp[C.USE] == 1]
    rows = []
    for v in C.REG_NUM + C.REG_LOG1P:
        f = f"{v}_결측"
        if f in a and a[f].sum() > 0:
            y1, y0 = a.loc[a[f] == 1, C.Y], a.loc[a[f] == 0, C.Y]
            rows.append({"변수": v, "대체 단지": int(a[f].sum()),
                         "대체 단지 y 중앙값": round(y1.median(), 1),
                         "나머지 y 중앙값": round(y0.median(), 1),
                         "차이(%)": round((y1.median() / y0.median() - 1) * 100, 1)})
    t = pd.DataFrame(rows).set_index("변수")
    table(t, "08_imputation")
    note("- 차이가 크면 '무작위 결측'이 아님 → 결측 표시 변수를 모델에 넣을지 검토")


def groups(a):
    section("9. 그룹별 목표값")
    for col in ["분양형태", "단지유형"]:
        g = a.groupby(col)[C.Y].describe()[["count", "25%", "50%", "75%"]].round(0)
        table(g, f"09_by_{col}")
    fig, ax = plt.subplots(figsize=(11, 4))
    order = a.groupby(C.GU)[C.Y].median().sort_values().index
    ax.boxplot([a.loc[a[C.GU] == g, C.Y] for g in order], showfliers=False)
    ax.set_xticks(range(1, len(order) + 1), order, rotation=60); ax.set_title("시군구별 ㎡당 공용관리비")
    save(fig, "09_by_gu")


def monthly():
    section("10. 월별 상태 표시")
    if not C.MONTHLY_FILE.exists():
        note(f"- 월별 파일 없음 → data/{C.MONTHLY_FILE.name} 로 두고 다시 실행"); return
    m = pd.read_csv(C.MONTHLY_FILE, dtype={C.ID: str}, low_memory=False,
                    usecols=[C.ID, C.M_MONTH, C.M_STATUS, C.M_OUTLIER, C.M_NEGATIVE, C.M_RECENT,
                             "분모출처", "분모면적", "공용관리비_전용당"])
    table(pd.crosstab(m[C.M_MONTH], m[C.M_STATUS]).assign(이상치=m.groupby(C.M_MONTH)[C.M_OUTLIER].sum(),
          음수=m.groupby(C.M_MONTH)[C.M_NEGATIVE].sum()), "10_status_by_month")
    note(f"- 단지 수가 적은 달은 아직 공개가 덜 된 달 (증가율 분석에서 제외)")
    vary = (m.groupby(C.ID)["분모면적"].nunique() > 1).sum()
    note(f"- 한 단지 안에서 분모가 달마다 다른 단지: {vary}개 (0이어야 정상)")
    miss = ((m[C.M_STATUS] == "ok") & m["공용관리비_전용당"].isna()).sum()
    note(f"- ok 인데 ㎡당 금액 결측: {miss}행 (분모면적 없음)")
    table(m.drop_duplicates(C.ID)["분모출처"].value_counts().rename("단지 수").to_frame(), "10_denominator_source")
    ok = m[(m[C.M_STATUS] == "ok") & (m[C.M_OUTLIER] == 0) & (m[C.M_RECENT] == 1)]
    table(ok.groupby(C.ID)[C.M_MONTH].nunique().value_counts().sort_index().rename("단지 수").to_frame(),
          "10_ok_months_recent12")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    raw = pd.read_csv(C.RAW_FILE, dtype={C.ID: str})
    a = raw[raw[C.USE] == 1].copy()
    imp = pd.read_csv(C.IMPUTED_FILE, dtype={C.ID: str})
    LINES.append("# 전처리 기준 EDA 결과")
    flow(raw); months(raw); area(raw); crosscheck(raw); target(a); items(a)
    missing(raw, a); imputation(imp); groups(a); monthly()
    (OUT / "eda_summary.md").write_text("\n".join(LINES), encoding="utf-8")
    print(f"\n완료: {OUT}/eda_summary.md")


if __name__ == "__main__":
    main()
