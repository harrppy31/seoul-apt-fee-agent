"""화면·챗봇 조회용 마트 — api/db_data.py 와 api/dashboard.py 가 매번 계산하던 값을 미리 계산해 둔다.

run_all.py 가 knn → regression → predict 다음에 자동 실행 (또는 python src/marts/mart_report.py).
계산 규칙은 api/db_data.py, api/dashboard.py 의 계산([B1]·[B18] 반영)과 똑같이 맞췄다.

만드는 테이블 (모두 complex_code 기준, 매번 지우고 다시 채움)
  mart_report_complex  단지 1행: 기본정보 + 대표값 + 구 중앙값 + 서울 순위 + 서울 중앙값 대비 문구
  mart_report_gu       구 1행: 구 중앙값 (dashboard gu_median)
  mart_report_similar  단지 × 순위: 유사단지 이름·거리·관리비 (find_similar, 신축 유사단지)
  mart_report_factor   단지 × 순위: 결정요인 기여도 (explain_factors, 서울 평균 단지 대비)
  mart_report_item     단지 × 항목: 내 단지 vs 유사단지 중앙값 (dashboard item_compare)
  mart_report_monthly  단지 × 월: ㎡당 공용관리비, 품질 ok 인 달만 (dashboard monthly)
"""
from __future__ import annotations

import math
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config as cfg  # noqa: E402
from db import engine  # noqa: E402

# ── api/db_data.py 와 같은 정의 ───────────────────────────────
REG_NUM = ["세대당_평균전용면적", "경비인원_100세대당", "전용60초과85이하세대수_비율",
           "청소인원_100세대당", "건축연령"]
REG_LOG1P = ["관리인원_100세대당", "동수", "전용85초과135이하세대수_비율", "지하철역_도보분"]
REG_CAT = ["단지유형", "시군구", "복도유형", "난방방식"]
KOR_TO_COL = {
    "세대당_평균전용면적": "avg_priv_area", "경비인원_100세대당": "guard_staff_100",
    "전용60초과85이하세대수_비율": "ratio_60_85", "청소인원_100세대당": "clean_staff_100",
    "건축연령": "building_age", "관리인원_100세대당": "mgmt_staff_100", "동수": "buildings",
    "전용85초과135이하세대수_비율": "ratio_85_135", "지하철역_도보분": "subway_walk_min",
    "단지유형": "complex_type", "시군구": "gu", "복도유형": "corridor", "난방방식": "heating",
}
FACTOR_DESC = {
    "세대당_평균전용면적": "평형이 클수록 전용면적당 관리비는 낮아지는 경향",
    "경비인원_100세대당": "경비인원이 많을수록 관리비 상승",
    "전용60초과85이하세대수_비율": "중형 평형(60~85㎡) 비율이 높을수록 관리비는 낮아지는 경향",
    "청소인원_100세대당": "청소인원이 많을수록 관리비 상승",
    "건축연령": "건축연령이 높을수록 관리비는 낮아지는 경향",
    "관리인원_100세대당": "관리인원이 많을수록 관리비 상승",
    "동수": "동수가 많을수록 관리비는 낮아지는 경향(규모의 경제)",
    "전용85초과135이하세대수_비율": "중대형 평형(85~135㎡) 비율이 높을수록 관리비는 낮아지는 경향",
    "지하철역_도보분": "지하철역이 멀수록(도보 시간 증가) 관리비는 낮아지는 경향",
    "단지유형": "단지유형(아파트/주상복합 등)에 따른 차이",
    "시군구": "지역(자치구)에 따른 차이",
    "복도유형": "복도유형(계단식/복도식 등)에 따른 차이",
    "난방방식": "난방방식에 따른 차이",
}

DDL = """
DROP TABLE IF EXISTS mart_report_complex, mart_report_gu, mart_report_similar,
                     mart_report_factor, mart_report_item, mart_report_monthly;
CREATE TABLE mart_report_complex (
    complex_code    VARCHAR(20) PRIMARY KEY,
    complex_name    VARCHAR(200),
    gu              VARCHAR(20),
    complex_type    VARCHAR(20),
    households      INTEGER,
    building_age    DOUBLE PRECISION,
    avg_priv_area   DOUBLE PRECISION,
    complex_status  VARCHAR(10),
    use_flag        INTEGER,
    fee_m2_median   DOUBLE PRECISION,     -- mart_complex_fee (분석 제외 단지도 값이 있으면 들어감)
    fee_m2_p25      DOUBLE PRECISION,
    fee_m2_p75      DOUBLE PRECISION,
    n_months        INTEGER,
    gu_median       DOUBLE PRECISION,     -- 분석 단지 기준 구 중앙값
    fee_rank_pct    DOUBLE PRECISION,     -- 0 = 서울에서 가장 쌈, 1 = 가장 비쌈 (분석 단지만)
    seoul_median    DOUBLE PRECISION,     -- 분석 단지 기준 서울 중앙값 [B18]
    vs_seoul_text   VARCHAR(100)          -- explain_factors 의 '전체평균_대비' 문구 (분석 단지만)
);
CREATE TABLE mart_report_gu (
    gu VARCHAR(20) PRIMARY KEY, gu_median DOUBLE PRECISION, n INTEGER
);
CREATE TABLE mart_report_similar (
    complex_code   VARCHAR(20) NOT NULL,
    rank_no        INTEGER NOT NULL,
    neighbor_code  VARCHAR(20),
    neighbor_name  VARCHAR(200),
    distance       DOUBLE PRECISION,
    neighbor_fee   DOUBLE PRECISION,
    PRIMARY KEY (complex_code, rank_no)
);
CREATE TABLE mart_report_factor (
    complex_code   VARCHAR(20) NOT NULL,
    rank_no        INTEGER NOT NULL,      -- 기여도 절댓값 큰 순 (1~13)
    variable       VARCHAR(50),
    direction      VARCHAR(10),           -- 양(+) / 음(-)
    pct            DOUBLE PRECISION,      -- 서울 평균 단지 대비 기여도 % (소수 1자리)
    description    VARCHAR(200),
    PRIMARY KEY (complex_code, rank_no)
);
CREATE TABLE mart_report_item (
    complex_code   VARCHAR(20) NOT NULL,
    item_name      VARCHAR(50) NOT NULL,
    my_fee_m2      DOUBLE PRECISION,
    nb_median      DOUBLE PRECISION,
    diff           DOUBLE PRECISION,
    PRIMARY KEY (complex_code, item_name)
);
CREATE TABLE mart_report_monthly (
    complex_code   VARCHAR(20) NOT NULL,
    month_key      INTEGER NOT NULL,
    fee            DOUBLE PRECISION,
    PRIMARY KEY (complex_code, month_key)
);
"""


def q(con, sql: str, **p) -> pd.DataFrame:
    return pd.DataFrame(con.execute(text(sql), p).mappings().all())


def build_complex(con) -> tuple[pd.DataFrame, pd.DataFrame, float]:
    base = q(con, """
        SELECT c.complex_code, c.complex_name, c.gu, c.complex_type, c.households, c.building_age,
               c.avg_priv_area, c.complex_status, c.use_flag,
               f.fee_m2_median, f.fee_m2_p25, f.fee_m2_p75, f.n_months
        FROM dim_complex c LEFT JOIN mart_complex_fee f ON f.complex_key = c.complex_key
        WHERE c.is_current = 1""")
    card = q(con, "SELECT complex_code, gu, fee_m2_median FROM v_complex_card")
    gu = q(con, """SELECT gu, percentile_cont(0.5) WITHIN GROUP (ORDER BY fee_m2_median) AS gu_median,
                          COUNT(*) AS n FROM v_complex_card GROUP BY gu""")
    rank = q(con, """SELECT complex_code, percent_rank() OVER (ORDER BY fee_m2_median) AS fee_rank_pct
                     FROM v_complex_card""")
    seoul = con.execute(text("""
        SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY f.fee_m2_median)
        FROM dim_complex c JOIN mart_complex_fee f ON f.complex_key = c.complex_key
        WHERE c.is_current = 1 AND c.use_flag = 1""")).scalar()
    out = base.merge(gu[["gu", "gu_median"]].rename(columns={"gu": "_gu"}),
                     left_on="gu", right_on="_gu", how="left").drop(columns="_gu")
    # 구 중앙값은 분석 단지가 있는 구만 (v_complex_card 기준) — 신축·제외 단지도 같은 구면 같은 값
    out = out.merge(rank, on="complex_code", how="left")
    out["seoul_median"] = seoul

    def vs_text(r):
        if r.use_flag != 1 or pd.isna(r.fee_m2_median) or not seoul:
            return None
        gap = round((r.fee_m2_median - seoul) / seoul * 100, 1)
        if gap == 0:
            return f"서울 전체 중앙값({round(seoul)}원)과 비슷"
        return f"서울 전체 중앙값({round(seoul)}원) 대비 {abs(gap)}% {'낮음' if gap < 0 else '높음'}"
    out["vs_seoul_text"] = [vs_text(r) for r in out.itertuples()]
    return out, gu, seoul


def build_similar(con) -> pd.DataFrame:
    return q(con, """
        SELECT me.complex_code, s.rank_no, nb.complex_code AS neighbor_code, nb.complex_name AS neighbor_name,
               s.distance, f.fee_m2_median AS neighbor_fee
        FROM mart_similar s
        JOIN dim_complex me ON me.complex_key = s.complex_key AND me.is_current = 1
        JOIN dim_complex nb ON nb.complex_key = s.neighbor_key
        JOIN mart_complex_fee f ON f.complex_key = s.neighbor_key""")


def build_factor(con) -> pd.DataFrame:
    """api/db_data.explain_factors 와 같은 계산을 분석 단지 전체에 대해 한 번에"""
    num_cols = [KOR_TO_COL[v] for v in REG_NUM]
    log_cols = [KOR_TO_COL[v] for v in REG_LOG1P]
    sel = [f"percentile_cont(0.5) WITHIN GROUP (ORDER BY {c}) AS {c}" for c in num_cols]
    sel += [f"percentile_cont(0.5) WITHIN GROUP (ORDER BY ln({c} + 1)) AS log_{c}" for c in log_cols]
    mrow = con.execute(text(f"SELECT {', '.join(sel)} FROM dim_complex WHERE is_current = 1 AND use_flag = 1")
                       ).mappings().one()
    med = {v: mrow[KOR_TO_COL[v]] for v in REG_NUM}
    med.update({v: mrow[f"log_{KOR_TO_COL[v]}"] for v in REG_LOG1P})
    coef = {t: c for t, c in con.execute(text("SELECT term, coef FROM mart_factor")).all()}
    cat_mean = {}
    for v in REG_CAT:
        col = KOR_TO_COL[v]
        rows = con.execute(text(f"SELECT {col}, COUNT(*) FROM dim_complex WHERE is_current = 1 "
                                f"AND use_flag = 1 AND {col} IS NOT NULL GROUP BY {col}")).all()
        total = sum(n for _, n in rows)
        cat_mean[v] = sum(n * coef.get(f"C(Q('{v}'))[T.{c}]", 0.0) for c, n in rows) / total if total else 0.0

    cols = ", ".join(KOR_TO_COL.values())
    rows = con.execute(text(f"SELECT complex_code, {cols} FROM dim_complex WHERE is_current = 1 AND use_flag = 1")
                       ).mappings().all()
    out = []
    for row in rows:
        impacts = []
        for v in REG_NUM:
            val, c = row[KOR_TO_COL[v]], coef.get(f"Q('{v}')")
            if val is None or c is None or med.get(v) is None:
                continue
            impacts.append((v, c * (val - med[v])))
        for v in REG_LOG1P:
            val, c = row[KOR_TO_COL[v]], coef.get(f"Q('log_{v}')")
            if val is None or c is None or med.get(v) is None:
                continue
            impacts.append((v, c * (math.log1p(val) - med[v])))
        for v in REG_CAT:
            cv = row[KOR_TO_COL[v]]
            if cv is None:
                continue
            impacts.append((v, coef.get(f"C(Q('{v}'))[T.{cv}]", 0.0) - cat_mean[v]))
        res = [{"variable": v, "direction": "양(+)" if lc > 0 else "음(-)",
                "pct": round((math.exp(lc) - 1) * 100, 1), "description": FACTOR_DESC[v]} for v, lc in impacts]
        res.sort(key=lambda x: abs(x["pct"]), reverse=True)        # 같은 순서 규칙 (안정 정렬)
        for i, r in enumerate(res, 1):
            out.append({"complex_code": row["complex_code"], "rank_no": i, **r})
    return pd.DataFrame(out)


def build_item(con) -> pd.DataFrame:
    df = q(con, """
        SELECT complex_code, item_name, MAX(my_fee_m2) AS my_fee_m2,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY neighbor_fee_m2) AS nb_median
        FROM v_similar_item_compare GROUP BY complex_code, item_name""")
    df["diff"] = df["my_fee_m2"] - df["nb_median"]
    return df[(df["my_fee_m2"] >= 1) | (df["nb_median"] >= 1)]


def build_monthly(con) -> pd.DataFrame:
    df = q(con, """
        SELECT c.complex_code, f.month_key, SUM(f.amount_per_m2) AS fee, BOOL_AND(s.fee_status = 'ok') AS ok
        FROM fact_fee f
        JOIN dim_complex c    ON c.complex_key = f.complex_key AND c.is_current = 1
        JOIN dim_fee_item i   ON i.item_key = f.item_key
        JOIN dim_fee_status s ON s.status_key = f.status_key
        WHERE i.fee_class = '공용관리비'
        GROUP BY c.complex_code, f.month_key""")
    df = df[df["ok"] & df["fee"].notna()]
    return df[["complex_code", "month_key", "fee"]]


def copy_df(con, table: str, df: pd.DataFrame):
    import io
    buf = io.StringIO()
    df.to_csv(buf, index=False, header=False, na_rep="\\N")
    buf.seek(0)
    with con.connection.dbapi_connection.cursor() as cur:
        with cur.copy(f"COPY {table} ({', '.join(df.columns)}) FROM STDIN WITH (FORMAT csv, NULL '\\N')") as cp:
            cp.write(buf.read())


CHECKS = [
    ("분석 단지 수 = 리포트 단지 수(대표값 있음)",
     "SELECT (SELECT COUNT(*) FROM v_complex_card) - (SELECT COUNT(*) FROM mart_report_complex "
     "WHERE use_flag = 1 AND fee_m2_median IS NOT NULL)"),
    ("결정요인 없는 분석 단지",
     "SELECT COUNT(*) FROM mart_report_complex r WHERE use_flag = 1 AND NOT EXISTS "
     "(SELECT 1 FROM mart_report_factor f WHERE f.complex_code = r.complex_code)"),
    ("유사단지 없는 분석·신축 단지",
     "SELECT COUNT(*) FROM mart_report_complex r WHERE (use_flag = 1 OR complex_status = '신축') AND NOT EXISTS "
     "(SELECT 1 FROM mart_report_similar s WHERE s.complex_code = r.complex_code)"),
    ("리포트 마트 단지코드 중복", "SELECT COUNT(*) - COUNT(DISTINCT complex_code) FROM mart_report_complex"),
]


def check(con):
    bad = 0
    for name, sql in CHECKS:
        n = con.execute(text(sql)).scalar()
        print(f"  [{'OK ' if n == 0 else 'NG '}] {name}: {n}")
        bad += n != 0
    if bad:
        raise SystemExit("mart_report 검증 실패 — 위 NG 항목 확인 (DB 변경은 되돌림)")


def main():
    t0 = time.time()
    with engine().begin() as con:
        complex_, gu, seoul = build_complex(con)
        sim, fac, item, mon = build_similar(con), build_factor(con), build_item(con), build_monthly(con)
        con.execute(text(DDL))
        for name, df in [("mart_report_complex", complex_), ("mart_report_gu", gu), ("mart_report_similar", sim),
                         ("mart_report_factor", fac), ("mart_report_item", item), ("mart_report_monthly", mon)]:
            if "households" in df:
                df = df.astype({"households": "Int64"})
            for c in ("use_flag", "n_months", "n", "rank_no", "month_key"):
                if c in df:
                    df = df.astype({c: "Int64"})
            copy_df(con, name, df)
            print(f"  {name}: {len(df):,}행")
        # fee_dev·fee_reader 권한은 sql/90_team_roles.sql 의 기본 권한으로 자동 부여
        check(con)
    print(f"mart_report 완료 ({time.time() - t0:.0f}초, 서울 중앙값 {seoul:,.1f}원)")


if __name__ == "__main__":
    main()
