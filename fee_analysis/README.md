# 관리비 분석 (DB 적재 · 유사단지 KNN · 결정요인 회귀 · EDA)

전처리 코드는 저장소 루트의 `preprocess/`에 있다. 이 폴더는 **전처리 이후** 단계만 맡고, 입력은 `preprocess/`가 저장소 루트 `data/`에 만든 파일을 이름 그대로 읽는다 (git 제외).

```
data/
   complex_analysis_dataset.csv            결측 대체 전 (DB·KNN·EDA)
   complex_analysis_dataset_imputed.csv    결측 대체본 (회귀)
   complex_monthly_dataset_imputed.csv     단지×월 (항목은 열) + 상태 표시 → fact_fee
   newbuild_complexes.csv                  신축 단지 목록 (관리비 이력 없음)
```

## 폴더 구성

```
fee_analysis/
├─ README.md
├─ sql/
│    01_schema.sql     스타스키마(dim 4 + fact 1) + Mart 5 + etl_log 생성
│    02_views.sql      에이전트 도구가 조회하는 뷰
│    03_checks.sql     적재 후 검증 쿼리 (모두 0이어야 정상)
├─ src/
│    config.py         경로·DB 주소·변수 목록·기준값 (숫자는 여기서만 수정)
│    db.py             PostgreSQL 연결·SQL 파일 실행 공통 함수
│    eda.py            전처리 규칙 기준 EDA
│    load_db.py        CSV → DB 적재 + 검증
│    knn.py            유사단지 KNN → mart_similar
│    regression.py     결정요인 회귀 → mart_factor
│    pred_data.py      신축 예측 공통 (데이터·모델 정의·Gower 유사단지)
│    predict.py        신축 예상 관리비 (LightGBM) → mart_prediction, 근거 단지 → mart_similar
└─ outputs/             (자동 생성) 결과 csv·그림
     eda/
```

## 처음 한 번만

```
pip install -r ../requirements.txt   # 저장소 루트의 requirements.txt
psql -U postgres -c "CREATE DATABASE fee;"        # (pgAdmin에서 만들어도 됨)
```

DB 주소는 `.env` 파일로 넘긴다 (비밀번호를 코드에 쓰지 않기 위해).
`.env.example`을 복사해 이름을 `.env`로 바꾸고 비밀번호만 고친다. VS Code 실행 버튼으로 돌려도 자동으로 읽는다.

```
FEE_DB_URL=postgresql+psycopg://postgres:비밀번호@localhost:5432/fee
```

## 실행 순서 (fee_analysis 폴더에서)

```
python src/eda.py              # 1. 받은 데이터가 전처리 규칙대로인지 확인 (DB 불필요)
python src/load_db.py          # 2. 테이블 생성·적재 (스키마 → 차원 → 팩트 → Mart → 검증)
python src/knn.py              # 3. 유사단지 계산·백테스트 → mart_similar
python src/regression.py       # 4. 회귀 적합·진단 → mart_factor
python src/predict.py          # 5. 신축 예측 → mart_prediction
python src/load_db.py --check  # 6. 전체 검증 (모두 OK여야 정상)
```

위 순서 + 추가 마트를 한 번에: `python src/run_all.py` (DB 재적재 없이 분석·마트만: `--skip-load`)

## 화면·챗봇 조회 마트 (src/marts/mart_report.py)

api/db_data.py·dashboard.py 가 매번 계산하던 값을 미리 계산해 둔다. 단지 하나 조회가 쿼리 12번 → 1번.
load_db.py 가 다시 적재하면 이 마트도 지워지므로, 적재 후에는 꼭 run_all.py(또는 mart_report.py)까지 실행.

| 테이블 | 한 행 | 쓰는 곳 |
| --- | --- | --- |
| mart_report_complex | 단지 | get_by_code, 리포트 머리글, 서울 순위, 서울 중앙값 대비 |
| mart_report_gu | 구 | 구 중앙값 |
| mart_report_similar | 단지 × 순위 | find_similar, 신축 유사단지 |
| mart_report_factor | 단지 × 순위 | explain_factors (서울 평균 단지 대비) |
| mart_report_item | 단지 × 항목 | 항목별 비교 |
| mart_report_monthly | 단지 × 월 | 월별 추이 |
```
```

- `load_db.py`는 매번 테이블을 지우고 다시 만들고, 한 트랜잭션으로 돌아서 중간에 실패하면 이전 상태로 되돌린다. 다시 적재했으면 3·4도 다시 실행.
- DB 없이 분석만 볼 때: `python src/knn.py --no-db`, `python src/regression.py --no-db`

## DB 구조

| 구분 | 테이블 | 채우는 곳 |
| --- | --- | --- |
| 차원 | dim_complex (SCD2), dim_month, dim_fee_item, dim_fee_status | load_db.py |
| 팩트 | fact_fee (단지 × 월 × 항목) | load_db.py (월별 파일이 있을 때) |
| Mart | mart_complex_fee, mart_complex_item | load_db.py |
| Mart | mart_similar | knn.py |
| Mart | mart_factor, mart_model_metric | regression.py |
| 뷰 | v_complex_card, v_similar_item_compare | 02_views.sql |

확인 예시 (psql):
```sql
SELECT * FROM v_complex_card WHERE complex_name LIKE '%목동%';
SELECT * FROM v_similar_item_compare WHERE complex_code = 'A13579106' AND item_name = '경비비';
SELECT * FROM etl_log ORDER BY run_at;
```

## 이전 버전 대비 바뀐 점
1. 단지유형 `"결측"` 문자열을 결측으로 처리 (기존엔 결측끼리 같은 범주로 계산)
2. 임대 단지는 임대끼리 비교 (`--mix-rent`로 끄고 비교 가능)
3. 전 단지 Top-10을 한 번에 계산해 DB에 저장

## 회귀에서 추가한 점
- HC3 견고 표준오차, Breusch-Pagan 이분산 검정, 수치형 VIF, 잔차 그림
- 변수 선택은 `analysis/stepwise_bic.py` (핵심 변수 고정 + 후보 변수 BIC 전진선택) 결과를 사용


## 팀 공유 (공유 DB + 마트 추가)

**구성**: 코드는 GitHub 비공개 저장소, 데이터 파일(data/)은 드라이브, DB는 클라우드 PostgreSQL(Neon 무료) 하나를 같이 쓴다.
`.env`(비밀번호)와 저장소 루트 `data/`는 git에 올리지 않는다 (.gitignore 에 있음).

1. 소유자: Neon 프로젝트 생성 → 연결 문자열을 `.env` 에 `FEE_DB_URL=postgresql+psycopg://...?sslmode=require` 로 넣고
   `python src/run_all.py` (처음 적재는 인터넷 속도에 따라 몇 분)
2. 소유자: `sql/90_team_roles.sql` 의 비밀번호·계정 이름을 바꿔 Neon SQL Editor 에서 한 번 실행
3. 팀원: 받은 계정으로 자기 `.env` 작성 (LLM·FastAPI = fee_reader, 마트 개발 = fee_dev)

**마트 추가 방법**
- `src/marts/_template_mart.py` 를 복사해 `src/marts/mart_<이름>.py` 로 만들고 PR
- 소유자가 `python src/run_all.py --skip-load` 로 공유 DB에 반영 (데이터 재적재 시에도 자동으로 다시 계산됨)
- DB에서 직접 손으로 만든 테이블은 다음 재적재 때 기준이 어긋나므로, 마트는 반드시 코드로 만든다
