# 데이터 출처·파일·DB 스키마

데이터 파일은 저장소에 포함하지 않았습니다. 아래 원자료를 받아 `data/`에 두고 `preprocess/`를 실행하면 같은 파일이 만들어집니다. 열 구성은 `docs/sample/complex_analysis_dataset_sample.csv`(20행)에서 확인할 수 있습니다.

## 1. 원자료 (`data/`)

| 파일 | 출처 | 쓰는 곳 |
|---|---|---|
| `seoul_raw_full.csv` | 공동주택관리정보시스템(K-apt) 서울 단지별 월별 관리비 + 기본정보 | build_analysis_dataset, recompute_complex_y |
| `20261106_단지_기본정보.xlsx`, `20261106_단지_면적정보.xlsx` | K-apt 단지 기본정보·면적정보 | build_analysis_dataset, denom_rule |
| `rent_area_by_complex.csv` | 실거래가 자료의 단지별 전용면적 범위 (팀 집계) | denom_rule (분모 면적 판정) |
| `raw/exclude_codes.txt` | 검증 과정에서 정한 제외 단지 코드 | build_analysis_dataset |
| `한국부동산원_주택공급정보_입주예정물량정보_20260630.csv` | 공공데이터포털 (한국부동산원) | build_newbuild_input |
| `한국부동산원_청약홈_APT 분양정보_20251128.csv`, `..._APT 주택형별 분양정보_20251128.csv` | 공공데이터포털 (청약홈) | build_newbuild_input |
| `서울시 공동주택 아파트 정보.csv` | 서울 열린데이터광장 | build_newbuild_input |
| `인허가_*.csv` | 주택 인허가 자료 (법정동·번지로 주소 매칭) | build_newbuild_input |

## 2. 전처리 결과 = 파이프라인 입력

`preprocess/`가 `data/`에 저장한 파일을 `fee_analysis`가 같은 위치·같은 이름으로 읽습니다 (경로는 `fee_analysis/src/config.py`).

| 파일 (`data/`) | 만드는 스크립트 | DB·분석 용도 |
|---|---|---|
| `complex_analysis_dataset.csv` | build_analysis_dataset → recompute_complex_y | dim_complex, KNN, EDA |
| `complex_analysis_dataset_imputed.csv` | impute_missing → recompute_complex_y | 회귀, 신축 예측 학습 |
| `complex_monthly_dataset_imputed.csv` | build_monthly_dataset | fact_fee |
| `newbuild_complexes.csv` | build_newbuild_input | 신축 예측 대상 28곳 (구조 정보를 K-apt·청약홈에서 확인하고 평형 비율이 있는 단지) |
| `fee_monthly_flagged.csv` | build_analysis_dataset | 중간 파일 (월별 원자료 + 품질 표시) |

## 3. 주요 전처리 기준

- 대상 기간: 최근 12개월 2025.08 ~ 2026.07, 단지별 대표값은 월별 ㎡당 값의 중앙값
- 종속변수: ㎡당 공용관리비 = 공용관리비 ÷ 분모 면적 (분모는 `denom_rule.py`의 규칙으로 관리비부과면적·주거전용면적 중 선택)
- 품질 표시: 0원·미보고 월, 일반관리비 7개 항목이 모두 0인 월(미보고로 처리), 이상치 월을 표시하고 대표값 계산에서 제외
- 분석 사용(use_flag=1): 품질 검증을 통과한 2,798개 단지. 제외 387개 단지와 신축 28곳은 dim_complex에 남기되 분석에서 뺌
- 결측 대체: 수치형 독립변수만 대체 (`impute_missing.py`)

## 4. DB 스키마 (PostgreSQL, `fee_analysis/sql/01_schema.sql`)

스타스키마
- `fact_fee`: 단지 × 월 × 관리비 항목 금액 (약 189만 행)
- `dim_complex`: 단지 속성 (세대수, 면적, 건축연령, 단지유형, 분석 사용 여부 등)
- `dim_month`, `dim_fee_item`, `dim_fee_status`(품질 표시 조합)

분석 결과 마트
- `mart_complex_fee`, `mart_complex_item`: 단지별·항목별 12개월 대표값
- `mart_similar`: 유사단지 Top-10
- `mart_factor`: 회귀 계수
- `mart_prediction`, `mart_model_metric`: 신축 예측값과 모델 성능

화면·챗봇 조회용 마트 (`fee_analysis/src/marts/mart_report.py`)
- `mart_report_complex`, `mart_report_gu`, `mart_report_similar`, `mart_report_factor`, `mart_report_item`, `mart_report_monthly`

## 5. 이용 조건

- K-apt, 공공데이터포털, 서울 열린데이터광장 자료는 공공누리 조건에 따라 출처를 밝히고 사용했습니다.
- 관리비는 단지가 직접 입력한 값이라 오입력·미보고가 있을 수 있으며, 결과는 참고용입니다.
