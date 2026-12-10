"""공통 설정: 경로, 변수 목록, 기준값. 숫자는 여기서만 바꾼다."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT.parent / "data"   # 저장소 루트 data/ = preprocess/ 결과가 저장되는 곳
OUT = ROOT / "outputs"
SQL = ROOT / "sql"
# PostgreSQL 접속 정보 (비밀번호가 있으니 코드에 쓰지 않는다)
#   방법 1) fee_analysis/.env 파일에 한 줄:  FEE_DB_URL=postgresql+psycopg://postgres:비밀번호@localhost:5432/fee
#   방법 2) 환경변수 FEE_DB_URL
def _read_env_file() -> dict:
    f = ROOT / ".env"
    if not f.exists():
        return {}
    pairs = (l.split("=", 1) for l in f.read_text(encoding="utf-8").splitlines()
             if "=" in l and not l.strip().startswith("#"))
    return {k.strip(): v.strip().strip('"').strip("'") for k, v in pairs}

DB_URL = os.environ.get("FEE_DB_URL") or _read_env_file().get("FEE_DB_URL")
if not DB_URL:
    raise SystemExit("DB 주소가 없어요. fee_analysis/.env 파일에 FEE_DB_URL=... 한 줄을 넣어 주세요 (.env.example 참고).")

# ── preprocess/ 결과 파일 (이름을 바꾸지 않고 그대로 읽는다) ──────
RAW_FILE = DATA / "complex_analysis_dataset.csv"              # 결측 대체 전 (DB·KNN·EDA)
IMPUTED_FILE = DATA / "complex_analysis_dataset_imputed.csv"     # 결측 대체본 (회귀)
MONTHLY_FILE = DATA / "complex_monthly_dataset_imputed.csv"   # 단지×월 (항목은 열) + 상태 표시 → fact_fee

NEWBUILD_FILE = DATA / "newbuild_complexes.csv"              # 신축 단지 목록 (청약홈·K-apt, 관리비 이력 없음)
NEWBUILD_CODE_PREFIX = "N"                                     # K-apt 코드 없는 신축의 임시 코드 (N0001 ...)

# 월별 파일 컬럼 이름
M_MONTH = "발생년월"
M_STATUS, M_OUTLIER, M_NEGATIVE, M_RECENT = "status", "is_outlier", "has_negative", "in_recent12"

ID, NAME, GU = "단지코드", "단지명", "시군구"
Y = "공용관리비_전용당_median"
USE = "분석사용"

ITEMS = ["인건비", "제사무비", "제세공과금", "피복비", "교육훈련비", "차량유지비",
         "그밖의부대비용", "청소비", "경비비", "소독비", "승강기유지비",
         "지능형네트워크유지비", "수선비", "시설유지비", "안전점검비",
         "재해예방비", "위탁관리수수료"]
ITEM_GROUP = {"인건비": "일반관리비", "제사무비": "일반관리비", "제세공과금": "일반관리비",
              "피복비": "일반관리비", "교육훈련비": "일반관리비", "차량유지비": "일반관리비",
              "그밖의부대비용": "일반관리비"}           # 나머지는 항목 자체가 대분류
STAFF_ITEMS = {"인건비", "청소비", "경비비"}

# ── 전처리 규칙 기준값 (EDA에서 실제 분포를 확인) ─────────────
MISMATCH_TOL = 0.05          # 신고 합계와 항목합 차이 5% 초과 → 불일치
OUTLIER_MULT = 3.0           # 단지 중앙값의 3배 초과 / 1/3 미만 → 이상치
MIN_MONTHS = 10              # 최근 12개월 중 정상 달 10개 이상
AREA_RATIO = (1.0, 2.0)      # 부과면적 / 전용면적
AREA_PER_HH = (10, 300)      # 세대당 전용면적 ㎡

# ── 유사단지 KNN ───────────────────────────────────────────
KNN_NUM = ["세대당_평균전용면적", "세대수", "건축연령", "전용60이하세대수_비율", "승강기_100세대당"]
KNN_CAT = ["단지유형"]
KNN_LOG = ["세대수"]
KNN_TRIM = 0.01
KNN_K = 10
NA_STRINGS = ["결측"]        # 문자열 '결측'도 결측으로 처리
RENT_COL, RENT_VALUE = "분양형태", "임대"   # 임대는 임대끼리 비교

# ── 결정요인 회귀 (최종 13개) ───────────────────────────────
REG_NUM = ["세대당_평균전용면적", "경비인원_100세대당", "전용60초과85이하세대수_비율",
           "청소인원_100세대당", "건축연령"]
REG_LOG1P = ["관리인원_100세대당", "동수", "전용85초과135이하세대수_비율", "지하철역_도보분"]
REG_CAT = ["단지유형", "시군구", "복도유형", "난방방식"]
CV_FOLDS, CV_REPEATS, SEED = 5, 10, 42

# ── 신축 예측 (입주 전에도 알 수 있는 변수만) ───────────────
# DB dim_complex 컬럼 이름 기준
PRED_NUM = ["households", "avg_priv_area", "ratio_le60", "ratio_60_85", "ratio_85_135", "building_age"]
PRED_CAT = ["complex_type", "gu"]
PRED_LABEL = {"households": "세대수", "avg_priv_area": "세대당 평균전용", "ratio_le60": "60㎡이하 비율",
              "ratio_60_85": "60~85㎡ 비율", "ratio_85_135": "85~135㎡ 비율", "building_age": "건축연령",
              "complex_type": "단지유형", "gu": "시군구"}
PRED_YOUNG = 5          # 신축 대용 검증 집단: 건축 5년 이내
PRED_INTERVAL = (0.10, 0.90)   # 예측 범위: 검증 오차 분포의 10~90%
PERIOD = "202508-202607"     # 대표값 기준 기간


def setup_korean_font():
    """설치된 한글 폰트 중 첫 번째 사용 (Windows 맑은 고딕 → Mac → Linux 순)"""
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    have = {f.name for f in font_manager.fontManager.ttflist}
    for name in ["Malgun Gothic", "AppleGothic", "NanumGothic", "Noto Sans CJK KR", "Noto Sans CJK JP"]:
        if name in have:
            plt.rcParams["font.family"] = name
            break
    plt.rcParams["axes.unicode_minus"] = False
