# -*- coding: utf-8 -*-
"""AI Agent 6개 도구 — FastAPI (실제 DB: PostgreSQL mart, db_data.py로 조회).
[B5] 예전 목업 문구를 실제 DB 기준으로 정리. 챗봇 도구(agent_gemini.py)와 같은 답을 주도록 맞춤.
실행: uvicorn main:app --reload --port 8000
문서: http://127.0.0.1:8000/docs
"""
from typing import Optional, List
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

import db_data as md

app = FastAPI(title="관리비 분석 AI Agent API")


# ---------- 1. search_complex ----------
@app.get("/search_complex")
def search_complex(query: str, limit: int = 5):
    results = md.find_by_name(query, limit=limit)
    return {"results": results, "count": len(results), "전체_조건만족_수": md.count_by_name(query)}   # [B2]


# ---------- 2. filter_complexes ----------
@app.get("/filter_complexes")
def filter_complexes(
    시군구: Optional[str] = None,
    세대수_min: Optional[int] = None,
    세대수_max: Optional[int] = None,
    관리비_min: Optional[float] = None,
    관리비_max: Optional[float] = None,
    단지유형: Optional[str] = None,
    limit: int = 10,
    정렬: Optional[str] = None,          # [B3·B14] 관리비_낮은순 / 관리비_높은순
    세대수_목표: Optional[int] = None,    # [B3·B14] 이 세대수에 가까운 순
):
    if 정렬 is not None and 정렬 not in ("관리비_낮은순", "관리비_높은순"):
        raise HTTPException(status_code=400, detail="정렬은 '관리비_낮은순' 또는 '관리비_높은순'만 쓸 수 있어요")
    results, total = md.filter_complexes(시군구, 세대수_min, 세대수_max,
                                          관리비_min, 관리비_max, 단지유형, limit, 정렬, 세대수_목표)
    return {"results": results, "count": len(results), "전체_조건만족_수": total}


# ---------- 3. estimate_fee ----------
@app.get("/estimate_fee")
def estimate_fee(단지코드: str, 전용면적: float):
    row = md.get_by_code(단지코드)
    if row is not None:
        fee_per_area = row["공용관리비_전용당_median"]
        return {
            "단지명": row["단지명"],
            "전용면적": 전용면적,
            "공용관리비_전용당": round(fee_per_area, 1),
            "예상_월_관리비": round(fee_per_area * 전용면적),
            "기준_데이터상태": "기존단지(12개월 중앙값)",
        }
    nb = md.get_newbuild_by_code(단지코드)
    if nb is not None:
        pred = nb["예측값"]
        return {
            "단지명": nb["아파트명"],
            "전용면적": 전용면적,
            "공용관리비_전용당": round(pred, 1),
            "예상_월_관리비": round(pred * 전용면적),
            "예상_월_관리비_범위": [round(nb["pred_low"] * 전용면적), round(nb["pred_high"] * 전용면적)],
            "기준_데이터상태": f"신축단지({nb['model_name']} 예측, {nb['error_metric']} {round(nb['error_value'], 1)}%)",
        }
    raise HTTPException(status_code=404, detail="단지코드를 찾을 수 없습니다")


# ---------- 4. find_similar ----------
@app.get("/find_similar")
def find_similar(단지코드: str, top_n: int = 10):
    result = md.find_similar(단지코드, top_n=top_n)
    if result is None:
        _not_found(단지코드, "유사단지와 비교")
    return result


def _not_found(단지코드: str, what: str):
    """[B16] 신축단지면 '없다'(404)가 아니라 이유와 대신 쓸 API를 알려 준다(400)."""
    name = md.is_newbuild_code(단지코드)
    if name:
        raise HTTPException(status_code=400, detail=f"신축단지({name})라 실제 관리비 이력이 없어서 {what}할 수 없어요. "
                                                    f"POST /predict_new (단지명: {name})로 요청하면 예측값과 유사단지 10곳을 받을 수 있어요.")
    raise HTTPException(status_code=404, detail="단지코드를 찾을 수 없습니다")


# ---------- 5. predict_new ----------
class PredictNewInput(BaseModel):
    단지명: Optional[str] = None
    단지유형: Optional[str] = None
    세대수: Optional[int] = None
    세대당_평균전용면적: Optional[float] = None
    전용60이하비율: Optional[float] = None
    전용60_85비율: Optional[float] = None
    전용85_135비율: Optional[float] = None
    시군구: Optional[str] = None


@app.post("/predict_new")
def predict_new(body: PredictNewInput):
    if body.단지명:
        row = md.get_newbuild_by_name(body.단지명)
        if row is None:
            raise HTTPException(status_code=404, detail="신축 리스트에 없는 단지명입니다")
        return {
            "단지명": row["아파트명"],
            "예측_공용관리비_전용당": round(row["예측값"], 1) if row["예측값"] is not None else None,
            "예측_범위": [round(row["pred_low"], 1) if row["pred_low"] is not None else None,
                       round(row["pred_high"], 1) if row["pred_high"] is not None else None],
            "모델": row["model_name"],
            "오차율": f"{row['error_metric']} {round(row['error_value'], 1)}%",
            "안내": "확정값이 아닌 예측값이에요. 예측 범위와 함께 보세요.",
            "유사단지_Top10": row["유사단지_Top10"],
        }
    required = [body.단지유형, body.세대수, body.세대당_평균전용면적,
                body.전용60이하비율, body.전용60_85비율, body.전용85_135비율, body.시군구]
    if any(v is None for v in required):
        raise HTTPException(status_code=400, detail="단지명 또는 구조변수 7개를 모두 입력해야 합니다")
    # [B5] 구조변수 직접 입력 예측은 아직 모델 연동 전. 예전엔 고정 문구('랜덤포레스트, 오차율 약 14%')를 돌려줘서
    #      DB의 실제 모델명·오차율과 달랐음 → 숫자 없이 지원 안 한다고만 안내
    raise HTTPException(status_code=501, detail="구조변수 직접 입력 예측은 아직 지원하지 않아요. 신축 28곳은 단지명으로 조회해 주세요")


# ---------- 6. explain_factors ----------
@app.get("/explain_factors")
def explain_factors(단지코드: str):
    result = md.explain_factors(단지코드)
    if result is None:
        _not_found(단지코드, "결정요인을 설명")
    return result


@app.get("/")
def root():
    return {"status": "ok", "tools": ["search_complex", "filter_complexes", "estimate_fee",
                                       "find_similar", "predict_new", "explain_factors"],
            "note": "실제 DB(PostgreSQL mart) 기반"}
