# -*- coding: utf-8 -*-
"""예외 상황 테스트: 에이전트 도구가 쓰는 DB 조회 함수(api/db_data.py)

에이전트 평가(docs/agent_eval/)에서 나온 예외 상황과 버그 수정(B2·B3·B4 등)이
DB 조회 단계에서 지켜지는지 확인한다. LLM은 부르지 않으므로 Gemini 키가 필요 없다.

실행:  pytest tests/ -v
필요:  run_all.py로 적재한 DB, api/.env 또는 환경변수 FEE_DB_URL
       DB에 연결할 수 없으면 전부 skip 된다.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))

try:
    from sqlalchemy import text
    import db
    import db_data as D

    with db.engine().connect() as _con:
        _con.execute(text("SELECT 1 FROM mart_report_complex LIMIT 1"))
except Exception as e:  # DB 주소 없음, 연결 실패, 테이블 없음
    pytest.skip(f"DB에 연결할 수 없어 건너뜀: {e}", allow_module_level=True)

EXISTING = "힐스테이트상도센트럴파크"     # 시나리오 S1·S4·S5에 쓰인 기존 단지
NEWBUILD = "힐스테이트 메디알레"          # 시나리오 S7에 쓰인 신축 단지


def _code_of(name):
    rows = D.find_by_name(name, limit=1)
    assert rows, f"{name} 을(를) DB에서 찾지 못함"
    return rows[0]["단지코드"]


# ── 단지 이름 검색 ───────────────────────────────────────────
def test_없는_단지는_빈_결과():                       # E2
    assert D.find_by_name("구름위아파트") == []
    assert D.count_by_name("구름위아파트") == 0


def test_띄어쓰기가_달라도_같은_단지():               # B13·B22
    a = D.find_by_name(EXISTING, limit=1)
    b = D.find_by_name("힐스테이트 상도 센트럴파크", limit=1)
    assert a and b and a[0]["단지코드"] == b[0]["단지코드"]


def test_이름이_정확히_같은_단지가_맨_앞():           # B22
    rows = D.find_by_name(EXISTING, limit=5)
    assert D._norm_name(rows[0]["단지명"]) == D._norm_name(EXISTING)


def test_아파트만_검색해도_오류_없음():
    rows = D.find_by_name("아파트", limit=3)
    assert isinstance(rows, list)


def test_여러_건이면_전체_개수를_알_수_있음():        # S2, B2
    shown = D.find_by_name("래미안", limit=5)
    total = D.count_by_name("래미안")
    assert len(shown) == 5
    assert total > len(shown)


# ── 조건 검색 ────────────────────────────────────────────────
def test_비현실적인_관리비_조건은_0건():              # S10
    rows, total = D.filter_complexes(관리비_max=100)
    assert rows == [] and total == 0


def test_극단적인_세대수_조건은_0건():                # E4
    rows, total = D.filter_complexes(세대수_min=1_000_000)
    assert rows == [] and total == 0


def test_세대수_목표에_가까운_순서():                 # S9, B3
    rows, total = D.filter_complexes(시군구="마포구", 세대수_min=300, 세대수_max=700,
                                     세대수_목표=500, limit=10)
    assert total >= len(rows) > 0
    gaps = [abs(r["세대수"] - 500) for r in rows]
    assert gaps == sorted(gaps)


def test_표시_개수보다_전체_개수가_많을_수_있음():    # S3
    rows, total = D.filter_complexes(시군구="강남구", 세대수_min=1000, limit=10)
    assert len(rows) <= 10 and total >= len(rows)


# ── 신축 단지 ────────────────────────────────────────────────
def test_신축_붙여쓰기_이름도_예측을_찾음():          # E3, B4
    assert D.get_newbuild_by_name("힐스테이트메디알레") is not None


def test_신축_예측에는_모델명과_오차율이_있음():      # S7, 답변 규칙: 도구 값 그대로 인용
    p = D.get_newbuild_by_name(NEWBUILD)
    assert p is not None
    assert p["model_name"] and p["error_metric"] and p["error_value"] is not None
    assert p["pred_low"] <= p["예측값"] <= p["pred_high"]
    assert len(p["유사단지_Top10"]) > 0


def test_신축은_결정요인_분석_대상이_아님():          # S8, 답변 규칙 4
    code = D.get_newbuild_by_name(NEWBUILD)["complex_code"]
    assert D.is_newbuild_code(code)
    assert D.explain_factors(code) is None
    assert D.get_by_code(code) is None


def test_기존_단지는_신축으로_판정되지_않음():
    assert D.is_newbuild_code(_code_of(EXISTING)) is None


# ── 단지코드 조회 ────────────────────────────────────────────
def test_없는_단지코드는_None():
    for f in (D.get_by_code, D.find_similar, D.explain_factors, D.get_newbuild_by_code):
        assert f("ZZZ_NOT_EXIST") is None


def test_유사단지_비교_값이_일관됨():                 # S5
    r = D.find_similar(_code_of(EXISTING))
    assert r is not None and 0 < len(r["유사단지"]) <= 10
    base = r["기준단지"]["공용관리비_전용당"]
    for s in r["유사단지"]:
        expected = (s["공용관리비_전용당"] - base) / base * 100
        assert abs(s["차이_퍼센트"] - expected) < 0.2
    assert r["적정성_평가"] in ("저렴함", "비슷함", "비쌈")
