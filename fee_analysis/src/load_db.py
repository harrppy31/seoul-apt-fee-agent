"""전처리 완료 CSV → DB 적재 (스키마 생성 → 차원 → 팩트 → Mart → 검증)

실행:  python src/load_db.py           # 적재 + 검증
      python src/load_db.py --check   # 검증만 (knn.py·regression.py 실행 후)
- 단지 파일(complex_analysis_dataset.csv)은 필수
- 월별 파일(fee_monthly_flagged.csv)이 data/ 에 있으면 fact_fee 도 적재
- 유사단지·회귀 Mart는 knn.py / regression.py 가 채운다
"""
from __future__ import annotations

import pandas as pd
from sqlalchemy import text

import config as C
from db import complex_keys, engine, log, run_sql_file

DIM_COMPLEX_MAP = {      # CSV 컬럼 → DB 컬럼
    C.ID: "complex_code", C.NAME: "complex_name", "주소": "address", C.GU: "gu",
    "동리": "dong", "분양형태": "sale_type", "단지유형": "complex_type",
    "난방방식": "heating", "복도유형": "corridor", "관리방식": "mgmt_type",
    "세대수": "households", "동수": "buildings", "최고층수": "max_floor",
    "사용승인일": "approval_date", "건축연령": "building_age",
    "전용면적합계": "priv_area_total", "세대당_평균전용면적": "avg_priv_area",
    "전용60이하세대수_비율": "ratio_le60", "전용60초과85이하세대수_비율": "ratio_60_85",
    "전용85초과135이하세대수_비율": "ratio_85_135", "전용136이상세대수_비율": "ratio_gt135",
    "관리인원_100세대당": "mgmt_staff_100", "경비인원_100세대당": "guard_staff_100",
    "청소인원_100세대당": "clean_staff_100", "승강기_100세대당": "elevator_100",
    "주차대수_100세대당": "parking_100", "지하철역_도보분": "subway_walk_min",
    "세대수_검증상태": "chk_households", "전용면적합계_검증상태": "chk_priv_area",
    "관리인원수_검증상태": "chk_mgmt_staff", "경비인원수_검증상태": "chk_guard_staff",
    "청소인원수_검증상태": "chk_clean_staff", "최고층수_검증상태": "chk_max_floor",
    C.USE: "use_flag", "제외사유": "exclude_reason",
    "분모면적": "denom_area", "분모출처": "denom_source", "분모확인필요": "denom_check",
}
FLAG_COLS = ["use_flag", "denom_check"]      # True/False 든 0/1 이든 정수로 저장
FEE_STATUSES = ["ok", "mismatch", "not_reported"]


def load_dims(con, df: pd.DataFrame):
    cols = [c for c in DIM_COMPLEX_MAP if c in df.columns]      # 분모 컬럼이 없는 예전 파일도 허용
    dc = df[cols].rename(columns=DIM_COMPLEX_MAP).copy()
    for c in FLAG_COLS:
        if c in dc:
            dc[c] = dc[c].map({True: 1, False: 0, "True": 1, "False": 0, 1: 1, 0: 0}).astype("Int64")
    dc["complex_name"] = dc["complex_name"].fillna(dc["complex_code"])
    dc["valid_from"] = C.PERIOD.split("-")[0]
    dc.insert(0, "complex_key", range(1, len(dc) + 1))
    dc.to_sql("dim_complex", con, if_exists="append", index=False, method="multi", chunksize=500)
    log(con, "dim", "dim_complex", len(dc))

    items = pd.DataFrame({
        "item_key": range(1, len(C.ITEMS) + 1), "item_name": C.ITEMS,
        "item_group": [C.ITEM_GROUP.get(i, i) for i in C.ITEMS],
        "fee_class": "공용관리비",
        "is_staff": [int(i in C.STAFF_ITEMS) for i in C.ITEMS]})
    items.to_sql("dim_fee_item", con, if_exists="append", index=False)

    rows = [(st, o, n) for st in FEE_STATUSES for o in (0, 1) for n in (0, 1)]
    pd.DataFrame([{"status_key": k + 1, "fee_status": st, "is_outlier": o, "has_negative": n,
                   "use_in_stat": int(st == "ok" and o == 0)} for k, (st, o, n) in enumerate(rows)]
                 ).to_sql("dim_fee_status", con, if_exists="append", index=False)

    months = month_range()
    pd.DataFrame({"month_key": [int(m.strftime("%Y%m")) for m in months],
                  "year": months.year, "month": months.month, "quarter": months.quarter,
                  "is_heating": [int(m.month in (11, 12, 1, 2, 3)) for m in months]}
                 ).to_sql("dim_month", con, if_exists="append", index=False)


def month_range() -> pd.PeriodIndex:
    """월별 파일이 있으면 그 기간 전체, 없으면 대표값 기간"""
    if C.MONTHLY_FILE.exists():
        ym = pd.read_csv(C.MONTHLY_FILE, usecols=[C.M_MONTH])[C.M_MONTH].astype(str)
        start, end = ym.min(), ym.max()
    else:
        start, end = C.PERIOD.split("-")
    return pd.period_range(f"{start[:4]}-{start[4:]}", f"{end[:4]}-{end[4:]}", freq="M")


def load_fact(con):
    """월별 파일(항목이 열) → 항목을 행으로 펼쳐 fact_fee 에 COPY 로 적재"""
    if not C.MONTHLY_FILE.exists():
        log(con, "fact", "fact_fee", 0, "월별 파일 없음 - 건너뜀")
        print(f"  fact_fee: 월별 파일이 없어 건너뜀 ({C.MONTHLY_FILE.name})")
        return
    use = [C.ID, C.M_MONTH, C.M_STATUS, C.M_OUTLIER, C.M_NEGATIVE, C.M_RECENT] \
        + C.ITEMS + [f"{i}_전용당" for i in C.ITEMS]
    m = pd.read_csv(C.MONTHLY_FILE, dtype={C.ID: str}, usecols=use, low_memory=False)
    ck = complex_keys(con)
    ik = dict(con.execute(text("SELECT item_name, item_key FROM dim_fee_item")).all())
    sk = {(st, o, n): k for k, st, o, n in con.execute(text(
        "SELECT status_key, fee_status, is_outlier, has_negative FROM dim_fee_status")).all()}

    base = pd.DataFrame({
        "complex_key": m[C.ID].map(ck),
        "month_key": m[C.M_MONTH].astype(int),
        "status_key": [sk.get((s_, int(o), int(n))) for s_, o, n in
                       zip(m[C.M_STATUS], m[C.M_OUTLIER].fillna(0), m[C.M_NEGATIVE].fillna(0))],
        "in_recent12": m[C.M_RECENT].fillna(0).astype(int)})
    bad = base[["complex_key", "status_key"]].isna().any(axis=1)
    if bad.any():
        print(f"  fact_fee: 단지코드·상태 매칭 실패 {int(bad.sum())}행 제외")

    parts = []
    for item in C.ITEMS:
        p_ = base.assign(item_key=ik[item], amount=m[item], amount_per_m2=m[f"{item}_전용당"])
        parts.append(p_[~bad])
    f = pd.concat(parts, ignore_index=True)
    f = f.astype({"complex_key": int, "status_key": int})
    cols = ["complex_key", "month_key", "item_key", "status_key", "amount", "amount_per_m2", "in_recent12"]
    copy_df(con, "fact_fee", f[cols])
    log(con, "fact", "fact_fee", len(f), f"월별 {len(m)}행 × 항목 {len(C.ITEMS)}개, 매칭 실패 {int(bad.sum())}")
    print(f"  fact_fee: {len(f):,}행 적재")


def copy_df(con, table: str, df: pd.DataFrame):
    """대량 적재는 PostgreSQL COPY 사용 (to_sql 보다 수십 배 빠름)"""
    import io
    buf = io.StringIO()
    df.to_csv(buf, index=False, header=False, na_rep="\\N")
    buf.seek(0)
    raw = con.connection.dbapi_connection
    with raw.cursor() as cur:
        with cur.copy(f"COPY {table} ({', '.join(df.columns)}) FROM STDIN WITH (FORMAT csv, NULL '\\N')") as cp:
            while chunk := buf.read(1 << 20):
                cp.write(chunk)


NEWBUILD_MAP = {   # 신축 목록 CSV → dim_complex
    "아파트명": "complex_name", "주소": "address", "시군구": "gu", "세대수_공급": "households",
    "단지유형": "complex_type", "난방방식": "heating", "복도유형": "corridor", "동수": "buildings",
    "세대당_평균전용면적": "avg_priv_area", "전용60이하세대수_비율": "ratio_le60",
    "전용60초과85이하세대수_비율": "ratio_60_85", "전용85초과135이하세대수_비율": "ratio_85_135",
    "건축연령": "building_age", "입주예정월": "move_in_month", "데이터출처": "data_source",
}
SALE_TYPE = {"분양": "분양", "임대": "임대", "분양임대": "혼합"}


def _norm(name) -> str:
    import re
    return re.sub(r"[\s()]|아파트", "", str(name))


def load_newbuild(con):
    """신축 목록 → dim_complex.
    이미 dim_complex 에 있는 단지(K-apt 신규 등록, 관리비 이력 없음)는 새로 넣지 않고 그 행을 '신축'으로 바꾼다.
    없는 단지는 임시 코드(N0001 …)로 추가한다."""
    if not C.NEWBUILD_FILE.exists():
        print(f"  신축: 목록 파일이 없어 건너뜀 ({C.NEWBUILD_FILE.name})")
        return
    nb = pd.read_csv(C.NEWBUILD_FILE)
    nb["_key"] = nb.get("매칭근거", nb["아파트명"]).map(_norm)
    nb["아파트명"] = nb["아파트명"].str.strip()
    cur = pd.DataFrame(con.execute(text(
        "SELECT complex_key, complex_code, complex_name, gu, use_flag FROM dim_complex WHERE is_current = 1")).all(),
        columns=["complex_key", "complex_code", "name_db", "gu_db", "use_flag"])
    cur["_key"] = cur["name_db"].map(_norm)
    m = nb.merge(cur, on=["_key"], how="left")
    m = m[m["gu_db"].isna() | (m["gu_db"] == m["시군구"])]          # 이름이 같아도 구가 다르면 다른 단지
    m = m.drop_duplicates("아파트명")
    vals = m[list(NEWBUILD_MAP)].rename(columns=NEWBUILD_MAP)
    vals["sale_type"] = m["사업유형"].map(SALE_TYPE)
    vals["building_age"] = vals["building_age"].fillna(0.0)

    exist = m["complex_key"].notna()
    hit_active = m.loc[exist & (m["use_flag"] == 1), "아파트명"].tolist()
    if hit_active:
        print(f"  신축: 이미 관리비 분석 대상인 단지는 신축에서 제외 → {hit_active}")
        keep = ~(exist & (m["use_flag"] == 1))
        m, vals, exist = m[keep], vals[keep], exist[keep]

    # 1) 이미 있는 단지: 신축 표시 + 비어 있는 값만 신축 목록 값으로 채움
    for (_, row), (_, v) in zip(m[exist].iterrows(), vals[exist].iterrows()):
        sets = ["complex_status = '신축'", "move_in_month = :move_in_month", "building_age = 0"]
        params = {"k": int(row["complex_key"]), "move_in_month": v["move_in_month"]}
        for col in ["households", "avg_priv_area", "ratio_le60", "ratio_60_85", "ratio_85_135",
                    "complex_type", "heating", "corridor", "buildings", "sale_type", "address"]:
            if pd.notna(v[col]):
                sets.append(f"{col} = COALESCE({col}, :{col})"); params[col] = v[col]
        con.execute(text(f"UPDATE dim_complex SET {', '.join(sets)} WHERE complex_key = :k"), params)

    # 2) 없는 단지: 새로 추가
    new = vals[~exist].copy()
    if len(new):
        start = con.execute(text("SELECT COALESCE(MAX(complex_key), 0) FROM dim_complex")).scalar() + 1
        new.insert(0, "complex_key", range(start, start + len(new)))
        new.insert(1, "complex_code", [f"{C.NEWBUILD_CODE_PREFIX}{i:04d}" for i in range(1, len(new) + 1)])
        new["complex_status"] = "신축"; new["use_flag"] = 0
        new["exclude_reason"] = "신축(관리비 이력 없음)"
        new["valid_from"] = C.PERIOD.split("-")[0]
        new.to_sql("dim_complex", con, if_exists="append", index=False, method="multi")
    log(con, "dim", "dim_complex", len(m), f"신축: 기존 행 갱신 {int(exist.sum())}, 신규 {len(new)}")
    print(f"  신축: {len(m)}개 (기존 행 갱신 {int(exist.sum())}, 신규 추가 {len(new)})")


def load_marts(con, df: pd.DataFrame):
    ck = complex_keys(con)
    has = df[df[C.Y].notna()]
    fee = pd.DataFrame({"complex_key": has[C.ID].map(ck), "fee_m2_median": has[C.Y],
                        "fee_m2_p25": has["공용관리비_전용당_p25"],
                        "fee_m2_p75": has["공용관리비_전용당_p75"],
                        "n_months": has["대표값_개월수"], "period": C.PERIOD})
    fee.to_sql("mart_complex_fee", con, if_exists="append", index=False)
    log(con, "mart", "mart_complex_fee", len(fee))

    ik = dict(con.execute(text("SELECT item_name, item_key FROM dim_fee_item")).all())
    long = has.melt(id_vars=[C.ID], value_vars=[f"{i}_전용당_median" for i in C.ITEMS],
                    var_name="item", value_name="fee_m2_median")
    long["item_key"] = long["item"].str.replace("_전용당_median", "").map(ik)
    long["complex_key"] = long[C.ID].map(ck)
    long = long.dropna(subset=["fee_m2_median"])
    long[["complex_key", "item_key", "fee_m2_median"]].to_sql(
        "mart_complex_item", con, if_exists="append", index=False, method="multi", chunksize=5000)
    log(con, "mart", "mart_complex_item", len(long))


def run_checks(con) -> bool:
    ok = True
    from db import statements
    for q in statements("03_checks.sql"):
        name, n = con.execute(text(q)).one()
        print(f"  [{'OK ' if n == 0 else 'NG '}] {name}: {n}")
        log(con, "check", None, n, name)
        ok &= n == 0
    return ok


def main():
    import sys
    if "--check" in sys.argv:                 # 적재 없이 검증만 (knn·회귀 뒤에 실행)
        with engine().begin() as con:
            run_checks(con)
        return
    df = pd.read_csv(C.RAW_FILE, dtype={C.ID: str})
    with engine().begin() as con:          # 한 트랜잭션: 중간에 실패하면 전부 되돌림
        run_sql_file(con, "01_schema.sql")
        load_dims(con, df)
        load_newbuild(con)
        load_fact(con)
        load_marts(con, df)
        run_sql_file(con, "02_views.sql")
        print("검증 (Mart 유사단지는 knn.py 실행 후 다시 확인):")
        run_checks(con)
    print("완료:", engine().url.render_as_string(hide_password=True))
    print("다음: knn.py → regression.py → predict.py → load_db.py --check")


if __name__ == "__main__":
    main()
