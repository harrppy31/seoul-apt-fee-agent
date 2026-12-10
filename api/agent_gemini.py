# -*- coding: utf-8 -*-
"""관리비 분석 AI Agent — Gemini(google-genai) 버전. Claude 대신 쓰고 싶을 때 이 파일을 실행.
mock_data.py의 6개 함수를 그대로 "자동 함수 호출(automatic function calling)"에 넘긴다 —
Gemini SDK가 알아서 함수를 호출하고 결과를 받아 최종 답변까지 만들어준다(수동 루프 불필요).

실행 전: pip install google-genai, GEMINI_API_KEY 환경변수 설정 필요.
실행: python agent_gemini.py "힐스테이트상도센트럴파크 관리비 얼마나 나와요?"
"""
import os
import re
import sys
from pathlib import Path
from typing import Optional

from google import genai
from google.genai import types

sys.path.insert(0, str(Path(__file__).parent))
import db_data as md

# 실제 API 호출로 확인함: gemini-2.5-flash는 신규 사용자에게 404(지원 종료) 에러가 떴고,
# 에러 메시지가 직접 gemini-3.8-flash를 추천 + client.models.list()에도 실제로 존재 확인됨.
# 2026-11-25: 기본 모델을 flash로 바꿈. flash-lite는 관리비 조건(관리비_이하/이상)을 도구에 한 번도 넣지 못했음
# (프롬프트·인자 이름을 바꿔도 4번 연속 실패, flash는 한 번에 성공). lite는 한도가 남을 때 쓰는 예비 모델
MODEL = "gemini-3.5-flash"
FALLBACK_MODEL = "gemini-3.5-flash-lite"

# 2026-11-25 v4: v2(1·2차 버그) + v3(규칙 4·6·7·10) + v4(규칙 6: 관리비 조건 넣는 법, 월 금액 구분). 숫자·모델명은 프롬프트에 넣지 않음
# 2026-11-26 v4.1: 규칙 6·8에 정렬 사용법(B3·B14), 규칙 7에 '도구 이름을 답에 쓰지 말 것'(B29)
SYSTEM_PROMPT = """당신은 서울시 아파트 공용관리비를 DB 도구로 조회해 답하는 AI Agent입니다.

[숫자와 근거]
1. 금액·수치·순위·모델명·오차율은 이번 대화에서 받은 도구 결과에 있는 값만 그대로 인용하세요. 기억이나 일반 상식으로 숫자를 만들지 마세요.
2. 계산은 도구에 맡기세요. 예상 월 관리비는 estimate_fee로 구하고, 직접 곱하거나 단위를 환산하지 마세요. 도구 값 두 개의 차이를 말할 때만, 두 값을 함께 보여 주고 뺄셈 결과를 말할 수 있어요.
3. "왜"에 대한 설명은 explain_factors 결과에 있는 요인만 쓰세요. 도구 결과에 없는 원인이나 속성(단지유형, 연식, 시설 등)을 짐작해서 말하지 마세요.

[도구 고르기]
4. 질문에 필요한 도구만 부르세요.
   - 관리비 수준을 물으면: search_complex (면적을 말했으면 estimate_fee까지)
   - 결정요인: 사용자가 '왜', '이유'를 물을 때만 explain_factors
   - 신축 예측: search_complex 결과의 데이터상태가 '신축단지'이거나 사용자가 신축이라고 말할 때만 predict_new
   같은 도구를 같은 입력으로 두 번 부르지 마세요.
5. 단지 이름은 사용자가 쓴 표현 그대로 먼저 검색하세요. 결과가 없으면 띄어쓰기를 빼거나, '아파트'를 빼거나, 더 짧게 바꿔 다시 검색하세요. 그래도 없으면 비슷한 후보를 보여 주며 되물으세요. 영어 이름은 한글 단지명으로 바꿔 띄어쓰기 없이 검색하세요.
6. 사용자가 말한 조건(지역, 세대수, 관리비, 단지유형)은 빠짐없이 filter_complexes 인자로 넣으세요. 사용자가 말하는 "관리비 N원"은 ㎡당 공용관리비로 보고 그대로 넣으면 돼요. 예: "관리비 1500원 이하" → 관리비_이하=1500, "관리비 100원도 안 되는" → 관리비_이하=100, "1000세대 이상" → 세대수_min=1000. "관리비 제일 싼/가장 저렴한" → 정렬="관리비_낮은순", "관리비 제일 비싼" → 정렬="관리비_높은순", "500세대쯤/정도" → 세대수_목표=500(범위를 임의로 만들지 마세요). 단, "월 20만원"처럼 한 달 금액이면 ㎡당 조건으로 넣지 말고 전용면적을 되물으세요. 도구 결과의 적용된_조건이 사용자가 말한 조건과 다르면 인자를 고쳐서 다시 부르고, 받은 결과를 직접 다시 거르지 마세요.

[결과 전달]
7. 단지 이름으로 검색한 결과가 2곳 이상이면 목록을 보여 주고 어느 단지인지 되물으세요. 조건으로 검색한 결과(filter_complexes)는 받은 목록을 단지명·세대수·관리비와 함께 그대로 보여 주세요. 어느 쪽이든 도구가 전체_조건만족_수를 주면 "전체 N곳 중 M곳"이라고 함께 밝히세요. 답에는 도구 이름(search_complex, estimate_fee, predict_new 등)이나 인자·결과 이름(관리비_이하, 전체_조건만족_수 등)을 쓰지 말고 "예상 월 관리비를 계산해 드릴게요"처럼 평소 말로 쓰세요.
8. '제일', '가장', '최저', '최고'나 범위처럼 전체를 판단하는 말은 정렬된 결과나 전체 집계가 있을 때만 하세요. 일부만 받았다면 "받은 M곳 중에서는"이라고 범위를 밝히세요. 적용된_조건에 정렬이 있으면 결과의 첫 단지가 그 조건 전체에서 가장 싼(비싼) 단지예요.
9. 질문에 담긴 전제(예: "제일 비싸다던데", "○○원이라던데")는 도구 결과로 확인하고, 다르면 먼저 바로잡으세요. 확인할 값이 없으면 확인할 수 없다고 말하세요.
10. 단지가 있는지, 몇 곳인지 묻는 질문도 반드시 도구로 확인한 뒤에 답하세요. 도구를 부르지 않고 "없다"고 하지 마세요. 도구가 결과를 못 찾으면 "해당 조건에 맞는 단지를 찾지 못했어요"라고만 답하고, 일반적인 수준이나 범위 같은 숫자를 덧붙이지 마세요.

[단위]
11. estimate_fee의 면적은 전용면적(㎡)이에요. 사용자가 '평'으로 물으면 평을 ㎡로 직접 바꾸지 말고 전용면적이 몇 ㎡인지 되물으세요. 되물을 때 "34평형은 보통 전용 84㎡"처럼 흔한 대응을 예로 들 수는 있어요.

[신축 단지]
12. 신축 단지는 검색 결과의 데이터상태가 '신축단지'인 단지예요. 단지코드가 있어도 신축일 수 있어요. 신축을 다룰 때는 predict_new의 예측값과 예측 범위를 먼저 보여 주고, 도구가 준 모델명과 오차율을 그대로 인용해 "확정값이 아닌 예측값"이라고 안내하세요.
13. 신축 단지의 결정요인을 물으면 explain_factors는 관리비 이력이 있는 기존 단지만 가능하다고 안내하고, predict_new가 준 유사단지와 비교해 설명하세요. 신축 단지에는 find_similar 대신 predict_new의 유사단지를 쓰세요.

[대화 문맥]
14. "거기", "이 단지", "그 단지"는 직전 답에서 마지막으로 이야기한 단지를 가리켜요. 직전 답이 다른 단지(예: 더 싼 유사단지)를 소개했다면 그 단지로 보고, 그 단지코드로 도구를 부르세요.
15. 기존 단지의 관리비는 "최근 12개월 중앙값" 기준임을 밝히세요.
"""


# Gemini의 자동 함수 호출은 타입힌트+docstring(Args 섹션)이 있는 평범한 파이썬 함수를
# 그대로 넘기면 된다 — 별도 데코레이터가 필요 없다(Claude의 @beta_tool과 다른 점).

def search_complex(query: str, limit: int = 5) -> dict:
    """단지명(전체 또는 일부)으로 단지를 검색한다. 띄어쓰기·'아파트'는 무시하고, 이름이 정확히 같은 단지부터 돌려준다.

    Args:
        query: 단지명 전체 또는 일부 (예: "래미안", "상도").
        limit: 최대 반환 개수.
    """
    results = md.find_by_name(query, limit=limit)
    # [B2] 전체 개수도 함께 (filter_complexes와 같은 이름 → 프롬프트 규칙 7이 그대로 적용)
    return {"results": results, "count": len(results), "전체_조건만족_수": md.count_by_name(query)}


def filter_complexes(시군구: Optional[str] = None, 세대수_min: Optional[int] = None,
                      세대수_max: Optional[int] = None, 관리비_이상: Optional[float] = None,
                      관리비_이하: Optional[float] = None, 단지유형: Optional[str] = None,
                      limit: int = 10, 정렬: Optional[str] = None, 세대수_목표: Optional[int] = None) -> dict:
    """조건(지역, 세대수 범위, ㎡당 관리비 범위, 단지유형)으로 단지를 검색한다.
    사용자가 "관리비 N원 이하/이상"이라고 하면 N을 관리비_이하/관리비_이상에 그대로 넣는다.

    Args:
        시군구: 자치구명 (예: "강남구").
        세대수_min: 세대수 하한 ("N세대 이상" → N).
        세대수_max: 세대수 상한 ("N세대 이하" → N).
        관리비_이상: ㎡당 공용관리비(원) 하한 ("관리비 N원 이상" → N).
        관리비_이하: ㎡당 공용관리비(원) 상한 ("관리비 N원 이하", "N원도 안 되는" → N).
        단지유형: 아파트/주상복합 등.
        limit: 최대 반환 개수.
        정렬: "관리비_낮은순" 또는 "관리비_높은순" ("관리비 제일 싼" → 관리비_낮은순, "제일 비싼" → 관리비_높은순).
        세대수_목표: "N세대쯤/정도" → N. 범위를 만들지 않아도 N에 가까운 단지부터 돌려준다.
    """
    # 2026-11-25: 인자 이름을 관리비_min/max → 관리비_이상/이하로 바꿈.
    # 테스트에서 Gemini가 '관리비 1500원 이하'를 관리비_max에 한 번도 넣지 않았음(3번 연속) → 사용자 표현과 같은 말로
    if 정렬 is not None and 정렬 not in ("관리비_낮은순", "관리비_높은순"):   # [B3·B14]
        return {"error": "정렬은 '관리비_낮은순' 또는 '관리비_높은순'만 쓸 수 있어요. 고쳐서 다시 불러 주세요.",
                "받은_정렬": 정렬}
    results, total = md.filter_complexes(시군구, 세대수_min, 세대수_max, 관리비_이상, 관리비_이하, 단지유형, limit,
                                         정렬, 세대수_목표)
    applied = {k: v for k, v in {"시군구": 시군구, "세대수_min": 세대수_min, "세대수_max": 세대수_max,
                                  "관리비_이상": 관리비_이상, "관리비_이하": 관리비_이하, "단지유형": 단지유형,
                                  "정렬": 정렬, "세대수_목표": 세대수_목표}.items()
               if v is not None}
    return {"results": results, "count": len(results), "전체_조건만족_수": total, "적용된_조건": applied}


# ───── 가드레일: 관리비 조건 보완 ─────
# Gemini(특히 flash-lite)가 "관리비 1500원 이하"를 filter_complexes 인자에서 빼먹는 일이 반복돼서,
# 질문에 관리비 조건이 분명히 있는데 인자가 비어 있을 때만 코드가 채워 넣는다. 모델이 넣은 값은 건드리지 않음.
_FEE_CTX = r"(?:관리비|㎡당|m2당|제곱미터당|평방미터당)"
_LE_WORDS = r"안\s*넘|안\s*되|이하|미만|아래|비싸지\s*않|저렴|싼"
_GE_WORDS = r"이상|초과|넘|비싼|높은"


def extract_fee_condition(question: str) -> dict:
    """질문에서 ㎡당 관리비 조건을 읽는다. 예: '관리비 1500원 이하' → {'관리비_이하': 1500}.
    '월 관리비 20만원'처럼 한 달 금액이면 ㎡당 조건이 아니므로 읽지 않는다."""
    t = (question or "").replace(",", "")
    if re.search(r"월\s*관리비|만\s*원", t):
        return {}
    m = re.search(_FEE_CTX + r"[^\d]{0,12}?(\d+(?:\.\d+)?)\s*원?\s*[~\-]\s*(\d+(?:\.\d+)?)\s*원", t)
    if m:
        lo, hi = float(m.group(1)), float(m.group(2))
        return {"관리비_이상": lo, "관리비_이하": hi} if hi < 10000 else {}
    m = re.search(_FEE_CTX + r"[^\d]{0,12}?(\d+(?:\.\d+)?)\s*원?\s*(?:도|이|가|보다)?\s*(" + _LE_WORDS + "|" + _GE_WORDS + ")", t)
    if not m or float(m.group(1)) >= 10000:
        return {}
    n, word = float(m.group(1)), m.group(2)
    return {"관리비_이하": n} if re.fullmatch(_LE_WORDS, word) else {"관리비_이상": n}


# [B3·B14] 정렬 조건 보완: '관리비 제일 싼/비싼'과 'N세대쯤'. '관리비'라는 말과 가까이 있을 때만 읽는다.
_SORT_LOW = r"(?:제일|가장|젤)\s*(?:싼|싸|저렴|낮)"
_SORT_HIGH = r"(?:제일|가장|젤)\s*(?:비싼|비싸|높)"
_ABOUT = r"(?:쯤|정도|내외|안팎|가량|전후)"


def _near_fee(t: str, words: str) -> bool:
    """최상급 표현 앞뒤 20자 안에 '관리비'가 있으면 True. 바로 앞이 '세대수'(예: 세대수 제일 높은)면 관리비 정렬이 아니므로 뺀다."""
    for m in re.finditer(words, t):
        if "세대" in t[max(0, m.start() - 6):m.start()]:
            continue
        if re.search(_FEE_CTX, t[max(0, m.start() - 20):m.end() + 20]):
            return True
    return False


def extract_sort_condition(question: str) -> dict:
    """질문에서 정렬 조건을 읽는다. 예: '관리비 제일 싼' → {'정렬': '관리비_낮은순'},
    '세대수 500쯤' / '500세대 정도' → {'세대수_목표': 500}. 싼 것과 비싼 것을 둘 다 물으면 정렬은 채우지 않는다."""
    t = (question or "").replace(",", "")
    out = {}
    both = re.search(_SORT_LOW + "|최저", t) and re.search(_SORT_HIGH + "|최고", t)
    # '최저·최고'는 뜻이 넓어서 '관리비 최저', '관리비가 최고'처럼 관리비 바로 뒤에 붙을 때만 읽는다
    low = _near_fee(t, _SORT_LOW) or bool(re.search(_FEE_CTX + r"\S{0,2}\s*최저", t))
    high = _near_fee(t, _SORT_HIGH) or bool(re.search(_FEE_CTX + r"\S{0,2}\s*최고", t))
    if not both and low != high:
        out["정렬"] = "관리비_낮은순" if low else "관리비_높은순"
    m = (re.search(r"(\d+)\s*세대\s*" + _ABOUT, t)
         or re.search(r"세대수?\s*(?:가|는|이)?\s*(\d+)\s*(?:세대)?\s*" + _ABOUT, t))
    if m:
        out["세대수_목표"] = int(m.group(1))
    return out


def guard_filter_args(question: str, kwargs: dict) -> tuple[dict, dict]:
    """filter_complexes 인자에 질문 속 관리비 조건·정렬 조건이 빠졌으면 채운 인자와, 코드가 채운 부분을 돌려준다."""
    want = {**extract_fee_condition(question), **extract_sort_condition(question)}
    added = {k: v for k, v in want.items() if kwargs.get(k) is None}
    return ({**kwargs, **added} if added else kwargs), added


def estimate_fee(단지코드: str, 전용면적: float) -> dict:
    """단지코드와 전용면적(㎡)으로 예상 월 관리비 금액을 계산한다.

    Args:
        단지코드: 단지 고유 코드.
        전용면적: 전용면적(㎡ 단위). 평형(평)이 아님 — 사용자가 평으로 말하면 직접 환산하지 말고 전용면적을 되물을 것.
    """
    row = md.get_by_code(단지코드)
    if row is not None:
        fee_per_area = row["공용관리비_전용당_median"]
        return {
            "단지명": row["단지명"], "전용면적": 전용면적,
            "공용관리비_전용당": round(fee_per_area, 1),
            "예상_월_관리비": round(fee_per_area * 전용면적),
            "기준_데이터상태": "기존단지(12개월 중앙값)",
        }
    nb = md.get_newbuild_by_code(단지코드)
    if nb is not None:
        pred = nb["예측값"]
        return {
            "단지명": nb["아파트명"], "전용면적": 전용면적,
            "공용관리비_전용당": round(pred, 1),
            "예상_월_관리비": round(pred * 전용면적),
            "예상_월_관리비_범위": [round(nb["pred_low"] * 전용면적), round(nb["pred_high"] * 전용면적)],
            "기준_데이터상태": f"신축단지({nb['model_name']} 예측, {nb['error_metric']} {round(nb['error_value'], 1)}%)",
        }
    return {"error": "단지코드를 찾을 수 없습니다"}


def find_similar(단지코드: str, top_n: int = 10) -> dict:
    """Gower 거리 기반으로 유사한 단지 top_n개를 찾아 관리비를 비교한다.

    Args:
        단지코드: 기준 단지 코드.
        top_n: 비교할 유사 단지 개수.
    """
    result = md.find_similar(단지코드, top_n=top_n)
    if result is None:
        return _not_found(단지코드, "유사단지와 비교")
    return result


def _not_found(단지코드: str, what: str) -> dict:
    """[B16] 결과가 없을 때: 신축단지면 '없다'가 아니라 이유와 대신 쓸 도구를 알려 준다."""
    name = md.is_newbuild_code(단지코드)
    if name:
        return {"error": f"신축단지({name})라 실제 관리비 이력이 없어서 {what}할 수 없어요. "
                         f"predict_new(단지명='{name}')를 부르면 예측값과 비교용 유사단지 10곳을 받을 수 있어요.",
                "단지명": name, "데이터상태": "신축단지"}
    return {"error": "단지코드를 찾을 수 없습니다"}


def predict_new(단지명: Optional[str] = None) -> dict:
    """관리비 이력이 없는 신축 단지의 예상 관리비를 예측하고, 비교용 유사단지 Top10을 함께 제공한다.

    Args:
        단지명: 신축 단지명 (28개 신축 후보 리스트 중 하나).
    """
    if not 단지명:
        return {"error": "단지명을 입력해야 합니다"}
    row = md.get_newbuild_by_name(단지명)
    if row is None:
        return {"error": "신축 리스트에 없는 단지명입니다"}
    pred = row["예측값"]
    return {
        "단지명": row["아파트명"],
        "예측_공용관리비_전용당": round(pred, 1) if pred is not None else None,
        "예측_범위": [round(row["pred_low"], 1) if row["pred_low"] is not None else None,
                   round(row["pred_high"], 1) if row["pred_high"] is not None else None],
        "모델": row["model_name"],
        "오차율": f"{row['error_metric']} {round(row['error_value'], 1)}%",
        "안내": "확정값이 아닌 예측값이에요. 예측 범위와 함께 보세요.",
        "유사단지_Top10": row["유사단지_Top10"],
    }


def explain_factors(단지코드: str) -> dict:
    """관리비가 왜 그 수준인지 결정요인(BIC 회귀 기반)을 설명한다. 기존 단지(관리비 이력 보유)만 가능하다.

    Args:
        단지코드: 기존 단지 코드.
    """
    result = md.explain_factors(단지코드)
    if result is None:
        return _not_found(단지코드, "결정요인을 설명")
    return result


TOOLS = [search_complex, filter_complexes, estimate_fee, find_similar, predict_new, explain_factors]


def ask(question: str) -> str:
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=60_000))  # 60초 넘으면 끊음
    import functools

    @functools.wraps(filter_complexes)
    def _guarded_filter(**kwargs):
        return filter_complexes(**guard_filter_args(question, kwargs)[0])

    tools = [_guarded_filter if f is filter_complexes else f for f in TOOLS]
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,
        tools=tools,  # 자동 함수 호출 - SDK가 알아서 호출/루프 처리
    )
    # SDK 자체 경고: 자동 함수 호출은 generate_content 대신 Chat(send_message)에서 쓰는 걸 권장
    chat = client.chats.create(model=MODEL, config=config)
    response = chat.send_message(question)
    return response.text


if __name__ == "__main__":
    q = sys.argv[1] if len(sys.argv) > 1 else "힐스테이트상도센트럴파크 관리비 얼마나 나와요?"
    print(f"Q: {q}\n")
    try:
        print(ask(q))
    except Exception as e:
        print(f"에러 발생: {e}")
        print("\n사용 가능한 모델 목록 확인 시도:")
        try:
            api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
            client = genai.Client(api_key=api_key)
            for m in client.models.list():
                print(" -", m.name)
        except Exception as e2:
            print("모델 목록 조회도 실패:", e2)
