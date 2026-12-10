# 서울 아파트 공용관리비 비교·예측 AI 에이전트

같은 서울 아파트라도 ㎡당 공용관리비는 단지 조건에 따라 크게 다릅니다. 이 프로젝트는 K-apt 공개자료로 단지 조건을 반영한 **기대 공용관리비**를 만들고, 유사단지 비교·결정요인 설명·신축 단지 예측을 자연어 질의응답으로 제공합니다.

- 팀: 5조 (데이터사이언스학과) · 권단은, 김주은, 김지우 · 지도교수 이병걸
- 기간: 2026.09 ~ 2026.12

## 주요 결과

| 항목 | 방법 | 결과 |
|---|---|---|
| 기대 공용관리비 | 다중회귀, log(㎡당 공용관리비) | 교차검증 R² 0.664 |
| 유사단지 탐색 | Gower 거리 + KNN, 서울 전체 Top-10 (임대는 임대끼리) | 백테스트 R² 0.634, 오차율 중앙값 11.3% |
| 신축 단지 예측 | LightGBM (다중회귀·XGBoost·RandomForest와 비교) | 홀드아웃 오차율 중앙값 10.9% (4개 모델 중 최저) |
| 조회 성능 | 단지 리포트용 사전계산 마트 6개 | 단지 1건 조회 쿼리 12회 → 1회 |

분석 대상: 서울 3,185개 단지 중 검증을 통과한 2,798개 단지, 신축 예정 단지 28곳.

## 구조

```
preprocess/                 원자료 → 분석용 데이터셋 (전처리)
  build_analysis_dataset.py   관리비 원자료 정제·QA 플래그·단지당 1행 데이터셋
  impute_missing.py           수치형 변수 결측 대체
  denom_rule.py               ㎡당 관리비 분모 면적 결정 규칙
  recompute_complex_y.py      분모 규칙으로 대표값 재계산
  build_monthly_dataset.py    단지×월 데이터셋 (DB fact_fee 적재용)
  build_newbuild_input.py     신축 단지 입력 데이터 (입주예정 후보 매칭 → 예측 대상 28곳)
analysis/                   방법 선택 근거가 된 비교 분석
  similar_complex.py          유사단지: KNN(Gower) vs K-prototypes
  stepwise_bic.py             회귀 변수 선택 (BIC 단계적 선택)
  newbuild_holdout_4models.py 신축 예측 4개 모델 홀드아웃 비교 (보고서 수치)
fee_analysis/               DB 적재·분석 파이프라인 (자세한 내용은 fee_analysis/README.md)
  src/load_db.py              전처리 CSV → PostgreSQL 스타스키마 적재·검증
  src/knn.py                  유사단지 → mart_similar
  src/regression.py           결정요인 회귀 → mart_factor
  src/predict.py              신축 예측(LightGBM) → mart_prediction
  src/marts/                  화면·챗봇 조회용 마트
  src/run_all.py              전체 실행
  sql/                        스키마·뷰·검증 쿼리
api/                        화면·챗봇·API
  dashboard.py                Streamlit 웹 화면 (단지 리포트 + 챗봇)
  agent_gemini.py             대화형 에이전트 (DB 조회 도구 호출)
  db_data.py                  DB 조회 함수
  main.py                     FastAPI 조회 API
  db.py                       DB 연결
docs/
  data_schema.md              데이터 출처·전처리 기준·DB 스키마·이용 조건
  sample/                     분석용 데이터셋 샘플 20행
  agent_eval/                 질문 시나리오·답변 규칙, 테스트 결과, 버그 수정 목록
tests/
  test_edge_cases.py          예외 상황 테스트 (DB 조회 함수, LLM 호출 없음)
```

## 팀원별 담당 (보고서 10장 기준)

| 팀원 | 담당 | 주요 폴더·파일 |
|---|---|---|
| 권단은 | 데이터 수집·정제, Feature Engineering, 신축 예측, Agent(Tool Calling) | `preprocess/`, `fee_analysis/src/predict.py`, `analysis/newbuild_holdout_4models.py`, `api/agent_gemini.py` |
| 김주은 | 다중회귀, 질문 시나리오·Agent 평가셋, 웹 화면·시각화 | `fee_analysis/src/regression.py`, `api/dashboard.py`, `docs/agent_eval/` |
| 김지우 | EDA, 유사단지(Gower·KNN), FastAPI, DB·조회 마트 | `fee_analysis/src/eda.py`, `knn.py`, `load_db.py`, `marts/`, `sql/`, `api/main.py` |

## 실행

1. Python 3.12, PostgreSQL 설치 후 데이터베이스 `fee` 생성
2. `pip install -r requirements.txt`
3. DB 접속 정보: `fee_analysis/.env.example`, `api/.env.example`을 각각 `.env`로 복사하고 비밀번호 입력
4. Gemini API 키는 `.env`가 아니라 환경변수로 설정
   - Windows: `setx GEMINI_API_KEY 키값` (설정 후 터미널·에디터를 새로 열어야 적용)
   - Mac/Linux: `export GEMINI_API_KEY=키값`
5. 전처리: 원자료를 `data/`에 넣고 `preprocess/` 스크립트를 위 목록 순서대로 실행 (결과도 `data/`에 저장)
6. `python fee_analysis/src/run_all.py` (전처리 결과를 `data/`에서 이름 그대로 읽음)
7. `streamlit run api/dashboard.py`
8. 예외 상황 테스트: `pytest tests/ -v` (DB 적재 후, Gemini 키 불필요)

데이터 파일(K-apt 공개자료 가공본)과 접속 정보(`.env`, API 키)는 저장소에 포함하지 않았습니다. 입력 파일 목록은 `docs/data_schema.md`에 있습니다.
