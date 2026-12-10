# -*- coding: utf-8 -*-
"""mock_data.py를 대체하는 실제 DB(PostgreSQL mart) 조회 모듈.
main.py / agent.py / agent_gemini.py가 쓰는 인터페이스(함수명·반환 모양)는 mock_data.py와 동일하게 유지했다.
"""
from __future__ import annotations
import math
import re
from typing import Optional

from sqlalchemy import text

from db import engine

# ── 결정요인 회귀(mart_factor)에서 쓰는 변수 목록 (fee_analysis/src/config.py REG_* 와 동일) ──
REG_NUM = ["세대당_평균전용면적", "경비인원_100세대당", "전용60초과85이하세대수_비율",
           "청소인원_100세대당", "건축연령"]
REG_LOG1P = ["관리인원_100세대당", "동수", "전용85초과135이하세대수_비율", "지하철역_도보분"]
REG_CAT = ["단지유형", "시군구", "복도유형", "난방방식"]

_KOR_TO_COL = {   # 한글 변수명 -> dim_complex 실제 컬럼명
    "세대당_평균전용면적": "avg_priv_area", "경비인원_100세대당": "guard_staff_100",
    "전용60초과85이하세대수_비율": "ratio_60_85", "청소인원_100세대당": "clean_staff_100",
    "건축연령": "building_age", "관리인원_100세대당": "mgmt_staff_100", "동수": "buildings",
    "전용85초과135이하세대수_비율": "ratio_85_135", "지하철역_도보분": "subway_walk_min",
    "단지유형": "complex_type", "시군구": "gu", "복도유형": "corridor", "난방방식": "heating",
}

_FACTOR_DESC = {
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


def _medians() -> dict:
    """REG_NUM·REG_LOG1P 변수의 모집단(분석사용=1) 중앙값. 모듈 로드 시 1회만 DB에서 계산."""
    num_cols = [_KOR_TO_COL[v] for v in REG_NUM]
    log_cols = [_KOR_TO_COL[v] for v in REG_LOG1P]
    selects = [f"percentile_cont(0.5) WITHIN GROUP (ORDER BY {c}) AS {c}" for c in num_cols]
    selects += [f"percentile_cont(0.5) WITHIN GROUP (ORDER BY ln({c} + 1)) AS log_{c}" for c in log_cols]
    sql = f"SELECT {', '.join(selects)} FROM dim_complex WHERE is_current = 1 AND use_flag = 1"
    with engine().connect() as con:
        row = con.execute(text(sql)).mappings().one()
    out = {}
    for v in REG_NUM:
        out[v] = row[_KOR_TO_COL[v]]
    for v in REG_LOG1P:
        out[v] = row[f"log_{_KOR_TO_COL[v]}"]
    return out


_MEDIANS = None


def _get_medians() -> dict:
    global _MEDIANS
    if _MEDIANS is None:
        _MEDIANS = _medians()
    return _MEDIANS


_CAT_MEANS = None


def _get_cat_means() -> dict:
    """[B1] 범주 변수별 '서울 분석 단지 평균' 효과. 처음 한 번만 DB에서 계산.
    회귀는 범주 효과를 기준 범주(강남구·결측·계단식·개별난방) 대비로만 주므로,
    분석 단지의 범주 효과를 단지 수로 가중평균해 두고 explain_factors에서 뺀다."""
    global _CAT_MEANS
    if _CAT_MEANS is None:
        out = {}
        with engine().connect() as con:
            coef = {t: c for t, c in con.execute(text("SELECT term, coef FROM mart_factor")).all()}
            for v in REG_CAT:
                col = _KOR_TO_COL[v]
                rows = con.execute(text(
                    f"SELECT {col}, COUNT(*) FROM dim_complex "
                    f"WHERE is_current = 1 AND use_flag = 1 AND {col} IS NOT NULL GROUP BY {col}")).all()
                total = sum(n for _, n in rows)
                # 기준 범주는 mart_factor에 계수가 없으므로 0으로 계산
                out[v] = sum(n * coef.get(f"C(Q('{v}'))[T.{cat}]", 0.0) for cat, n in rows) / total if total else 0.0
        _CAT_MEANS = out
    return _CAT_MEANS


# [B22·B13·B4] 단지 이름 비교 규칙: 띄어쓰기·괄호·'아파트'를 빼고 비교
# (fee_analysis/src/load_db.py의 _norm, dashboard.py의 _norm과 같은 규칙)
_NAME_NORM_SQL = r"lower(regexp_replace(c.complex_name, '\s|\(|\)|아파트', '', 'g'))"


def _norm_name(name) -> str:
    return re.sub(r"[\s()]|아파트", "", str(name or "")).lower()


def _name_match(query: str) -> tuple[str, str, dict]:
    """[B22·B13] 이름 검색의 WHERE 조건, ORDER BY, 파라미터를 만든다.
    순서: 이름이 정확히 같은 단지 → 앞부분이 같은 단지 → 이름에 들어 있는 단지"""
    nq = _norm_name(query)
    if not nq:   # '아파트'처럼 빼고 나면 비는 검색어는 예전 방식(원문 그대로 포함 검색)
        return "c.complex_name ILIKE :q", "c.complex_name", {"q": f"%{query}%"}
    where = f"{_NAME_NORM_SQL} LIKE :q"
    order = (f"CASE WHEN {_NAME_NORM_SQL} = :q_exact THEN 0 "
             f"WHEN {_NAME_NORM_SQL} LIKE :q_prefix THEN 1 ELSE 2 END, c.complex_name")
    return where, order, {"q": f"%{nq}%", "q_exact": nq, "q_prefix": f"{nq}%"}


# ═════ [M1] 조회용 마트(mart_report_*) ═════
# 예전에는 단지 하나를 보여 줄 때 쿼리 12번(월별 추이는 fact_fee 190만 행 집계)을 날렸다.
# 이제 fee_analysis/src/marts/mart_report.py 가 미리 계산해 둔 값을 단지당 쿼리 1번으로 가져온다.
# 함수 이름·반환 형식·숫자는 예전과 똑같다 (전 단지 비교 검증 완료).
import json
import time

_BUNDLE_TTL = 600            # 초. 대시보드 st.cache_data(ttl=600) 와 같게
_bundle_cache: dict = {}

_BUNDLE_SQL = """
SELECT r.*,
  (SELECT json_agg(json_build_object('n', s.neighbor_name, 'd', s.distance, 'f', s.neighbor_fee)
                   ORDER BY s.rank_no) FROM mart_report_similar s WHERE s.complex_code = r.complex_code) AS sim,
  (SELECT json_agg(json_build_object('v', f.variable, 'dir', f.direction, 'p', f.pct, 'desc', f.description)
                   ORDER BY f.rank_no) FROM mart_report_factor f WHERE f.complex_code = r.complex_code) AS fac,
  (SELECT json_agg(json_build_object('i', i.item_name, 'my', i.my_fee_m2, 'nb', i.nb_median, 'd', i.diff))
                   FROM mart_report_item i WHERE i.complex_code = r.complex_code) AS items,
  (SELECT json_agg(json_build_object('m', m.month_key, 'f', m.fee) ORDER BY m.month_key)
                   FROM mart_report_monthly m WHERE m.complex_code = r.complex_code) AS monthly
FROM mart_report_complex r WHERE r.complex_code = :code
"""


def report_bundle(단지코드: str) -> Optional[dict]:
    """[M1] 단지 하나에 필요한 값 전부 (기본정보·대표값·순위·유사단지·결정요인·항목·월별)를 쿼리 1번으로.
    결과는 _BUNDLE_TTL 초 동안 메모리에 보관한다. 없는 단지코드면 None."""
    hit = _bundle_cache.get(단지코드)
    if hit and time.time() - hit[0] < _BUNDLE_TTL:
        return hit[1]
    with engine().connect() as con:
        row = con.execute(text(_BUNDLE_SQL), {"code": 단지코드}).mappings().first()
    b = None
    if row is not None:
        b = dict(row)
        for k in ("sim", "fac", "items", "monthly"):
            v = b[k]
            b[k] = (json.loads(v) if isinstance(v, str) else v) or []
    _bundle_cache[단지코드] = (time.time(), b)
    return b


def clear_cache():
    """[M1] DB를 다시 적재한 뒤 바로 반영하고 싶을 때"""
    _bundle_cache.clear()


def find_by_name(query: str, limit: int = 5, include_newbuild: bool = True) -> list[dict]:
    where, order, params = _name_match(query)   # [B22·B13]
    sql = f"""
        SELECT c.complex_code AS "단지코드", c.complex_name AS "단지명", c.address AS "주소",
               c.gu AS "시군구", c.households AS "세대수", c.complex_type AS "단지유형",
               f.fee_m2_median AS "공용관리비_전용당"
        FROM dim_complex c JOIN mart_complex_fee f ON f.complex_key = c.complex_key
        WHERE c.is_current = 1 AND c.use_flag = 1 AND {where}
        ORDER BY {order}
        LIMIT :limit
    """
    with engine().connect() as con:
        rows = con.execute(text(sql), {**params, "limit": limit}).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["공용관리비_전용당"] = round(d["공용관리비_전용당"], 1) if d["공용관리비_전용당"] is not None else None
        d["데이터상태"] = "기존단지"
        out.append(d)
    if include_newbuild and len(out) < limit:
        nb_sql = f"""
            SELECT c.complex_code AS "단지코드", c.complex_name AS "단지명", NULL AS "주소",
                   c.gu AS "시군구", c.households AS "세대수", c.complex_type AS "단지유형",
                   p.pred_fee_m2 AS "공용관리비_전용당"
            FROM dim_complex c JOIN mart_prediction p ON p.complex_key = c.complex_key
            WHERE c.is_current = 1 AND c.complex_status = '신축' AND {where}
            ORDER BY {order}
            LIMIT :limit
        """
        with engine().connect() as con:
            nb_rows = con.execute(text(nb_sql), {**params, "limit": limit - len(out)}).mappings().all()
        for r in nb_rows:
            d = dict(r)
            d["공용관리비_전용당"] = round(d["공용관리비_전용당"], 1) if d["공용관리비_전용당"] is not None else None
            d["데이터상태"] = "신축단지"
            out.append(d)
    return out


def count_by_name(query: str, include_newbuild: bool = True) -> int:
    """[B2] find_by_name과 같은 규칙으로 찾은 단지의 전체 개수 (기존 단지 + 신축)"""
    where, _, params = _name_match(query)
    q = {"q": params["q"]}
    sql = f"""SELECT COUNT(*) FROM dim_complex c JOIN mart_complex_fee f ON f.complex_key = c.complex_key
              WHERE c.is_current = 1 AND c.use_flag = 1 AND {where}"""
    nb_sql = f"""SELECT COUNT(*) FROM dim_complex c JOIN mart_prediction p ON p.complex_key = c.complex_key
                 WHERE c.is_current = 1 AND c.complex_status = '신축' AND {where}"""
    with engine().connect() as con:
        n = con.execute(text(sql), q).scalar()
        if include_newbuild:
            n += con.execute(text(nb_sql), q).scalar()
    return n


def filter_complexes(시군구: Optional[str] = None, 세대수_min: Optional[int] = None,
                      세대수_max: Optional[int] = None, 관리비_min: Optional[float] = None,
                      관리비_max: Optional[float] = None, 단지유형: Optional[str] = None,
                      limit: int = 10, 정렬: Optional[str] = None, 세대수_목표: Optional[int] = None):
    """[B3·B14] 정렬: '관리비_낮은순' / '관리비_높은순'. 세대수_목표: 그 세대수에 가까운 순으로.
    둘 다 없으면 예전과 같은 순서(complex_key). 다른 정렬 값은 무시한다."""
    where = ["c.is_current = 1", "c.use_flag = 1"]
    params: dict = {}
    if 시군구:
        where.append("c.gu = :gu"); params["gu"] = 시군구
    if 세대수_min is not None:
        where.append("c.households >= :hmin"); params["hmin"] = 세대수_min
    if 세대수_max is not None:
        where.append("c.households <= :hmax"); params["hmax"] = 세대수_max
    if 관리비_min is not None:
        where.append("f.fee_m2_median >= :fmin"); params["fmin"] = 관리비_min
    if 관리비_max is not None:
        where.append("f.fee_m2_median <= :fmax"); params["fmax"] = 관리비_max
    if 단지유형:
        where.append("c.complex_type = :ctype"); params["ctype"] = 단지유형
    where_sql = " AND ".join(where)
    # [B3·B14] 정렬 (관리비 → 세대수 목표 → 예전 순서)
    order, order_params = [], {}
    if 정렬 == "관리비_낮은순":
        order.append("f.fee_m2_median ASC NULLS LAST")
    elif 정렬 == "관리비_높은순":
        order.append("f.fee_m2_median DESC NULLS LAST")
    if 세대수_목표 is not None:
        order.append("abs(c.households - :htarget) ASC NULLS LAST"); order_params["htarget"] = 세대수_목표
    order.append("c.complex_key")
    count_sql = f"SELECT COUNT(*) FROM dim_complex c JOIN mart_complex_fee f ON f.complex_key = c.complex_key WHERE {where_sql}"
    rows_sql = f"""
        SELECT c.complex_code AS "단지코드", c.complex_name AS "단지명", c.gu AS "시군구",
               c.households AS "세대수", c.complex_type AS "단지유형",
               f.fee_m2_median AS "공용관리비_전용당"
        FROM dim_complex c JOIN mart_complex_fee f ON f.complex_key = c.complex_key
        WHERE {where_sql} ORDER BY {", ".join(order)} LIMIT :limit
    """
    with engine().connect() as con:
        total = con.execute(text(count_sql), params).scalar()
        rows = con.execute(text(rows_sql), {**params, **order_params, "limit": limit}).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["공용관리비_전용당"] = round(d["공용관리비_전용당"], 1) if d["공용관리비_전용당"] is not None else None
        d["데이터상태"] = "기존단지"
        out.append(d)
    return out, total


def is_newbuild_code(단지코드: str) -> Optional[str]:
    """단지코드가 신축(관리비 이력 없음) 상태면 단지명을, 아니면 None을 반환."""
    sql = """
        SELECT complex_name FROM dim_complex
        WHERE is_current = 1 AND complex_code = :code AND complex_status = '신축'
    """
    with engine().connect() as con:
        row = con.execute(text(sql), {"code": 단지코드}).first()
    return row[0] if row else None


def get_by_code(단지코드: str) -> Optional[dict]:
    b = report_bundle(단지코드)   # [M1]
    if not b or b["fee_m2_median"] is None:
        return None
    return {"complex_code": b["complex_code"], "단지명": b["complex_name"],
            "공용관리비_전용당_median": b["fee_m2_median"], "fee_m2_p25": b["fee_m2_p25"],
            "fee_m2_p75": b["fee_m2_p75"], "n_months": b["n_months"]}


def _neighbors(단지코드: str, top_n: int = 10) -> list[dict]:
    """mart_similar 기반 Gower 최근접 단지 (기존·신축 단지 코드 모두에서 동작). [M1] 마트에서 읽음"""
    b = report_bundle(단지코드)
    if not b:
        return []
    return [{"단지명": s["n"], "gower_거리": s["d"], "fee": s["f"]} for s in b["sim"][:top_n]]


def find_similar(단지코드: str, top_n: int = 10) -> Optional[dict]:
    b = report_bundle(단지코드)   # [M1]
    if not b or b["fee_m2_median"] is None:
        return None
    base = {"단지명": b["complex_name"], "fee": b["fee_m2_median"]}
    neighbors = _neighbors(단지코드, top_n)
    base_fee = base["fee"]
    sims = []
    for r in neighbors:
        diff_pct = (r["fee"] - base_fee) / base_fee * 100
        sims.append({
            "단지명": r["단지명"], "gower_거리": round(r["gower_거리"], 3),
            "공용관리비_전용당": round(r["fee"], 1), "차이_퍼센트": round(diff_pct, 1),
        })
    if not sims:
        return None
    fees = sorted(s["공용관리비_전용당"] for s in sims)
    median_fee = fees[len(fees) // 2] if len(fees) % 2 else (fees[len(fees)//2 - 1] + fees[len(fees)//2]) / 2
    gap = (base_fee - median_fee) / median_fee * 100
    평가 = "저렴함" if gap < -3 else ("비쌈" if gap > 3 else "비슷함")
    return {
        "기준단지": {"단지명": base["단지명"], "공용관리비_전용당": round(base_fee, 1)},
        "유사단지": sims,
        "유사단지_중앙값": round(median_fee, 1),
        "적정성_평가": 평가,
        "평가_근거": f"유사단지 {len(sims)}곳 중앙값 대비 {abs(round(gap, 1))}% {'저렴' if gap < 0 else '비쌈'}",
    }


def get_newbuild_by_code(단지코드: str) -> Optional[dict]:
    """estimate_fee 등에서 신축 단지 코드로 예측값을 바로 조회할 때 사용 (유사단지 조회 없이 예측값만)."""
    sql = """
        SELECT c.complex_code, c.complex_name AS "아파트명", p.pred_fee_m2 AS "예측값", p.pred_low, p.pred_high,
               p.model_name, p.error_metric, p.error_value
        FROM dim_complex c JOIN mart_prediction p ON p.complex_key = c.complex_key
        WHERE c.is_current = 1 AND c.complex_status = '신축' AND c.complex_code = :code
    """
    with engine().connect() as con:
        row = con.execute(text(sql), {"code": 단지코드}).mappings().first()
    return dict(row) if row else None


def get_newbuild_by_name(아파트명: str, top_n: int = 10) -> Optional[dict]:
    # [B4] 띄어쓰기·괄호·'아파트'를 빼고 '정확히 같은 이름'만 찾음 (비슷한 이름까지 넓히지 않음)
    sql = f"""
        SELECT c.complex_code, c.complex_name AS "아파트명", p.pred_fee_m2 AS "예측값", p.pred_low, p.pred_high,
               p.model_name, p.error_metric, p.error_value
        FROM dim_complex c JOIN mart_prediction p ON p.complex_key = c.complex_key
        WHERE c.is_current = 1 AND c.complex_status = '신축' AND {_NAME_NORM_SQL} = :name
    """
    with engine().connect() as con:
        row = con.execute(text(sql), {"name": _norm_name(아파트명)}).mappings().first()
    if row is None:
        return None
    out = dict(row)
    neighbors = _neighbors(out["complex_code"], top_n)
    out["유사단지_Top10"] = [
        {"단지명": n["단지명"], "gower_거리": round(n["gower_거리"], 3),
         "공용관리비_전용당": round(n["fee"], 1)}
        for n in neighbors
    ]
    return out


def explain_factors(단지코드: str) -> Optional[dict]:
    """[M1] 계산은 mart_report.py 가 미리 해 둠 ([B1] 서울 평균 단지 대비, [B18] 분석 단지 중앙값 기준)"""
    b = report_bundle(단지코드)
    if not b or b["use_flag"] != 1:
        return None
    results = [{"변수": f["v"], "영향": f["dir"], "기여도_추정_퍼센트": f["p"], "설명": f["desc"]}
               for f in b["fac"]]
    out = {"단지명": b["complex_name"], "주요_결정요인": results[:5]}
    if b["vs_seoul_text"]:
        out["전체평균_대비"] = b["vs_seoul_text"]
    return out



# ═════ [M1] dashboard.py 전용 조회 (예전 SQL 과 같은 결과) ═════
_GU_MEDIAN: dict = {}


def dash_gu_median(gu: str) -> Optional[float]:
    if not _GU_MEDIAN:
        with engine().connect() as con:
            _GU_MEDIAN.update(dict(con.execute(text("SELECT gu, gu_median FROM mart_report_gu")).all()))
    return _GU_MEDIAN.get(gu)


def dash_fee_rank(단지코드: str) -> Optional[float]:
    b = report_bundle(단지코드)
    return b["fee_rank_pct"] if b else None


def dash_complex_info(단지코드: str) -> dict:
    b = report_bundle(단지코드)
    if not b:
        return {}
    keys = ["complex_code", "complex_name", "gu", "complex_type", "households", "building_age",
            "avg_priv_area", "complex_status"]
    return {k: b[k] for k in keys}


def dash_monthly_rows(단지코드: str) -> list[dict]:
    """[{"month_key", "fee"}] — 품질 ok 이고 값이 있는 달만, 월 순서"""
    b = report_bundle(단지코드)
    return [{"month_key": m["m"], "fee": m["f"]} for m in (b["monthly"] if b else [])]


def dash_item_rows(단지코드: str) -> list[dict]:
    """[{"항목", "내 단지", "유사단지 중앙값", "차이"}] — 1원 미만 항목은 이미 빠져 있음"""
    b = report_bundle(단지코드)
    return [{"항목": i["i"], "내 단지": i["my"], "유사단지 중앙값": i["nb"], "차이": i["d"]}
            for i in (b["items"] if b else [])]
