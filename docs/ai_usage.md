# 외부 코드 및 AI 활용 내역

## 1. 외부 코드 (오픈소스 라이브러리)

아래 오픈소스 라이브러리를 사용했습니다. 외부에서 복사해 온 소스코드는 없으며, 분석·서비스 코드는 팀원이 직접 작성했습니다. 설치 목록은 `requirements.txt`에 있습니다.

| 구분 | 라이브러리 | 용도 |
|---|---|---|
| 데이터 처리 | pandas, numpy, scipy, openpyxl | 데이터 정제·집계, 엑셀 원자료 읽기 |
| 분석·모델링 | statsmodels | 다중회귀(OLS), VIF 계산 |
| | scikit-learn | 교차검증 분할(KFold), 신축 모델 비교용 RandomForest·선형회귀·원-핫 인코딩 |
| | LightGBM, XGBoost | 신축 단지 예측 모델 비교 및 최종 모델(LightGBM) |
| | gower, kmodes | 은마 사례 비교 분석의 Gower 거리, K-prototypes 군집 (유사단지 파이프라인의 Gower 거리·KNN은 직접 구현) |
| DB | SQLAlchemy, psycopg | PostgreSQL 적재·조회 |
| 서비스 | FastAPI, uvicorn, pydantic | 외부 조회 API |
| | Streamlit, altair | 웹 대시보드, 차트 |
| | google-genai | Gemini API 호출 (챗봇) |
| 기타 | matplotlib, tabulate, pytest | 분석 그림, 결과 표 출력, 예외 상황 테스트 |

## 2. AI 활용 내역

### (1) 서비스 기능으로 사용한 AI

- **Google Gemini API** (기본 `gemini-3.5-flash`, 예비 `gemini-3.5-flash-lite`): 챗봇의 자연어 질문 해석과 조회 도구 호출(Tool Calling)에 사용했습니다. 금액과 분석 결과는 Gemini가 만들지 않고, DB 조회 도구가 돌려준 값만 인용하도록 제한했습니다 (`api/agent_gemini.py`).

### (2) 개발 과정에서 보조 도구로 사용한 AI

**Claude (Anthropic)** 를 코딩 보조 도구로 사용했습니다.

- 코드 작성 중 문법·라이브러리 사용법 확인, 오류 메시지 원인 파악
- 코드 정리(사용하지 않는 코드 삭제, 파일 이름 통일)와 README·문서 문장 다듬기
- 보고서·발표자료의 수치가 분석 결과와 일치하는지 대조

문제 정의, 데이터 수집·전처리 기준, 분석 설계, 모델 선택, 결과 해석은 팀원이 직접 수행했습니다. AI가 제안한 내용은 팀원이 직접 실행해 결과를 확인한 뒤에만 반영했습니다.
