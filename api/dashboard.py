# -*- coding: utf-8 -*-
"""서울 아파트 관리비 리포트 — 최종 화면 (3번: 프론트)

오른쪽: 단지 리포트 (대시보드). Gemini를 쓰지 않고 DB를 바로 조회한다 → 호출 한도와 무관하게 항상 동작.
         문장은 정해진 틀에 DB 숫자만 넣어 만든다(템플릿). LLM이 지어내는 문장 없음.
왼쪽  : 관리비 챗봇. agent_gemini.py의 규칙·도구·모델을 그대로 쓰고,
         오른쪽에서 보고 있는 단지를 질문에 같이 알려 주고(매번 검색하지 않아도 되고 '이 단지'가 분명해짐),
         챗봇이 단지 하나를 찾으면 오른쪽 리포트도 그 단지로 바뀐다.
사이드바: 개발자 모드 (모델 선택, 도구 원본 결과, 채점·메모, CSV 내보내기).

실행 (캡디관리비 폴더에서):  streamlit run api/dashboard.py
필요: pip install streamlit,  api/.env 의 FEE_DB_URL,  환경변수 GEMINI_API_KEY (챗봇만)
"""
from __future__ import annotations

import csv
import functools
import html
import io
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_gemini as ag   # SYSTEM_PROMPT, TOOLS, MODEL (2번 코드 그대로)
import db_data as md        # DB 조회 (2번 코드 그대로)

st.set_page_config(page_title="서울 아파트 관리비 리포트", layout="wide", initial_sidebar_state="collapsed")

# ───────────────────────── 색 (역할별로 고정) ─────────────────────────
BLUE = "#257de0"     # 내 단지 / 관리비를 내리는 요인 / 기본 선
ORANGE = "#f47230"   # 신축 예측 / 비교 대상(유사단지 중앙값)
RED = "#ec4647"      # 관리비를 올리는 요인
GRAY = "#c9ced6"     # 비교용 막대(유사단지)
INK = "#191919"
INK2 = "#666666"
GRID = "#eeeeee"

GEMINI_TIMEOUT_SEC = 60   # Gemini 요청 하나가 이 시간을 넘기면 끊음
ALT_MODEL = getattr(ag, "FALLBACK_MODEL", "gemini-3.5-flash-lite")   # 기본 모델이 한도(429)·과부하(503)일 때 쓰는 예비 모델
GRADES = ["미채점", "통과", "부분 통과", "실패"]
EXAMPLES = ["힐스테이트상도센트럴파크", "잠실엘스", "흑석자이", "디에이치방배"]

st.markdown(f"""
<style>
.block-container {{padding-top: 3rem; padding-bottom: 2rem; max-width: 1440px;}}
.hero-title {{font-size: 1.85rem; font-weight: 700; color: {INK}; margin: 0;}}
.hero-sub {{color: {INK2}; font-size: .95rem; margin: .2rem 0 .4rem;}}
.cx-name {{font-size: 1.6rem; font-weight: 700; color: {INK}; margin-right: .4rem;}}
.chip {{display: inline-block; padding: 2px 10px; margin: 2px 4px 2px 0; border-radius: 999px;
        font-size: .82rem; background: #f1f3f5; color: #444; vertical-align: middle;}}
.chip-old {{background: #e8f1fc; color: #1b64be;}}
.chip-new {{background: #fff1e8; color: #a8430e; border: 1px solid #f9c4a5;}}
.verdict {{border-left: 4px solid {BLUE}; background: #f5f9ff; padding: 14px 18px; border-radius: 8px; margin: 10px 0 12px;}}
.verdict.new {{border-left-color: {ORANGE}; background: #fff7f2;}}
.verdict-main {{font-size: 1.25rem; font-weight: 700; color: {INK};}}
.verdict-sub {{color: #555; font-size: .92rem; margin-top: 4px;}}
.kpi {{border: 1px solid #e6e8eb; border-radius: 10px; padding: 14px 16px; background: #fff; min-height: 108px;}}
.kpi-label {{color: {INK2}; font-size: .85rem;}}
.kpi-value {{font-size: 1.5rem; font-weight: 700; color: {INK}; margin-top: 2px;}}
.kpi-note {{color: #888; font-size: .8rem; margin-top: 2px;}}
.chat-title {{font-size: 1.1rem; font-weight: 700; color: {INK}; margin: 0 0 .35rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;}}
.chat-title .ctx {{font-weight: 400;}}
/* 챗봇 칸: 오른쪽 리포트를 내려도 화면에 고정, 대화창 높이는 화면 높이에 맞춤 → 한눈에 보임 */
div[data-testid="stColumn"]:has(.st-key-chatpanel) {{position: sticky; top: 4rem; align-self: flex-start; z-index: 2;}}
div:has(> .st-key-chatbox) {{height: max(220px, calc(100vh - 18.5rem)) !important; flex: 0 0 max(220px, calc(100vh - 18.5rem)) !important;}}
.st-key-chatbox {{height: 100% !important;}}
.st-key-sugg button {{font-size: .82rem; padding: .1rem .7rem; min-height: 1.9rem;}}
.st-key-chatpanel {{gap: .55rem;}}
.ctx {{color: {INK2}; font-size: .85rem;}}
.note {{color: #888; font-size: .82rem;}}
</style>
""", unsafe_allow_html=True)


# ═════════════════════════ 1. DB 조회 (대시보드 전용, LLM 없음) ═════════════════════════
def _q(sql: str, **params) -> list[dict]:
    with md.engine().connect() as con:
        return [dict(r) for r in con.execute(text(sql), params).mappings().all()]


@st.cache_data(ttl=600, show_spinner=False)
def seoul_stats() -> dict:
    """분석 단지(v_complex_card) 기준 서울 전체 통계"""
    s = _q("SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY fee_m2_median) AS med, COUNT(*) AS n "
           "FROM v_complex_card")[0]
    per = _q("SELECT period, COUNT(*) AS n FROM v_complex_card GROUP BY period ORDER BY n DESC LIMIT 1")
    nb = _q("SELECT COUNT(*) AS n FROM v_newbuild_card")[0]["n"]
    fees = [r["fee_m2_median"] for r in _q("SELECT fee_m2_median FROM v_complex_card")]
    period = per[0]["period"] if per else ""
    m = re.match(r"(\d{4})(\d{2})-(\d{4})(\d{2})", period or "")
    period_label = f"{m[1]}.{m[2]}~{m[3]}.{m[4]}" if m else period
    return {"median": s["med"], "n": s["n"], "n_new": nb, "period": period, "period_label": period_label,
            "fees": fees}


@st.cache_data(ttl=600, show_spinner=False)
def gu_median(gu: str) -> float | None:
    return md.dash_gu_median(gu)   # [M1] mart_report_gu


@st.cache_data(ttl=600, show_spinner=False)
def fee_rank(code: str) -> float | None:
    """0 = 서울에서 가장 쌈, 1 = 가장 비쌈"""
    return md.dash_fee_rank(code)   # [M1] mart_report_complex


@st.cache_data(ttl=600, show_spinner=False)
def complex_info(code: str) -> dict:
    return md.dash_complex_info(code)   # [M1] mart_report_complex


@st.cache_data(ttl=600, show_spinner=False)
def monthly(code: str) -> pd.DataFrame:
    """월별 ㎡당 공용관리비 (공용관리비 항목 합, 품질 ok인 달만)"""
    # [M1] 예전엔 fact_fee(190만 행)를 매번 집계 → mart_report_monthly 에 미리 계산 (ok인 달만 들어 있음)
    df = pd.DataFrame(md.dash_monthly_rows(code))
    if df.empty:
        return df
    df["월"] = pd.to_datetime(df["month_key"].astype(str), format="%Y%m")
    df["관리비"] = df["fee"].astype(float)
    return df[["월", "관리비"]]


@st.cache_data(ttl=600, show_spinner=False)
def item_compare(code: str) -> pd.DataFrame:
    """항목별 ㎡당 대표값: 내 단지 vs 유사단지 10곳 중앙값"""
    df = pd.DataFrame(md.dash_item_rows(code))   # [M1] mart_report_item (1원 미만 항목은 이미 제외)
    if df.empty:
        return df
    return df.sort_values("내 단지", ascending=False)


@st.cache_data(ttl=600, show_spinner=False)
def cached(fn_name: str, *args):
    """db_data 함수 결과 캐시 (같은 단지를 다시 볼 때 DB를 다시 부르지 않게)"""
    return getattr(md, fn_name)(*args)


def _norm(name: str) -> str:
    return re.sub(r"[\s()]|아파트", "", name or "")


def search(query: str) -> list[dict]:
    """이름이 정확히 같은 단지 → 앞부분이 같은 단지 → 포함하는 단지 순으로 정렬"""
    hits = cached("find_by_name", query, 50)
    nq = _norm(query)
    def score(h):
        n = _norm(h["단지명"])
        return 0 if n == nq else (1 if n.startswith(nq) else 2)
    return sorted(hits, key=score)


# ═════════════════════════ 2. 문장 틀 (숫자만 DB에서) ═════════════════════════
def won(x: float, d: int = 0) -> str:
    return f"{x:,.{d}f}원"


def pct_word(p: float, up: str = "높아요", down: str = "낮아요") -> str:
    return f"{abs(p):.1f}% {up if p > 0 else down}"


def verdict_existing(fee: float, sim: dict | None) -> str:
    if not sim:
        return "유사단지 비교 정보가 없어요"
    med = sim["유사단지_중앙값"]
    gap = (fee - med) / med * 100
    n = len(sim["유사단지"])
    if sim["적정성_평가"] == "저렴함":
        return f"구조가 비슷한 단지 {n}곳보다 {abs(gap):.1f}% 저렴해요"
    if sim["적정성_평가"] == "비쌈":
        return f"구조가 비슷한 단지 {n}곳보다 {abs(gap):.1f}% 비싸요"
    return f"구조가 비슷한 단지 {n}곳과 비슷한 수준이에요 ({gap:+.1f}%)"


def rank_phrase(pr: float | None, n: int) -> str:
    if pr is None:
        return ""
    if pr <= 0.5:
        return f"서울 {n:,}개 단지 중 관리비가 낮은 쪽 {max(pr * 100, 1):.0f}% 안"
    return f"서울 {n:,}개 단지 중 관리비가 높은 쪽 {max((1 - pr) * 100, 1):.0f}% 안"


def item_sentence(df: pd.DataFrame) -> str:
    if df.empty:
        return ""
    hi, lo = df.loc[df["차이"].idxmax()], df.loc[df["차이"].idxmin()]
    parts = []
    if hi["차이"] > 0.5:
        parts.append(f"유사단지보다 가장 많이 나오는 항목은 **{hi['항목']}**(㎡당 +{hi['차이']:,.0f}원)")
    if lo["차이"] < -0.5:
        parts.append(f"가장 적게 나오는 항목은 **{lo['항목']}**(㎡당 −{abs(lo['차이']):,.0f}원)")
    return "이고, ".join(parts) + "이에요." if parts else "항목별로 유사단지와 큰 차이가 없어요."


def factor_label(v: str) -> str:
    fixed = {"시군구": "자치구", "동수": "동 수", "건축연령": "건축연령", "단지유형": "단지유형", "세대수": "세대수"}
    if v in fixed:
        return fixed[v]
    s = re.sub(r"전용(\d+)초과(\d+)이하세대수_비율", r"전용 \1~\2㎡ 세대 비율", v)
    s = re.sub(r"전용(\d+)이하세대수_비율", r"전용 \1㎡ 이하 세대 비율", s)
    s = re.sub(r"전용(\d+)초과세대수_비율", r"전용 \1㎡ 초과 세대 비율", s)
    return s.replace("_100세대당", " (100세대당)").replace("_", " ")


# ═════════════════════════ 3. 차트 ═════════════════════════
def _axis(fmt: str = ",.0f", title: str | None = None, grid: bool = True):
    return alt.Axis(format=fmt, title=title, grid=grid, gridColor=GRID, domain=False, tickColor="#dddddd",
                    labelColor=INK2, titleColor=INK2, titleFontWeight="normal")


def _y_axis():
    return alt.Axis(title=None, labelColor="#333", labelLimit=200, domain=False, ticks=False, labelPadding=6)


def _unique(names: list[str]) -> list[str]:
    seen, out = {}, []
    for n in names:
        seen[n] = seen.get(n, 0) + 1
        out.append(n if seen[n] == 1 else f"{n} ({seen[n]})")
    return out


def chart_similar(me_name: str, me_fee: float, neighbors: list[dict], median: float) -> alt.Chart:
    names = _unique([me_name] + [n["단지명"] for n in neighbors])
    df = pd.DataFrame({
        "단지명": names,
        "관리비": [me_fee] + [n["공용관리비_전용당"] for n in neighbors],
        "구분": ["내 단지"] + ["유사단지"] * len(neighbors),
        "차이": ["기준"] + [f"{n['차이_퍼센트']:+.1f}%" for n in neighbors],
    })
    order = df.sort_values("관리비", ascending=False)["단지명"].tolist()
    y = alt.Y("단지명:N", sort=order, axis=_y_axis())
    bars = alt.Chart(df).mark_bar(size=14, cornerRadiusEnd=4).encode(
        x=alt.X("관리비:Q", axis=_axis(title="㎡당 공용관리비 (원)")), y=y,
        color=alt.Color("구분:N", scale=alt.Scale(domain=["내 단지", "유사단지"], range=[BLUE, GRAY]),
                        legend=alt.Legend(orient="top", title=None, labelColor="#333")),
        tooltip=[alt.Tooltip("단지명:N"), alt.Tooltip("관리비:Q", format=",.1f", title="㎡당 관리비(원)"),
                 alt.Tooltip("차이:N", title="내 단지 대비")])
    me_txt = alt.Chart(df).transform_filter(alt.FieldEqualPredicate(field="구분", equal="내 단지")).mark_text(
        align="left", dx=5, color=INK, fontWeight="bold").encode(
        x="관리비:Q", y=y, text=alt.Text("관리비:Q", format=",.1f"))
    rule_df = pd.DataFrame({"v": [median], "t": [f"유사단지 중앙값 {median:,.0f}원"]})
    rule = alt.Chart(rule_df).mark_rule(strokeDash=[4, 3], color="#555", strokeWidth=1.5).encode(x="v:Q")
    rule_txt = alt.Chart(rule_df).mark_text(align="left", dx=5, dy=-8, color="#444", fontSize=11).encode(
        x="v:Q", y=alt.value(0), text="t:N")
    return (bars + rule + me_txt + rule_txt).properties(height=30 * len(df) + 20).configure_view(stroke=None)


def chart_newbuild(neighbors: list[dict], pred: float, low: float, high: float) -> alt.Chart:
    df = pd.DataFrame({"단지명": _unique([n["단지명"] for n in neighbors]),
                       "관리비": [n["공용관리비_전용당"] for n in neighbors]})
    order = df.sort_values("관리비", ascending=False)["단지명"].tolist()
    y = alt.Y("단지명:N", sort=order, axis=_y_axis())
    band_df = pd.DataFrame({"lo": [low], "hi": [high]})
    band = alt.Chart(band_df).mark_rect(color=ORANGE, opacity=0.13).encode(x="lo:Q", x2="hi:Q")
    bars = alt.Chart(df).mark_bar(size=14, cornerRadiusEnd=4, color=GRAY).encode(
        x=alt.X("관리비:Q", axis=_axis(title="㎡당 공용관리비 (원)")), y=y,
        tooltip=[alt.Tooltip("단지명:N"), alt.Tooltip("관리비:Q", format=",.1f", title="㎡당 관리비(원)")])
    rule_df = pd.DataFrame({"v": [pred], "t": [f"예측 {pred:,.0f}원"]})
    rule = alt.Chart(rule_df).mark_rule(color=ORANGE, strokeWidth=2).encode(x="v:Q")
    rule_txt = alt.Chart(rule_df).mark_text(align="right", dx=-5, dy=-8, color="#a8430e", fontSize=11,
                                            fontWeight="bold").encode(x="v:Q", y=alt.value(0), text="t:N")
    return (band + bars + rule + rule_txt).properties(height=30 * len(df) + 20).configure_view(stroke=None)


def chart_factors(factors: list[dict]) -> alt.Chart:
    df = pd.DataFrame([{
        "요인": factor_label(f["변수"]), "기여도": f["기여도_추정_퍼센트"],
        "방향": "관리비를 올림" if f["기여도_추정_퍼센트"] > 0 else "관리비를 내림",
        "라벨": f"{f['기여도_추정_퍼센트']:+.1f}%", "설명": f["설명"]} for f in factors])
    m = max(df["기여도"].abs().max(), 1) * 1.3
    y = alt.Y("요인:N", sort=None, axis=_y_axis())
    x = alt.X("기여도:Q", scale=alt.Scale(domain=[-m, m]), axis=_axis(fmt="+.0f", title="관리비에 주는 영향 (%)"))
    bars = alt.Chart(df).mark_bar(size=16, cornerRadiusEnd=4).encode(
        x=x, y=y,
        color=alt.Color("방향:N", scale=alt.Scale(domain=["관리비를 올림", "관리비를 내림"], range=[RED, BLUE]),
                        legend=alt.Legend(orient="top", title=None, labelColor="#333")),
        tooltip=[alt.Tooltip("요인:N"), alt.Tooltip("라벨:N", title="영향"), alt.Tooltip("설명:N")])
    pos = alt.Chart(df).transform_filter("datum['기여도'] > 0").mark_text(align="left", dx=5, color=INK).encode(
        x="기여도:Q", y=y, text="라벨:N")
    neg = alt.Chart(df).transform_filter("datum['기여도'] <= 0").mark_text(align="right", dx=-5, color=INK).encode(
        x="기여도:Q", y=y, text="라벨:N")
    zero = alt.Chart(pd.DataFrame({"x": [0]})).mark_rule(color="#999").encode(x="x:Q")
    return (bars + zero + pos + neg).properties(height=44 * len(df) + 20).configure_view(stroke=None)


def chart_monthly(df: pd.DataFrame, median: float, period: str) -> alt.Chart:
    m = re.match(r"(\d{6})-(\d{6})", period or "")
    layers = []
    if m:
        p0 = pd.to_datetime(m[1], format="%Y%m")
        p1 = pd.to_datetime(m[2], format="%Y%m") + pd.offsets.MonthEnd(0)
        pdf = pd.DataFrame({"a": [p0], "b": [p1], "t": ["대표값 기간 (최근 12개월)"]})
        layers.append(alt.Chart(pdf).mark_rect(color="#eef2f7").encode(x="a:T", x2="b:T"))
        layers.append(alt.Chart(pdf).mark_text(align="left", dx=4, dy=8, color=INK2, fontSize=11).encode(
            x="a:T", y=alt.value(0), text="t:N"))
    x = alt.X("월:T", axis=alt.Axis(format="%y.%m", title=None, grid=False, domain=False, tickColor="#ddd",
                                   labelColor=INK2))
    yv = alt.Y("관리비:Q", scale=alt.Scale(zero=False), axis=_axis(title="㎡당 공용관리비 (원)"))
    line = alt.Chart(df).mark_line(strokeWidth=2, color=BLUE).encode(x=x, y=yv)
    nearest = alt.selection_point(nearest=True, on="pointerover", fields=["월"], empty=False)
    hit = alt.Chart(df).mark_point(opacity=0, size=400).encode(x=x, y=yv).add_params(nearest)
    dot = alt.Chart(df).mark_point(filled=True, size=70, color=BLUE).encode(
        x=x, y=yv, opacity=alt.condition(nearest, alt.value(1), alt.value(0)))
    cross = alt.Chart(df).mark_rule(color="#bbb").encode(
        x=x, tooltip=[alt.Tooltip("월:T", format="%Y년 %m월", title="월"),
                      alt.Tooltip("관리비:Q", format=",.1f", title="㎡당 관리비(원)")]).transform_filter(nearest)
    med_df = pd.DataFrame({"v": [median], "t": [f"대표값 {median:,.1f}원"]})
    med = alt.Chart(med_df).mark_rule(strokeDash=[4, 3], color="#555").encode(y="v:Q")
    med_txt = alt.Chart(med_df).mark_text(align="left", dy=-7, color="#444", fontSize=11).encode(
        y="v:Q", x=alt.value(6), text="t:N")
    return alt.layer(*layers, line, med, med_txt, cross, dot, hit).properties(height=280).configure_view(stroke=None)


def chart_items(df: pd.DataFrame, top: int = 8) -> alt.Chart:
    d = df.head(top)
    order = d["항목"].tolist()
    long = d.melt(id_vars="항목", value_vars=["내 단지", "유사단지 중앙값"], var_name="구분", value_name="㎡당")
    return alt.Chart(long).mark_bar(size=8, cornerRadiusEnd=3).encode(
        y=alt.Y("항목:N", sort=order, axis=_y_axis()),
        yOffset=alt.YOffset("구분:N", sort=["내 단지", "유사단지 중앙값"], scale=alt.Scale(paddingInner=0.2)),
        x=alt.X("㎡당:Q", axis=_axis(title="항목별 ㎡당 금액 (원)")),
        color=alt.Color("구분:N", scale=alt.Scale(domain=["내 단지", "유사단지 중앙값"], range=[BLUE, ORANGE]),
                        legend=alt.Legend(orient="top", title=None, labelColor="#333")),
        tooltip=[alt.Tooltip("항목:N"), alt.Tooltip("구분:N"), alt.Tooltip("㎡당:Q", format=",.1f", title="㎡당(원)")],
    ).properties(height=38 * len(d) + 20).configure_view(stroke=None)


def chart_hist(fees: list[float], median: float) -> alt.Chart:
    df = pd.DataFrame({"관리비": [min(f, 3990) for f in fees if f is not None]})
    bars = alt.Chart(df).mark_bar(color=BLUE, cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
        x=alt.X("관리비:Q", bin=alt.Bin(step=100, extent=[0, 4000]), axis=_axis(title="㎡당 공용관리비 (원, 4,000원 이상은 맨 끝에 합침)", grid=False)),
        y=alt.Y("count():Q", axis=_axis(fmt=",d", title="단지 수")),
        tooltip=[alt.Tooltip("관리비:Q", bin=alt.Bin(step=100, extent=[0, 4000]), title="구간(원)"),
                 alt.Tooltip("count():Q", title="단지 수")])
    med_df = pd.DataFrame({"v": [median], "t": [f"서울 중앙값 {median:,.0f}원"]})
    rule = alt.Chart(med_df).mark_rule(strokeDash=[4, 3], color="#555").encode(x="v:Q")
    txt = alt.Chart(med_df).mark_text(align="left", dx=5, dy=-8, color="#444", fontSize=11).encode(
        x="v:Q", y=alt.value(0), text="t:N")
    return (bars + rule + txt).properties(height=260).configure_view(stroke=None)


def show_chart(chart, table: pd.DataFrame | None = None, table_label: str = "표로 보기"):
    st.altair_chart(chart, width="stretch")
    if table is not None and not table.empty:
        with st.expander(table_label):
            st.dataframe(table, width="stretch", hide_index=True)


# ═════════════════════════ 4. 화면 조각 ═════════════════════════
def kpi(col, label: str, value: str, note: str = ""):
    col.markdown(f'<div class="kpi"><div class="kpi-label">{html.escape(label)}</div>'
                 f'<div class="kpi-value">{html.escape(value)}</div>'
                 f'<div class="kpi-note">{html.escape(note)}</div></div>', unsafe_allow_html=True)


def header_block(info: dict, hit: dict, is_new: bool):
    name = html.escape(hit["단지명"])
    chips = [f'<span class="chip {"chip-new" if is_new else "chip-old"}">{"신축 · 예측값" if is_new else "기존 단지 · 실제 관리비"}</span>',
             f'<span class="chip">{html.escape(str(hit.get("시군구") or ""))}</span>']
    if hit.get("세대수"):
        chips.append(f'<span class="chip">{int(hit["세대수"]):,}세대</span>')
    if hit.get("단지유형") and hit["단지유형"] != "결측":
        chips.append(f'<span class="chip">{html.escape(hit["단지유형"])}</span>')
    if not is_new and info.get("building_age") is not None:
        chips.append(f'<span class="chip">건축 {int(info["building_age"])}년차</span>')
    st.markdown(f'<span class="cx-name">{name}</span>{"".join(chips)}', unsafe_allow_html=True)


def verdict_box(main: str, sub: str, new: bool = False):
    st.markdown(f'<div class="verdict{" new" if new else ""}"><div class="verdict-main">{html.escape(main)}</div>'
                f'<div class="verdict-sub">{html.escape(sub)}</div></div>', unsafe_allow_html=True)


def report_existing(hit: dict, area: float, stats: dict, dev: bool):
    code = hit["단지코드"]
    info = complex_info(code)
    row = cached("get_by_code", code)
    if not row:
        st.warning("이 단지의 관리비 대표값을 찾지 못했어요.")
        return
    fee = row["공용관리비_전용당_median"]
    sim = cached("find_similar", code)
    gmed = gu_median(hit["시군구"]) if hit.get("시군구") else None
    pr = fee_rank(code)

    header_block(info, hit, is_new=False)
    sub = [rank_phrase(pr, stats["n"])]
    if gmed:
        sub.append(f"{hit['시군구']} 중앙값보다 {pct_word((fee / gmed - 1) * 100)}")
    verdict_box(verdict_existing(fee, sim), " · ".join(s for s in sub if s))

    k1, k2, k3 = st.columns(3)
    kpi(k1, "㎡당 공용관리비", won(fee, 1),
        f"최근 12개월 중앙값 · 월별 {row['fee_m2_p25']:,.0f}~{row['fee_m2_p75']:,.0f}원" if row.get("fee_m2_p25") else "최근 12개월 중앙값")
    kpi(k2, f"전용 {area:g}㎡ 예상 월 공용관리비", won(round(fee * area)), "㎡당 관리비 × 전용면적")
    kpi(k3, "서울 중앙값 대비", pct_word((fee / stats["median"] - 1) * 100),
        f"서울 분석 단지 {stats['n']:,}곳 중앙값 {won(stats['median'])}")

    st.write("")
    t1, t2, t3, t4 = st.tabs(["유사단지 비교", "항목별 비교", "결정요인", "월별 추이"])
    with t1:
        if sim:
            st.caption(f"단지 구조가 비슷한 {len(sim['유사단지'])}곳과 ㎡당 공용관리비를 비교했어요. "
                       f"점선은 이 {len(sim['유사단지'])}곳의 중앙값이에요.")
            show_chart(chart_similar(hit["단지명"], round(fee, 1), sim["유사단지"], sim["유사단지_중앙값"]),
                       pd.DataFrame(sim["유사단지"]).rename(columns={"gower_거리": "거리(작을수록 비슷)",
                                                                  "공용관리비_전용당": "㎡당 관리비(원)",
                                                                  "차이_퍼센트": "내 단지 대비(%)"}))
        else:
            st.info("유사단지 정보가 없어요.")
    with t2:
        items = item_compare(code)
        if items.empty:
            st.info("항목별 비교 정보가 없어요.")
        else:
            st.markdown(item_sentence(items))
            st.caption("공용관리비를 이루는 항목별 ㎡당 금액이에요. 주황 막대는 유사단지 10곳의 중앙값이에요.")
            show_chart(chart_items(items), items.round(1))
    with t3:
        fac = cached("explain_factors", code)
        if fac and fac.get("주요_결정요인"):
            st.caption("회귀모델로 추정한, 서울의 보통 단지와 비교해 이 단지의 관리비를 올리거나(빨강) "
                       "내리는(파랑) 주요 특성 5개예요. 막대에 마우스를 올리면 설명이 나와요.")
            show_chart(chart_factors(fac["주요_결정요인"]), pd.DataFrame(fac["주요_결정요인"]))
        else:
            st.info("결정요인 정보가 없어요.")
    with t4:
        mdf = monthly(code)
        if mdf.empty:
            st.info("월별 관리비 기록이 없어요.")
        else:
            st.caption(f"매달 ㎡당 공용관리비예요. 회색 구간({stats['period_label']})의 중앙값이 위 대표값이에요. "
                       "자료 품질 확인을 통과한 달만 그렸어요.")
            t = mdf.copy()
            t["월"] = t["월"].dt.strftime("%Y-%m")
            show_chart(chart_monthly(mdf, fee, stats["period"]), t.round(1))


def report_newbuild(hit: dict, area: float, stats: dict):
    code = hit["단지코드"]
    nb = cached("get_newbuild_by_code", code)
    if not nb:
        st.warning("이 신축 단지의 예측값을 찾지 못했어요.")
        return
    detail = cached("get_newbuild_by_name", nb["아파트명"]) or {}
    neigh = detail.get("유사단지_Top10") or []
    pred, low, high = nb["예측값"], nb["pred_low"], nb["pred_high"]
    fees = sorted(n["공용관리비_전용당"] for n in neigh)
    nmed = (fees[len(fees) // 2] if len(fees) % 2 else (fees[len(fees) // 2 - 1] + fees[len(fees) // 2]) / 2) if fees else None

    header_block(complex_info(code), hit, is_new=True)
    verdict_box(f"입주 전 예측값이에요: ㎡당 약 {pred:,.0f}원 (범위 {low:,.0f}~{high:,.0f}원)",
                f"{nb['model_name']} · {nb['error_metric']} {nb['error_value']:.1f}% · 확정값이 아니라 추정 범위로 봐 주세요",
                new=True)
    k1, k2, k3 = st.columns(3)
    kpi(k1, "예측 ㎡당 공용관리비", won(pred, 1), f"범위 {low:,.0f}~{high:,.0f}원")
    kpi(k2, f"전용 {area:g}㎡ 예상 월 공용관리비", won(round(pred * area)),
        f"범위 {low * area:,.0f}~{high * area:,.0f}원")
    if nmed:
        kpi(k3, "비슷한 기존 단지 10곳 중앙값", won(nmed), f"예측값은 이보다 {pct_word((pred / nmed - 1) * 100)}")

    st.write("")
    st.markdown("**구조가 비슷한 기존 단지와 비교**")
    st.caption("신축은 관리비 이력이 없어서 결정요인 분석은 할 수 없어요. 대신 구조가 비슷한 기존 단지의 "
               f"실제 관리비(회색 막대)와 예측값(주황 선), 예측 범위(옅은 주황 띠, {low:,.0f}~{high:,.0f}원)를 나란히 놓았어요.")
    if neigh:
        show_chart(chart_newbuild(neigh, pred, low, high),
                   pd.DataFrame(neigh).rename(columns={"gower_거리": "거리(작을수록 비슷)",
                                                      "공용관리비_전용당": "㎡당 관리비(원)"}))


def overview(stats: dict):
    verdict_box("단지를 검색하거나 왼쪽 챗봇에게 물어보면 여기에 리포트가 떠요",
                "예: 챗봇에게 \"흑석자이 관리비 알려줘\"라고 물으면 흑석자이 리포트로 바뀌어요")
    k1, k2, k3 = st.columns(3)
    kpi(k1, "분석한 서울 아파트", f"{stats['n']:,}곳", f"공용관리비 최근 12개월({stats['period_label']})")
    kpi(k2, "서울 ㎡당 공용관리비 중앙값", won(stats["median"]), "전용 84㎡면 월 약 " + won(round(stats["median"] * 84), 0))
    kpi(k3, "관리비를 예측한 신축 단지", f"{stats['n_new']}곳", "입주 전이라 이력이 없는 단지")
    st.write("")
    st.markdown("**서울 아파트 ㎡당 공용관리비 분포**")
    show_chart(chart_hist(stats["fees"], stats["median"]))


# ═════════════════════════ 5. 챗봇 ═════════════════════════
def _init_state():
    ss = st.session_state
    ss.setdefault("messages", [])      # {role, content, calls, n_requests, model, ctx, time, grade, memo}
    ss.setdefault("calls", [])
    ss.setdefault("chat", None)
    ss.setdefault("chat_model", None)
    ss.setdefault("model", ag.MODEL)
    ss.setdefault("use_ctx", True)
    ss.setdefault("guard", True)           # 관리비 조건 가드레일
    ss.setdefault("ctx", None)
    ss.setdefault("pending", None)
    ss.setdefault("query", "")
    ss.setdefault("hits", [])          # 검색 결과 (오른쪽 검색창)
    ss.setdefault("sel", None)         # 지금 리포트에 띄운 단지 (검색이나 챗봇이 바꿈)


def _logged(fn):
    """도구 함수를 감싸서 호출 이름·입력·결과를 기록 (시그니처·docstring 그대로 → Gemini가 보는 도구 설명 동일)"""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        added = {}
        # 가드레일: 질문의 관리비 조건·정렬 조건이 조건 검색 인자에서 빠졌으면 코드가 채움 (모델이 넣은 값은 그대로)
        if fn.__name__ == "filter_complexes" and not args and st.session_state.get("guard", True):
            kwargs, added = ag.guard_filter_args(st.session_state.get("current_question", ""), kwargs)
        rec = {"tool": fn.__name__, "args": kwargs if kwargs else list(args)}
        if added:
            rec["guard"] = added
        try:
            out = fn(*args, **kwargs)
            rec["result"] = out
            return out
        except Exception as e:
            rec["result"] = {"error": f"{type(e).__name__}: {e}"}
            raise
        finally:
            st.session_state["calls"].append(rec)
    return wrapper


def _new_chat(model: str):
    from google import genai
    from google.genai import types
    # timeout을 안 주면 Gemini가 붐빌 때 응답을 끝없이 기다릴 수 있음 → 60초 넘으면 끊고 안내
    client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"),
                          http_options=types.HttpOptions(timeout=GEMINI_TIMEOUT_SEC * 1000))
    st.session_state["client"] = client   # 지역변수로 두면 정리돼서 "client has been closed" 에러
    config = types.GenerateContentConfig(system_instruction=ag.SYSTEM_PROMPT,
                                         tools=[_logged(f) for f in ag.TOOLS])
    st.session_state["chat"] = client.chats.create(model=model, config=config)
    st.session_state["chat_model"] = model


def _with_context(question: str) -> str:
    ctx = st.session_state.get("ctx")
    if not ctx or not st.session_state["use_ctx"]:
        return question
    return (f"[화면 정보] 사용자가 지금 화면에서 보고 있는 단지: {ctx['name']} "
            f"(단지코드 {ctx['code']}, {ctx['status']}). 질문이 이 단지에 대한 것이면 이 단지코드로 바로 도구를 쓰고, "
            f"질문에 다른 단지가 나오면 그 단지를 검색하세요.\n\n[질문] {question}")


def _is_quota(e: Exception) -> bool:
    return (getattr(e, "code", None) or getattr(e, "status_code", None)) == 429 or "RESOURCE_EXHAUSTED" in str(e)


def _quota_kind(msg: str) -> str | None:
    """429가 1분 한도인지 하루 한도인지 (오류 내용의 quotaId로 구분)"""
    if "PerMinute" in msg or "per minute" in msg.lower():
        return "minute"
    if "PerDay" in msg or "per day" in msg.lower():
        return "day"
    return None


def _retry_delay(msg: str) -> float | None:
    m = re.search(r"retryDelay['\"]?\s*:\s*['\"]?(\d+(?:\.\d+)?)s", msg)
    return float(m.group(1)) if m else None


def _friendly_error(e: Exception, dev: bool) -> str:
    code = getattr(e, "code", None) or getattr(e, "status_code", None)
    msg = str(e)
    qid = re.search(r"quotaId['\"]?\s*:\s*['\"]([^'\"]+)", msg)
    raw = (f"\n\n`{msg[:200]}`" + (f"\n\n`quotaId: {qid.group(1)}`" if qid else "")) if dev else ""
    if _is_quota(e):
        kind = _quota_kind(msg)
        if kind == "minute" or (kind is None and _retry_delay(msg)):
            return ("⚠️ 1분에 보낼 수 있는 질문 수를 넘었어요. 15초~1분쯤 기다렸다가 다시 보내 주세요. "
                    "오른쪽 리포트는 계속 볼 수 있어요." + raw)
        if kind == "day":
            return ("⚠️ 오늘 이 모델의 호출 한도를 다 썼어요. 개발자 모드에서 다른 모델로 바꾸거나 내일 다시 시도해 주세요. "
                    "오른쪽 리포트는 계속 볼 수 있어요." + raw)
        return ("⚠️ 호출 한도에 걸렸어요. 1분쯤 기다렸다 다시 보내 보고, 계속 안 되면 오늘 한도를 다 쓴 거예요. "
                "오른쪽 리포트는 계속 볼 수 있어요." + raw)
    if "timeout" in type(e).__name__.lower() or "timed out" in msg.lower():
        return (f"⚠️ Gemini가 {GEMINI_TIMEOUT_SEC}초 넘게 답하지 않아서 멈췄어요. 같은 질문을 다시 보내 보고, "
                "계속 그러면 개발자 모드에서 gemini-3.5-flash-lite로 바꿔 보세요. 오른쪽 리포트는 계속 볼 수 있어요." + raw)
    if code == 503 or "UNAVAILABLE" in msg or "overloaded" in msg.lower():
        return "⚠️ Gemini 서버가 붐벼요. 잠시 후 다시 물어봐 주세요." + raw
    if code in (401, 403) or "API key" in msg or "API_KEY" in msg:
        return "⚠️ API 키 문제예요. 환경변수 GEMINI_API_KEY를 확인해 주세요." + raw
    return f"⚠️ 답을 만들지 못했어요. ({type(e).__name__})" + raw


def _ask(question: str, dev: bool, area: float = 84.0):
    ss = st.session_state
    ctx_name = ss["ctx"]["name"] if (ss.get("ctx") and ss["use_ctx"]) else ""
    ss["messages"].append({"role": "user", "content": question, "ctx": ctx_name,
                           "time": datetime.now().strftime("%H:%M:%S")})
    for attempt in range(2):
        ss["calls"] = []
        try:
            if ss["chat"] is None or ss["chat_model"] != ss["model"]:
                _new_chat(ss["model"])
            ss["current_question"] = question       # 가드레일이 읽는 '지금 질문' (앞 질문의 조건은 안 씀)
            response = ss["chat"].send_message(_with_context(question))
            answer, ok = (response.text or "(빈 답변)"), True
            break
        except Exception as e:
            msg = str(e)
            delay = _retry_delay(msg)
            # 1분 한도(분당 요청 수)는 잠깐 기다리면 풀림 → 30초 이하면 한 번만 자동으로 다시 보냄
            kind = _quota_kind(msg)
            if attempt == 0 and _is_quota(e) and kind != "day" and (kind == "minute" or delay) \
                    and (delay is None or delay <= 30):
                wait = min(delay or 15, 30) + 1
                st.toast(f"1분 한도에 걸려서 {wait:.0f}초 뒤에 다시 보낼게요")
                time.sleep(wait)
                continue
            # 503(서버 붐빔)은 보통 잠깐이면 풀림 → 5초 뒤 한 번만 다시 보냄
            code = getattr(e, "code", None) or getattr(e, "status_code", None)
            if attempt == 0 and (code == 503 or "UNAVAILABLE" in msg):
                st.toast("Gemini 서버가 붐벼서 5초 뒤에 다시 보낼게요")
                time.sleep(5)
                continue
            answer, ok = _friendly_error(e, dev), False
            break
    calls = list(ss["calls"])
    # 챗봇이 단지 하나를 특정했으면 오른쪽 리포트도 그 단지로 바꿈
    switched = None
    if ss["use_ctx"] and ok:
        code = resolved_complex(calls) or picked_from_candidates(question, answer, calls)
        cur = ss.get("sel")
        if code and (not cur or cur["단지코드"] != code):
            switched = link_report(code)
    remember_candidates(calls)
    sel = ss.get("sel")
    # 같은 단지를 보면서 이미 물어본 질문은 다시 추천하지 않음 (단지가 바뀌면 다시 추천)
    asked = [m["content"] for m in ss["messages"] if m["role"] == "user" and sel and m.get("ctx") == sel["단지명"]]
    asked.append(question)
    ss["followups"] = {"code": sel["단지코드"] if sel else None,
                       "items": make_followups(calls, ok, sel, area, asked)}
    ss["messages"].append({
        "role": "assistant", "content": answer, "calls": calls,
        # 도구 결과마다 Gemini를 한 번 더 부르므로 대략 (도구 수 + 1). 한 번에 여러 도구를 부르면 실제보다 조금 많게 셈
        "n_requests": (len(calls) + 1) if ok else None,
        "model": ss["chat_model"] or ss["model"], "grade": "미채점", "memo": "", "switched": switched,
        "time": datetime.now().strftime("%H:%M:%S")})


def _multi_results(calls: list[dict]) -> list[dict]:
    """이번 답에서 여러 곳이 나온 검색 결과 (마지막 것)"""
    out = []
    for c in calls:
        r = c.get("result") or {}
        if isinstance(r, dict) and not r.get("error") and c["tool"] in ("search_complex", "filter_complexes") \
                and len(r.get("results") or []) > 1:
            out = [{"code": x["단지코드"], "name": x["단지명"]} for x in r["results"]]
    return out


def remember_candidates(calls: list[dict]):
    """여러 곳이 나온 목록을 기억해 둠 → 다음 질문에서 사용자가 그중 하나를 이름만 말해도 리포트를 바꿀 수 있게"""
    multi = _multi_results(calls)
    if multi:
        st.session_state["candidates"] = multi


def picked_from_candidates(question: str, answer: str, calls: list[dict]) -> str | None:
    """도구를 다시 부르지 않고 앞 목록에서 골라 답한 경우 (예: '르엘' 목록 → '신반포르엘')"""
    cands = st.session_state.get("candidates") or []
    if not cands or _multi_results(calls):
        return None
    nq = _norm(question)
    in_q = [c for c in cands if _norm(c["name"]) and _norm(c["name"]) in nq]
    if in_q:
        return max(in_q, key=lambda c: len(_norm(c["name"])))["code"]
    na = _norm(answer)
    in_a = [c for c in cands if _norm(c["name"]) and _norm(c["name"]) in na]
    longest = {c["code"] for c in in_a if not any(_norm(c["name"]) in _norm(o["name"]) and o is not c for o in in_a)}
    return next(iter(longest)) if len(longest) == 1 else None


DEFAULT_QS = ["흑석자이 관리비 알려줘", "디에이치방배 관리비 얼마나 나올까?", "강남구에서 1000세대 넘는 아파트 뭐 있어?",
              "송파구에서 관리비 1,500원 이하인 아파트 보여줘", "잠실엘스 관리비 알려줘"]


def _other_area(a: float) -> int:
    return 59 if a >= 70 else 84


def make_followups(calls: list[dict], ok: bool, sel: dict | None, area: float, asked: list[str]) -> list[str]:
    """방금 답에 이어서 물어볼 만한 질문 3개 (Gemini 없이, 도구 결과로 만듦 → 호출 한도를 안 쓰고, 도구로 답할 수 있는 질문만)"""
    tools = [c["tool"] for c in calls if isinstance(c.get("result"), dict) and not c["result"].get("error")]
    last = {c["tool"]: c for c in calls if isinstance(c.get("result"), dict) and not c["result"].get("error")}
    multi = _multi_results(calls)
    a, b = f"{area:g}", _other_area(area)
    gu = sel.get("시군구") if sel else None
    hh = int(sel.get("세대수") or 0) if sel else 0
    if hh:
        lo, hi = max(int(hh * 0.7 // 100 * 100), 0), int(-(-hh * 1.3 // 100) * 100)
    near = f"{gu}에서 {lo:,}~{hi:,}세대 아파트 보여줘" if (gu and hh) else None

    qs: list[str] = []
    if ok and multi and "estimate_fee" not in tools:
        qs = [f"{c['name']} 관리비 알려줘" for c in multi[:3]]
    elif sel and sel["데이터상태"] != "기존단지":
        qs = ["이 예측 얼마나 믿을 수 있어?", "비슷한 기존 단지랑 비교해줘", f"전용 {a}㎡면 월 얼마쯤 나와?",
              f"전용 {b}㎡면 월 얼마쯤 나와?", "예상 관리비가 얼마야?"]
    elif sel:
        if "find_similar" in last:
            r = last["find_similar"]["result"]
            cheaper = sorted([x for x in r.get("유사단지", []) if x["차이_퍼센트"] < 0], key=lambda x: x["차이_퍼센트"])
            if cheaper:
                qs.append(f"{cheaper[0]['단지명']} 관리비가 왜 더 싼지 알려줘")
            qs += ["관리비가 왜 이 수준이야?", near, f"전용 {a}㎡면 월 관리비 얼마야?"]
        elif "estimate_fee" in last:
            used = last["estimate_fee"]["args"].get("전용면적") if isinstance(last["estimate_fee"]["args"], dict) else None
            other = _other_area(float(used)) if used else b
            qs = [f"전용 {other}㎡면 얼마야?", "비슷한 단지 중에 더 싼 곳 있어?", "관리비가 왜 이 수준이야?", near]
        elif "explain_factors" in last:
            qs = ["비슷한 단지 중에 더 싼 곳 있어?", near, f"전용 {a}㎡면 월 관리비 얼마야?"]
        else:
            qs = [f"전용 {a}㎡면 월 관리비 얼마야?", "비슷한 단지 중에 더 싼 곳 있어?", "관리비가 왜 이 수준이야?", near]
        qs += [f"전용 {a}㎡면 월 관리비 얼마야?", f"전용 {b}㎡면 얼마야?", "비슷한 단지 중에 더 싼 곳 있어?",
               "관리비가 왜 이 수준이야?"]
    qs += DEFAULT_QS
    seen, out = set(asked), []
    for q in qs:
        if q and q not in seen:
            seen.add(q)
            out.append(q)
        if len(out) == 3:
            break
    return out


def resolved_complex(calls: list[dict]) -> str | None:
    """이번 답에서 챗봇이 단지 하나로 특정한 단지코드 (마지막 것). 여러 곳이면 None"""
    code = None
    for c in calls:
        a, r, t = c.get("args") or {}, c.get("result") or {}, c["tool"]
        if isinstance(a, list):
            a = {}
        if not isinstance(r, dict) or r.get("error"):
            continue
        if t in ("estimate_fee", "find_similar", "explain_factors") and a.get("단지코드"):
            code = a["단지코드"]
        elif t == "search_complex" and r.get("count") == 1:
            code = r["results"][0]["단지코드"]
        elif t == "predict_new" and r.get("단지명"):
            same = [h for h in cached("find_by_name", r["단지명"], 10)
                    if h["단지명"] == r["단지명"] and h["데이터상태"] != "기존단지"]
            if same:
                code = same[0]["단지코드"]
    return code


def hit_by_code(code: str) -> dict | None:
    info = complex_info(code)
    if not info:
        return None
    return {"단지코드": code, "단지명": info["complex_name"], "시군구": info["gu"], "세대수": info["households"],
            "단지유형": info["complex_type"], "데이터상태": "신축단지" if info["complex_status"] == "신축" else "기존단지"}


def link_report(code: str) -> str | None:
    """리포트를 이 단지로 바꾸고 검색창에도 이름을 넣음 (검색창 값은 다음 실행 맨 앞에서 반영)"""
    ss = st.session_state
    hit = hit_by_code(code)
    if not hit:
        return None
    hits = search(hit["단지명"])
    idx = next((i for i, h in enumerate(hits) if h["단지코드"] == code), None)
    if idx is None:
        hits, idx = [hit] + hits, 0
    ss["hits"], ss["sel"] = hits, hits[idx]
    ss["query_next"], ss["pick_next"] = hit["단지명"], idx
    return hit["단지명"]


def describe_call(c: dict) -> str:
    """도구 기록을 사람이 읽는 한 줄로"""
    a, r, t = c.get("args") or {}, c.get("result") or {}, c["tool"]
    if isinstance(a, list):
        a = {}
    if isinstance(r, dict) and r.get("error"):
        return f"`{t}` → ⚠️ {r['error']}"
    if t == "search_complex":
        return f"단지 검색 '{a.get('query', '')}' → {r.get('count', 0)}곳"
    if t == "filter_complexes":
        cond = ", ".join(f"{k} {v}" for k, v in a.items() if v is not None and k != "limit")
        note = ""
        if c.get("guard"):
            note = " · 질문의 조건(" + ", ".join(f"{k} {v:g}" if isinstance(v, (int, float)) else f"{k} {v}"
                                               for k, v in c["guard"].items()) + ")이 빠져서 코드가 채움"
        return f"조건 검색 ({cond}) → 조건에 맞는 {r.get('전체_조건만족_수', '?')}곳 중 {r.get('count', 0)}곳 받음{note}"
    if t == "estimate_fee":
        return f"월 관리비 계산: {r.get('단지명', '')} 전용 {a.get('전용면적', '')}㎡ → {r.get('예상_월_관리비', 0):,}원"
    if t == "find_similar":
        return f"유사단지 조회: {r.get('기준단지', {}).get('단지명', '')} → {len(r.get('유사단지', []))}곳"
    if t == "predict_new":
        return f"신축 예측 조회: {r.get('단지명', '')} → ㎡당 {r.get('예측_공용관리비_전용당', '?')}원 ({r.get('모델', '')})"
    if t == "explain_factors":
        return f"결정요인 조회: {r.get('단지명', '')} → 상위 {len(r.get('주요_결정요인', []))}개"
    return f"`{t}`"


def render_message(i: int, m: dict, dev: bool):
    with st.chat_message(m["role"]):
        if m["role"] == "user":
            st.markdown(m["content"])
            if m.get("ctx"):
                st.caption(f"기준 단지: {m['ctx']}")
            return
        st.markdown(m["content"])
        calls = m.get("calls", [])
        label = f"근거 보기 · DB 조회 {len(calls)}건" + (f" · Gemini 약 {m['n_requests']}회" if dev and m.get("n_requests") else "")
        with st.expander(label):
            if not calls:
                st.markdown("이번 답에서는 DB를 새로 조회하지 않았어요. (앞 답에서 조회한 값을 다시 썼을 수 있어요)")
            for c in calls:
                st.markdown("- " + describe_call(c))
                if dev:
                    st.json({"입력": c["args"], "결과": c["result"]}, expanded=False)
        if m.get("switched"):
            st.caption(f"→ 오른쪽 리포트를 **{m['switched']}**(으)로 바꿨어요")
        if dev:
            g1, g2 = st.columns([1, 2])
            m["grade"] = g1.selectbox("채점", GRADES, index=GRADES.index(m.get("grade", "미채점")),
                                      key=f"grade{i}", label_visibility="collapsed")
            m["memo"] = g2.text_input("메모", value=m.get("memo", ""), key=f"memo{i}",
                                      placeholder="메모", label_visibility="collapsed")


def suggestions(ctx: dict | None, area: float) -> list[str]:
    fu = st.session_state.get("followups")
    if fu and fu["items"] and fu["code"] == (ctx["code"] if ctx else None):
        return fu["items"]          # 직전 답에 맞춘 후속 질문 (검색창으로 단지를 바꾸면 기본 질문으로)
    if not ctx:
        return ["강남구에서 1000세대 넘는 아파트 뭐 있어?", "흑석자이 관리비 알려줘", "디에이치방배 관리비 얼마나 나올까?"]
    if ctx["status"] == "신축단지":
        return ["예상 관리비가 얼마야?", f"전용 {area:g}㎡면 월 얼마쯤 나와?", "이 예측 얼마나 믿을 수 있어?"]
    return [f"전용 {area:g}㎡면 월 관리비 얼마야?", "비슷한 단지 중에 더 싼 곳 있어?", "관리비가 왜 이 수준이야?"]


def _pick_suggestion():
    st.session_state["pending"] = st.session_state.get("sugg")
    st.session_state["sugg"] = None


def _on_chat_submit():
    v = st.session_state.get("chat_in")
    if v:
        st.session_state["pending"] = v


def chat_panel(area: float, dev: bool, has_key: bool):
    ss = st.session_state
    ctx = ss.get("ctx")
    if ctx and ss["use_ctx"]:
        sub = f'지금 보는 단지 <b>{html.escape(ctx["name"])}</b>'
    else:
        sub = "단지 이름이나 조건으로 물어보세요"
    st.markdown(f'<div class="chat-title">관리비 챗봇 <span class="ctx">· {sub}</span></div>', unsafe_allow_html=True)

    box = st.container(height=420, border=True, key="chatbox")   # 실제 높이는 CSS가 화면 높이에 맞춤
    with box:
        if not ss["messages"]:
            with st.chat_message("assistant"):
                st.markdown("안녕하세요! 서울 아파트 공용관리비를 DB에서 찾아 답해 드려요. "
                            "단지 이름을 말하면 오른쪽에 그 단지 리포트를 띄워 드려요. "
                            "답마다 **근거 보기**를 펼치면 어떤 값을 조회했는지 확인할 수 있어요.")
        msgs = ss["messages"]
        for i, m in enumerate(msgs):
            if m["role"] == "divider":
                st.divider()
                st.caption("여기부터 새 대화예요. 위 대화는 챗봇이 기억하지 않아요 (기록에는 남아 있어요).")
                continue
            render_message(i, m, dev)
            if m["role"] == "user" and (i == len(msgs) - 1 or msgs[i + 1]["role"] != "assistant"):
                st.caption("⚠️ 이 질문은 답을 받기 전에 중단됐어요. 다시 보내 주세요.")

    # 답을 만드는 동안 버튼을 누르면 Streamlit이 실행을 중단해 답이 사라짐 → 그동안은 잠금
    busy = bool(ss.get("pending"))
    st.pills("추천 질문", suggestions(ctx, area), key="sugg", on_change=_pick_suggestion,
             label_visibility="collapsed", width="stretch", wrap=True, disabled=busy)
    st.chat_input("답을 만드는 중이에요…" if busy else "관리비가 궁금한 내용을 물어보세요", key="chat_in",
                  on_submit=_on_chat_submit, disabled=(not has_key) or busy)
    if not has_key:
        st.caption("API 키가 없어서 챗봇은 꺼져 있어요. 오른쪽 리포트는 그대로 쓸 수 있어요.")
    question = ss.get("pending")
    ss["pending"] = None
    if question and has_key:
        with box:
            with st.chat_message("user"):
                st.markdown(question)
            with st.chat_message("assistant"):
                with st.spinner("DB를 조회하는 중이에요…", show_time=True):
                    _ask(question, dev, area)
        st.rerun()


# ═════════════════════════ 6. 내보내기 (개발자 모드) ═════════════════════════
def _pairs(with_conv: bool = False):
    out, q, conv = [], None, 1
    for m in st.session_state["messages"]:
        if m["role"] == "divider":
            q, conv = None, conv + 1
        elif m["role"] == "user":
            q = m
        elif q is not None:
            out.append((q, m, conv) if with_conv else (q, m))
            q = None
    return out


def export_csv() -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["대화", "시각", "모델", "기준 단지", "질문", "답변", "사용한 도구", "도구 입력·결과", "Gemini 호출 수(약)", "채점", "메모"])
    for q, a, conv in _pairs(with_conv=True):
        w.writerow([conv, q["time"], a.get("model", ""), q.get("ctx", ""), q["content"], a["content"],
                    ", ".join(c["tool"] for c in a.get("calls", [])),
                    json.dumps(a.get("calls", []), ensure_ascii=False, default=str),
                    a.get("n_requests") or "", a.get("grade", ""), a.get("memo", "")])
    return buf.getvalue().encode("utf-8-sig")


# ═════════════════════════ 7. 페이지 ═════════════════════════
_init_state()
ss = st.session_state
has_key = bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))

with st.sidebar:
    st.subheader("설정")
    if st.button("대화 새로 시작", width="stretch", disabled=bool(ss.get("pending")),
                 help="챗봇은 앞 대화를 잊고 새로 시작해요. 테스트 기록(CSV)은 지워지지 않아요."):
        ss["chat"], ss["followups"], ss["candidates"] = None, None, []
        if ss["messages"] and ss["messages"][-1]["role"] != "divider":
            ss["messages"].append({"role": "divider", "time": datetime.now().strftime("%H:%M:%S")})
        st.rerun()
    st.divider()
    dev = st.toggle("개발자 모드", key="dev", help="모델 선택, 도구 원본 결과, 채점·메모, CSV 내보내기")
    if dev:
        st.caption(f"API 키: {'설정됨 ✅' if has_key else '없음 ❌'}")
        opts = list(dict.fromkeys([ag.MODEL, ALT_MODEL, "gemini-3.5-flash", "gemini-3.5-flash-lite"]))
        ss["model"] = st.selectbox("Gemini 모델", opts, index=opts.index(ss["model"]) if ss["model"] in opts else 0,
                                   help="모델마다 하루 한도가 따로예요. 바꾸면 대화가 새로 시작돼요.")
        ss["guard"] = st.toggle("관리비 조건 가드레일", value=ss["guard"],
                                help="질문에 '관리비 N원 이하/이상', '관리비 제일 싼/비싼', 'N세대쯤'이 있는데 "
                                     "모델이 도구 인자에서 빠뜨리면 코드가 채워요. "
                                     "끄면 모델이 한 그대로 테스트할 수 있어요.")
        ss["use_ctx"] = st.toggle("화면과 챗봇 연결", value=ss["use_ctx"],
                                  help="보고 있는 단지를 챗봇에 알려 주고, 챗봇이 찾은 단지로 리포트를 바꿔요. "
                                       "끄면 기존 테스트와 같은 조건이 돼요.")
        total = sum(a.get("n_requests") or 0 for _, a in _pairs())
        st.caption(f"이번 세션 Gemini 호출: 약 {total}회 (모델당 하루 20회)")
        st.download_button("채점표 CSV", export_csv(), file_name="챗봇_테스트_기록.csv", mime="text/csv",
                           width="stretch", disabled=not _pairs())
        if st.button("기록 모두 지우기", width="stretch", disabled=bool(ss.get("pending")) or not ss["messages"],
                     help="화면의 대화와 CSV 기록을 전부 지워요. 지우기 전에 CSV를 내려받아 두세요."):
            ss["chat"], ss["messages"], ss["followups"], ss["candidates"] = None, [], None, []
            st.rerun()

stats = seoul_stats()


# 챗봇이 리포트를 바꾼 경우: 검색창 값은 위젯이 그려지기 전에만 바꿀 수 있어서 여기서 반영
if "query_next" in ss:
    ss["query"] = ss.pop("query_next")
if "pick_next" in ss:
    ss["pick"] = ss.pop("pick_next")


def _apply_query(q: str):
    q = (q or "").strip()
    hits = search(q) if q else []
    ss["hits"], ss["pick"] = hits, 0
    ss["sel"] = hits[0] if hits else None


def _on_query():
    _apply_query(ss["query"])


def _on_pick():
    hits, i = ss.get("hits") or [], ss.get("pick") or 0
    ss["sel"] = hits[i] if i < len(hits) else None


def _pick_example():
    ex = ss.get("example")
    if ex:
        ss["query"] = ex
        _apply_query(ex)
    ss["example"] = None


left, right = st.columns([1, 1.75], gap="large")

with right:   # 오른쪽: 검색 + 리포트 (챗봇보다 먼저 그려야 챗봇이 '지금 보는 단지'를 앎)
    st.markdown('<div class="hero-title">서울 아파트 관리비 리포트</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="hero-sub">서울 아파트 {stats["n"]:,}개 단지의 공용관리비(최근 12개월 중앙값, '
                f'{stats["period_label"]})와 신축 {stats["n_new"]}곳의 예측값</div>', unsafe_allow_html=True)
    s1, s2 = st.columns([3, 1])
    busy = bool(ss.get("pending"))
    s1.text_input("단지 검색", key="query", on_change=_on_query, disabled=busy,
                  placeholder="단지 이름 일부만 입력하고 Enter (예: 힐스테이트상도)")
    area = s2.number_input("전용면적 (㎡)", min_value=10.0, max_value=300.0, value=84.0, step=1.0, disabled=busy,
                           help="예상 월 관리비 계산에 써요. 34평형은 보통 전용 84㎡, 25평형은 59㎡예요.")
    st.pills("예시 단지", EXAMPLES, key="example", on_change=_pick_example, label_visibility="collapsed", disabled=busy)
    hits = ss.get("hits") or []
    if ss.get("query", "").strip() and not hits:
        st.info("검색 결과가 없어요. 한글 단지 이름으로 다시 검색해 보세요.")
    elif len(hits) > 1:
        more = " 이상" if len(hits) >= 50 else ""
        labels = [f"{h['단지명']} · {h['시군구']} · {int(h['세대수'] or 0):,}세대"
                  + (" · 신축" if h["데이터상태"] != "기존단지" else "") for h in hits]
        st.selectbox(f"검색 결과 {len(hits)}곳{more} (이름이 정확히 같은 단지가 맨 위)", range(len(hits)),
                     key="pick", on_change=_on_pick, disabled=busy,
                     format_func=lambda i: labels[i] if i < len(labels) else "")
    hit = ss.get("sel")
    ss["ctx"] = ({"name": hit["단지명"], "code": hit["단지코드"], "status": hit["데이터상태"]} if hit else None)
    st.write("")
    if hit is None:
        overview(stats)
    elif hit["데이터상태"] == "기존단지":
        report_existing(hit, area, stats, dev)
    else:
        report_newbuild(hit, area, stats)

with left:    # 왼쪽: 챗봇 (스크롤해도 고정)
    with st.container(key="chatpanel"):
        chat_panel(area, dev, has_key)
