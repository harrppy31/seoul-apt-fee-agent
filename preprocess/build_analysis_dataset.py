"""seoul_raw_full.csv(관리비+기본상세 원본) -> 분석용 단지당 1행 데이터셋

규칙 출처: 팀 합의안(A1~A10, B1~B6, C, D) + 기존 파이프라인 비교 결과
- A1(컬럼명 영어 통일) 대신 컬럼명은 전부 한국어로 통일하기로 확정함(팀 합의)
- 결측치/이상치는 지우지 않고 플래그만 남김
- 31개 단지(exclude_codes)는 데이터 신뢰 불가로 영구 제외 (재수집 취소, 11/6 벌크파일에도 없음 확인)
- disposalType(소독방법)처럼 쉼표구분 다중선택 필드는 키워드별로 따로 파싱
- 범주형: 결측은 "결측" 카테고리로 항상 유지(②, 2% 희귀범주 병합에서 제외), 그 외 2% 미만 희귀 카테고리는
  "기타"로 묶은 뒤 원-핫 인코딩
- 세대수/최고층수는 중복 측정 컬럼끼리 교차검증(다수결/건축물대장 우선)으로 확정 (B2~B4 대체)
- 전용면적합(y의 분모)은 관계식(부과면적비율 1.0~2.0, 세대당면적 10~300㎡) 검증 실패 시 분석 제외 (①)
"""
import re
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent.parent  # preprocess/ 상위 = 저장소 루트 (누구 컴퓨터든 동작)
RAW_FULL = BASE / "data" / "seoul_raw_full.csv"
OUT_PANEL = BASE / "data" / "fee_monthly_flagged.csv"
OUT_COMPLEX = BASE / "data" / "complex_analysis_dataset.csv"
EXCLUDE_CODES_FILE = BASE / "data" / "raw" / "exclude_codes.txt"  # B6: 제외 목록(한 줄에 코드 하나)
# 2026-11-06 K-apt 보충 자료: 상세정보 없는 신규단지 채우기 + 전용면적합계/인원 교차검증용
BASIC_INFO_FILE = BASE / "data" / "20261106_단지_기본정보.xlsx"
AREA_INFO_FILE = BASE / "data" / "20261106_단지_면적정보.xlsx"


def load_exclude_codes():
    if not EXCLUDE_CODES_FILE.exists():
        raise FileNotFoundError(f"B6 제외목록 파일이 없음: {EXCLUDE_CODES_FILE}")
    codes = {line.strip() for line in EXCLUDE_CODES_FILE.read_text(encoding="utf-8").splitlines() if line.strip()}
    return codes


EXCLUDE_31 = load_exclude_codes()

ITEM_COLS = ["인건비", "제사무비", "제세공과금", "피복비", "교육훈련비", "차량유지비", "그밖의부대비용",
             "청소비", "경비비", "소독비", "승강기유지비", "지능형네트워크유지비",
             "수선비", "시설유지비", "안전점검비", "재해예방비", "위탁관리수수료"]

# 일반관리비(합계) = 아래 7항목 합. 다른 항목(청소비 등)은 정상 보고돼도 이 7항목만 0원으로 찍히는
# 경우가 있음(예: 정은스카이빌) - all_zero(전체 17항목 미보고)는 못 잡아서 별도 플래그로 분리.
GENERAL_ITEMS = ["인건비", "제사무비", "제세공과금", "피복비", "교육훈련비", "차량유지비", "그밖의부대비용"]

RECENT12_START, RECENT12_END = "202508", "202607"
AGE_REF_DATE = pd.Timestamp("2026-07-01")
MISMATCH_TOL = 0.05
MISMATCH_ABS_TOL = 2  # A7: 절대차이가 이 금액(원) 이내면 반올림 오차로 보고 mismatch 아님

CROSS_CHECK_TOL = 0.02  # 세대수/최고층수 교차검증 시 "일치"로 보는 상대오차
AREA_RATIO_RANGE = (1.0, 2.0)  # 관리비부과면적 ÷ 전용면적합 정상범위
PER_HOUSEHOLD_AREA_RANGE = (10, 300)  # 세대당 전용면적(㎡) 정상범위. 하한 10: 14~15㎡ 원룸형 단지가 실제로 존재함

WELFARE_KEYWORDS = ["관리사무소", "어린이놀이터", "노인정", "자전거보관소", "주민공동시설",
                    "휴게시설", "보육시설", "커뮤니티공간", "문고", "유치원"]
CONVENIENT_KEYWORDS = ["병원", "관공서", "공원", "대형상가", "백화점"]
EDU_KEYWORDS = ["초등학교", "중학교", "고등학교", "대학교"]
DISINFECT_KEYWORDS = ["도포식", "분무식", "기구설치식", "기구부착식", "독이식"]  # disposalType: 쉼표구분 다중선택 필드 (소독 방법, 음식물처리 아님!)
RARE_CATEGORY_THRESHOLD = 0.02  # 전체의 2% 미만인 범주는 "기타"로 묶음

# API 필드명 -> 한국어 컬럼명
RENAME_MAP = {
    "kaptName": "단지명", "kaptAddr": "주소", "codeSaleNm": "분양형태", "codeHeatNm": "난방방식", "codeAptNm": "단지유형",
    "kaptTarea": "연면적", "kaptDongCnt": "동수", "hoCnt": "호수", "kaptdaCnt": "세대수_원본",
    "codeHallNm": "복도유형", "kaptUsedate": "사용승인일", "kaptMarea": "관리비부과면적",
    "kaptMparea60": "전용60이하세대수", "kaptMparea85": "전용60초과85이하세대수",
    "kaptMparea135": "전용85초과135이하세대수", "kaptMparea136": "전용136이상세대수",
    "privArea": "전용면적합계", "kaptTopFloor": "최고층수_원본", "ktownFlrNo": "동읍면최고층수",
    "kaptBaseFloor": "지하층수", "codeMgr": "관리방식", "codeSec": "경비관리형태",
    "codeClean": "청소관리형태", "codeGarbage": "생활폐기물처리방법", "codeDisinf": "소독관리형태",
    "disposalType": "소독방법", "codeStr": "건물구조", "kaptdEcapa": "수전용량",
    "codeEcon": "세대전기계약방식", "codeEmgr": "전기안전관리자선임방식", "codeFalarm": "화재수신반방식",
    "codeWsupply": "급수방식", "codeElev": "승강기관리형태", "codeNet": "정보통신망등급",
    "kaptdCccnt": "CCTV대수", "kaptdScnt": "경비인원수", "kaptdClcnt": "청소인원수",
    "kaptMgrCnt": "관리인원수", "kaptdEcnt": "승강기대수", "welfareFacility": "복리시설_원본",
    "kaptdWtimebus": "버스도보시간_원본", "kaptdWtimesub": "지하철도보시간_원본",
    "convenientFacility": "편의시설_원본", "educationFacility": "교육시설_원본", "subwayStation": "지하철역명_원본",
    "groundElChargerCnt": "지상전기차충전기수", "undergroundElChargerCnt": "지하전기차충전기수",
    "kaptdPcnt": "지상주차대수", "kaptdPcntu": "지하주차대수",
}


def to_num(s):
    return pd.to_numeric(s.astype(str).str.replace(",", "", regex=False), errors="coerce")


def load_basic_info_seoul():
    """2026-11-06 단지_기본정보 벌크파일(전국) -> 서울만, 단지코드 인덱스."""
    df = pd.read_excel(BASIC_INFO_FILE, sheet_name=0, header=1)
    df = df[df["시도"] == "서울특별시"].drop_duplicates("단지코드").set_index("단지코드")
    return df


def load_area_info_seoul():
    """2026-11-06 단지_면적정보 벌크파일(전국, 전용면적 타입별로 여러 행) -> 서울만, 단지코드당
    전용면적합계(주거전용면적(단지합계), 타입별로 전부 같은 값) 1행으로 집계."""
    df = pd.read_excel(AREA_INFO_FILE, sheet_name=0, header=1)
    df = df[df["시도"] == "서울특별시"]
    return df.drop_duplicates("단지코드").set_index("단지코드")["주거전용면적(단지합계)"]


def resolve_by_agreement(named_values, tol=CROSS_CHECK_TOL):
    """여러 컬럼이 같은 값을 다르게 센 경우, 서로 ±tol 이내로 맞는 값들의 다수결로 확정.
    반환: (확정값, 상태표시)"""
    vals = [(n, v) for n, v in named_values if pd.notna(v)]
    if len(vals) == 0:
        return np.nan, "값없음"
    if len(vals) == 1:
        return vals[0][1], "단일값"

    n = len(vals)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for i in range(n):
        for j in range(i + 1, n):
            vi, vj = vals[i][1], vals[j][1]
            base = max(abs(vi), abs(vj), 1e-9)
            if abs(vi - vj) / base <= tol:
                union(i, j)

    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    best = max(groups.values(), key=len)
    best_val = sum(vals[i][1] for i in best) / len(best)

    if len(best) == n:
        return best_val, "일치"
    elif len(best) >= 2:
        return best_val, "다수결"
    else:
        # 다수결이 안 되면(다 서로 다름) 평균값을 쓰고 표시만 남김.
        # 후보 2개일 땐 정렬 후 가운데index를 뽑으면 그냥 "둘 중 큰 값"이 되는 버그가 있어서 평균으로 바꿈.
        avg = sum(v for _, v in vals) / len(vals)
        return avg, "불일치_확인필요"


def resolve_floor(orig, alt, tol=CROSS_CHECK_TOL):
    """최고층수_원본(kaptTopFloor) vs 동읍면최고층수(ktownFlrNo) 교차검증.
    한쪽이 1층 이하(비정상)면 다른 쪽을 쓰고, 둘다 정상인데 다르면 동읍면(건축물대장) 값을 쓴다."""
    if pd.isna(orig) and pd.isna(alt):
        return np.nan, "값없음"
    if pd.isna(orig):
        return alt, "원본없음_대체사용"
    if pd.isna(alt):
        return orig, "대체없음_원본사용"
    if orig <= 1:
        return alt, "원본1층이하_대체사용"
    if alt <= 1:
        return orig, "대체1층이하_원본사용"
    base = max(abs(orig), abs(alt), 1e-9)
    if abs(orig - alt) / base <= tol:
        return orig, "일치"
    return alt, "불일치_건축물대장값사용"


def resolve_exclusive_area(existing, supplement, total_area, tol=CROSS_CHECK_TOL):
    """전용면적합계: privArea(기존) vs 단지_면적정보(공식 면적 자료) 교차검증.
    전용면적은 논리적으로 연면적(kaptTarea)을 넘을 수 없음(전용면적 ⊆ 연면적) - 이건 예외 없는
    물리적 제약이라, 불일치 시 이 기준(비율>1.0=불가능)만 명확하게 적용하고 그 외 애매한 경우는
    평균을 유지함. (주의: 전체 데이터의 전용/연면적 비율 중앙값은 0.57, 95%ile 0.80 - "그럴듯한 범위"를
    임의로 잡으면 오히려 정상범위인 쪽을 틀렸다고 잘못 판단할 수 있어서 이 기준은 쓰지 않음)"""
    base = resolve_by_agreement([("기존", existing), ("면적정보", supplement)], tol=tol)
    if base[1] != "불일치_확인필요" or pd.isna(total_area) or total_area <= 0:
        return base

    def impossible(v):
        return pd.isna(v) or v <= 0 or v / total_area > 1.0

    bad_existing, bad_supp = impossible(existing), impossible(supplement)
    if bad_existing and not bad_supp:
        return supplement, "불일치_연면적초과로면적정보채택"
    if bad_supp and not bad_existing:
        return existing, "불일치_연면적초과로기존채택"
    return base


def parse_walktime(s):
    if pd.isna(s):
        return np.nan
    s = str(s)
    if "초과" in s:
        m = re.search(r"(\d+)", s)
        return float(m.group(1)) + 5 if m else np.nan
    if "~" in s:
        nums = [float(x) for x in re.findall(r"\d+", s)]
        return sum(nums) / len(nums) if nums else np.nan
    m = re.search(r"(\d+)", s)
    return float(m.group(1)) if m else np.nan


def main():
    df = pd.read_csv(RAW_FULL, dtype=str, low_memory=False, encoding="utf-8-sig")
    print("raw_full:", df.shape)

    for c in ITEM_COLS + ["공용관리비(합계)", "일반관리비(합계)", "수선유지비(합계)"]:
        df[c] = to_num(df[c])

    # ---------- A. 관리비 패널 플래그 ----------
    dup_mask = df.duplicated(subset=["kaptCode", "발생년월(YYYYMM)"], keep=False)
    print("A2 중복 (단지,월):", dup_mask.sum())
    if dup_mask.sum() > 0:
        raise ValueError(f"A2 규칙 위반: 같은 (단지,월) 중복 {dup_mask.sum()}건 발견 - 원본 데이터 확인 필요, 실행 중단")

    df["항목합"] = df[ITEM_COLS].sum(axis=1, skipna=True)
    reported = df["공용관리비(합계)"]
    diff_abs = (df["항목합"] - reported).abs()
    with np.errstate(divide="ignore", invalid="ignore"):
        diff_ratio = diff_abs / reported.replace(0, np.nan)
    # A7: 절대차이가 MISMATCH_ABS_TOL(원) 이내면 반올림 오차로 보고 정상(ok) 처리
    df["is_mismatch"] = ((diff_ratio > MISMATCH_TOL) & (diff_abs > MISMATCH_ABS_TOL)).fillna(False)
    print("A6 mismatch(>5%, A7 반올림오차 제외):", df["is_mismatch"].sum())

    df["all_zero"] = (df[ITEM_COLS].fillna(0) == 0).all(axis=1)
    print("A5 all_zero(미신고):", df["all_zero"].sum())

    # A5b: 전체는 아니지만 일반관리비(7항목) 합만 0원인 달 - 이것도 미보고로 취급
    df["general_zero"] = (df[GENERAL_ITEMS].fillna(0) == 0).all(axis=1) & (~df["all_zero"])
    print("A5b general_zero(일반관리비만 미보고):", df["general_zero"].sum())

    df["has_negative"] = (df[ITEM_COLS] < 0).any(axis=1)
    print("A8 has_negative:", df["has_negative"].sum())

    df["status"] = np.where(df["all_zero"] | df["general_zero"], "not_reported",
                             np.where(df["is_mismatch"], "mismatch", "ok"))

    # A9: 단지 자기 전체기간 median 대비 3배/1/3 벗어나면 이상치
    valid_for_median = df[df["status"] == "ok"]
    med_by_code = valid_for_median.groupby("kaptCode")["항목합"].median()
    df["_med"] = df["kaptCode"].map(med_by_code)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = df["항목합"] / df["_med"].replace(0, np.nan)
    df["is_outlier"] = ((ratio > 3) | (ratio < 1 / 3)).fillna(False) & (df["status"] == "ok")
    print("A9 is_outlier:", df["is_outlier"].sum())
    df.drop(columns=["_med"], inplace=True)

    df["in_recent12"] = df["발생년월(YYYYMM)"].between(RECENT12_START, RECENT12_END)

    panel_bool_cols = df.select_dtypes(include="bool").columns
    df[panel_bool_cols] = df[panel_bool_cols].astype(int)

    df.to_csv(OUT_PANEL, index=False, encoding="utf-8-sig")
    print("saved panel:", OUT_PANEL, df.shape)

    # ---------- Y값 계산 (단지당 1행, 최근 12개월만) ----------
    use_rows = df[(df["status"] == "ok") & (~df["is_outlier"]) & (df["in_recent12"])].copy()
    use_rows["per_area"] = use_rows["항목합"] / to_num(use_rows["privArea"])
    for c in ITEM_COLS:
        use_rows[f"{c}_per_area"] = use_rows[c] / to_num(use_rows["privArea"])

    agg = use_rows.groupby("kaptCode").agg(
        공용관리비_전용당_median=("per_area", "median"),
        공용관리비_전용당_p25=("per_area", lambda s: s.quantile(0.25)),
        공용관리비_전용당_p75=("per_area", lambda s: s.quantile(0.75)),
        대표값_개월수=("per_area", "count"),
    )
    for c in ITEM_COLS:
        agg[f"{c}_전용당_median"] = use_rows.groupby("kaptCode")[f"{c}_per_area"].median()

    print("D 최근12개월 10개월 미만:", (agg["대표값_개월수"] < 10).sum())

    # ---------- B. 단지 정보 (1행) ----------
    info_cols = ["kaptCode", "kaptName", "kaptAddr", "codeSaleNm", "codeHeatNm", "codeAptNm", "kaptTarea",
                 "kaptDongCnt", "hoCnt", "kaptdaCnt", "codeHallNm", "kaptUsedate", "kaptMarea",
                 "kaptMparea60", "kaptMparea85", "kaptMparea135", "kaptMparea136", "privArea",
                 "kaptTopFloor", "ktownFlrNo", "kaptBaseFloor", "codeMgr", "codeSec", "codeClean",
                 "codeGarbage", "codeDisinf", "disposalType", "codeStr", "kaptdEcapa", "codeEcon",
                 "codeEmgr", "codeFalarm", "codeWsupply", "codeElev", "codeNet", "kaptdCccnt",
                 "kaptdScnt", "kaptdClcnt", "kaptMgrCnt", "kaptdEcnt", "welfareFacility", "kaptdWtimebus",
                 "kaptdWtimesub", "subwayStation", "convenientFacility", "educationFacility",
                 "groundElChargerCnt", "undergroundElChargerCnt", "kaptdPcnt", "kaptdPcntu",
                 "시도", "시군구", "읍면", "동리"]
    info = df.drop_duplicates("kaptCode")[info_cols].set_index("kaptCode")
    info = info.rename(columns=RENAME_MAP)

    num_cols = ["연면적", "동수", "호수", "세대수_원본", "관리비부과면적", "전용60이하세대수",
                "전용60초과85이하세대수", "전용85초과135이하세대수", "전용136이상세대수", "전용면적합계",
                "최고층수_원본", "동읍면최고층수", "지하층수", "수전용량", "CCTV대수", "경비인원수",
                "청소인원수", "관리인원수", "승강기대수", "지상전기차충전기수", "지하전기차충전기수",
                "지상주차대수", "지하주차대수"]
    for c in num_cols:
        info[c] = to_num(info[c])

    # 2026-11-06 보충자료 반영
    # (1) 상세정보가 전혀 없는 단지(신규 포함) -> 단지_기본정보로 채움 (기존 값은 안 건드림)
    basic_supp = load_basic_info_seoul()
    no_detail = info["동수"].isna()
    FILL_FROM_BASIC = {
        "단지명": "단지명", "분양형태": "분양형태",
        "동수": "동수", "세대수_원본": "세대수", "관리방식": "관리방식", "난방방식": "난방방식",
        "복도유형": "복도유형", "건물구조": "건물구조", "최고층수_원본": "최고층수",
        "동읍면최고층수": "최고층수(건축물대장상)", "지하층수": "지하층수",
    }
    for dst, src in FILL_FROM_BASIC.items():
        fill_vals = basic_supp[src].reindex(info.index)
        info.loc[no_detail, dst] = info.loc[no_detail, dst].where(info.loc[no_detail, dst].notna(), fill_vals[no_detail])
    print("단지_기본정보로 상세정보 채운 단지 수:", no_detail.sum())

    # (2) 인원 3종 교차검증: kaptMgrCnt 등(기존) vs 단지_기본정보의 인원(다른 출처) 다수결로 확정
    STAFF_CROSS = {"관리인원수": "일반관리-인원", "경비인원수": "경비관리-인원", "청소인원수": "청소관리-인원"}
    for dst, src in STAFF_CROSS.items():
        other = basic_supp[src].reindex(info.index)
        cand = pd.DataFrame({"기존": info[dst], "기본정보": other})
        resolved = cand.apply(lambda row: resolve_by_agreement(list(row.items())), axis=1, result_type="expand")
        info[dst] = resolved[0]
        info[f"{dst}_검증상태"] = resolved[1]
        print(f"인원 교차검증({dst}):", resolved[1].value_counts().to_dict())

    # (3) 전용면적합계 교차검증: privArea 합계(기존) vs 단지_면적정보의 주거전용면적(단지합계).
    # 단순 다수결(평균)만으로는 면적정보가 절반만 집계된 사례를 못 잡아서, 연면적 대비 비율로 추가 검증.
    area_supp = load_area_info_seoul().reindex(info.index)
    area_cand = pd.DataFrame({"기존": info["전용면적합계"], "면적정보": area_supp, "연면적": info["연면적"]})
    area_resolved = area_cand.apply(
        lambda row: resolve_exclusive_area(row["기존"], row["면적정보"], row["연면적"]), axis=1, result_type="expand"
    )
    info["전용면적합계"] = area_resolved[0]
    info["전용면적합계_검증상태"] = area_resolved[1]
    print("전용면적합계 교차검증:", area_resolved[1].value_counts().to_dict())

    # B2(교차검증으로 대체): 세대수_원본/호수/평형별세대수합 중 ±2% 일치하는 다수결로 확정.
    # 기존 "세대수=0->호수대체" 규칙은 세대수가 0이 아니면서 틀린 경우(예: 세대수는 작은데 호수·평형합은 큰 경우)를
    # 못 잡아서 교차검증으로 바꿈 - 어느 컬럼이 틀렸는지는 데이터가 다수결로 알려줌.
    area_sum = info[["전용60이하세대수", "전용60초과85이하세대수", "전용85초과135이하세대수", "전용136이상세대수"]].sum(axis=1, skipna=True)
    household_candidates = pd.DataFrame({
        # 0은 "0세대"가 아니라 미입력을 뜻하는 코드라서(원래 B2 규칙 취지) 결측으로 바꿔야 함.
        # 안 그러면 0 vs 진짜값이 "불일치"로 잘못 잡힘.
        "원본": info["세대수_원본"].replace(0, np.nan),
        "호수": info["호수"].replace(0, np.nan),
        "평형합": area_sum.replace(0, np.nan),
    })
    resolved_hh = household_candidates.apply(
        lambda row: resolve_by_agreement(list(row.items())), axis=1, result_type="expand"
    )
    info["세대수"] = resolved_hh[0]
    info["세대수_검증상태"] = resolved_hh[1]
    print("B2/B3 세대수 교차검증:", info["세대수_검증상태"].value_counts().to_dict())

    # B4(교차검증으로 대체): 최고층수_원본 vs 동읍면최고층수(건축물대장). 한쪽이 1층 이하면 다른 쪽 사용,
    # 둘다 정상인데 다르면 건축물대장(동읍면) 값 사용 + 표시. 기존엔 "=0"일 때만 대체해서 1층처럼
    # 비정상이지만 0이 아닌 값을 못 잡았음.
    floor_resolved = info.apply(
        lambda row: resolve_floor(row["최고층수_원본"], row["동읍면최고층수"]), axis=1, result_type="expand"
    )
    info["최고층수"] = floor_resolved[0]
    info["최고층수_검증상태"] = floor_resolved[1]
    print("B4 최고층수 교차검증:", info["최고층수_검증상태"].value_counts().to_dict())

    # B5: 면적 <=0 -> 결측
    info["연면적"] = info["연면적"].where(info["연면적"] > 0)
    info["전용면적합계"] = info["전용면적합계"].where(info["전용면적합계"] > 0)

    # 연면적/세대수 비율이 비정상적으로 큰 건 (세대수는 이제 교차검증으로 확정됐으니) 연면적 자체의
    # 입력 오류로 보고 결측 처리 (정상범위 세대당 20~250㎡대, 1000㎡ 넘으면 이상치)
    area_per_household = info["연면적"] / info["세대수"]
    area_outlier = area_per_household > 1000
    print("연면적 세대당 비율 이상치(결측 처리):", area_outlier.sum())
    info.loc[area_outlier, "연면적"] = np.nan

    # 도보시간 숫자 변환
    info["버스정류장_도보분"] = info["버스도보시간_원본"].apply(parse_walktime)
    info["지하철역_도보분"] = info["지하철도보시간_원본"].apply(parse_walktime)

    # 더미 19개 + 음식물처리 5개
    for kw in WELFARE_KEYWORDS:
        info[f"복리시설_{kw}"] = info["복리시설_원본"].fillna("").str.contains(kw).astype(int)
    for kw in CONVENIENT_KEYWORDS:
        info[f"편의시설_{kw}"] = info["편의시설_원본"].fillna("").str.contains(kw).astype(int)
    for kw in EDU_KEYWORDS:
        info[f"교육시설_{kw}"] = info["교육시설_원본"].fillna("").str.contains(kw).astype(int)
    for kw in DISINFECT_KEYWORDS:
        info[f"소독방법_{kw}"] = info["소독방법"].fillna("").str.contains(kw).astype(int)

    # 파생변수 6개
    ref_days = (AGE_REF_DATE - pd.to_datetime(info["사용승인일"], format="%Y%m%d", errors="coerce")).dt.days
    info["건축연령"] = (ref_days / 365.25).clip(lower=0)

    area_sum = info[["전용60이하세대수", "전용60초과85이하세대수", "전용85초과135이하세대수", "전용136이상세대수"]].sum(axis=1, skipna=True)
    for c in ["전용60이하세대수", "전용60초과85이하세대수", "전용85초과135이하세대수", "전용136이상세대수"]:
        info[f"{c}_비율"] = info[c] / area_sum.replace(0, np.nan)

    # 승강기대수=0인데 승강기유지비를 내고 있으면(=승강기가 있다는 증거) 미입력으로 보고 결측 처리
    # (팀원 피드백: 6층 이상 단지 중 승강기대수=0인 97개 중 89개가 승강기유지비를 납부 중이었음)
    elev_fee_paid = df.groupby("kaptCode")["승강기유지비"].max() > 0
    elev_missing = (info["승강기대수"] == 0) & (info["최고층수"] >= 6) & info.index.map(elev_fee_paid).fillna(False)
    print("승강기대수=0 이지만 승강기유지비 납부(결측 처리):", elev_missing.sum())
    info.loc[elev_missing, "승강기대수"] = np.nan

    info["세대당_평균전용면적"] = info["전용면적합계"] / info["세대수"]
    info["관리인원_100세대당"] = info["관리인원수"] / info["세대수"] * 100
    info["경비인원_100세대당"] = info["경비인원수"] / info["세대수"] * 100
    info["청소인원_100세대당"] = info["청소인원수"] / info["세대수"] * 100
    info["승강기_100세대당"] = info["승강기대수"] / info["세대수"] * 100
    # 실제 주차대수(kaptdPcnt/kaptdPcntu)를 써야 하는데 전기차충전기수를 쓰고 있던 버그 수정
    # 지상/지하 둘 다 결측이면 "주차장 0대"가 아니라 "미입력"이므로 결과도 결측으로 남김 (팀원 피드백)
    parking_both_na = info["지상주차대수"].isna() & info["지하주차대수"].isna()
    parking_sum = info["지상주차대수"].fillna(0) + info["지하주차대수"].fillna(0)
    info["주차대수_100세대당"] = (parking_sum / info["세대수"] * 100).where(~parking_both_na)
    print("주차대수 지상/지하 둘다 결측(100세대당도 결측 처리):", parking_both_na.sum())

    ev_both_na = info["지상전기차충전기수"].isna() & info["지하전기차충전기수"].isna()
    ev_sum = info["지상전기차충전기수"].fillna(0) + info["지하전기차충전기수"].fillna(0)
    info["전기차충전기_100세대당"] = (ev_sum / info["세대수"] * 100).where(~ev_both_na)
    info["부과면적_전용비율_확인용"] = info["관리비부과면적"] / info["전용면적합계"]

    # ①: y의 분모(전용면적합)엔 교차검증용 중복 컬럼이 없어서, 관계식 2개로 검증.
    # - 관리비부과면적÷전용면적합이 1.0~2.0 벗어나면 전용면적합이 의심스러움
    # - 세대당 전용면적(전용면적합÷세대수)이 10~300㎡ 벗어나면 의심스러움
    # 위반 시 y 계산에 영향주므로 분석 제외 (ratio>2인 150개 단지의 y median이 정상 단지의 1.7배로 확인됨)
    area_ratio_bad = (info["부과면적_전용비율_확인용"] < AREA_RATIO_RANGE[0]) | (info["부과면적_전용비율_확인용"] > AREA_RATIO_RANGE[1])
    per_hh_area_bad = (info["세대당_평균전용면적"] < PER_HOUSEHOLD_AREA_RANGE[0]) | (info["세대당_평균전용면적"] > PER_HOUSEHOLD_AREA_RANGE[1])
    area_suspect = (area_ratio_bad | per_hh_area_bad).fillna(False)
    print("① 전용면적합 검증실패(분석 제외):", area_suspect.sum())

    # ---------- D. 제외 사유 ----------
    info["제외사유"] = ""
    info.loc[info.index.isin(EXCLUDE_31), "제외사유"] += "31개단지_데이터신뢰불가;"
    no_basis = info["연면적"].isna() & info["전용면적합계"].isna() & info["세대수"].isna()
    info.loc[no_basis, "제외사유"] += "단지정보없음;"
    info.loc[info["전용면적합계"].isna() & ~no_basis, "제외사유"] += "면적없음;"
    info.loc[info["세대수"].isna() & ~no_basis, "제외사유"] += "세대수없음;"
    info.loc[area_suspect, "제외사유"] += "전용면적합_검증실패;"

    # 범주형(17개, disposalType/소독방법 제외 - 위에서 키워드로 따로 처리함) 원-핫 인코딩
    # 단지유형(codeAptNm), 시군구(자치구 25개)도 회귀모델용으로 추가
    cat_cols_kr = ["분양형태", "난방방식", "단지유형", "복도유형", "관리방식", "경비관리형태", "청소관리형태",
                   "생활폐기물처리방법", "소독관리형태", "건물구조", "세대전기계약방식",
                   "전기안전관리자선임방식", "화재수신반방식", "급수방식", "승강기관리형태", "정보통신망등급",
                   "시군구"]

    # "자치관리(직영)"->"자치관리", "위탁관리(직영+위탁)"->"위탁관리"로 통합 (관리방식/경비/청소/소독/승강기관리형태 공통)
    # 위탁관리(직영+위탁)은 혼합형 라벨이지만 실제 관리비 평균이 위탁관리와 통계적으로 다르지 않음(t검정 p=0.40, n=77)
    SELF_MGMT_MERGE_COLS = ["관리방식", "경비관리형태", "청소관리형태", "소독관리형태", "승강기관리형태"]
    MGMT_TYPE_MERGE = {"자치관리(직영)": "자치관리", "위탁관리(직영+위탁)": "위탁관리"}
    for c in SELF_MGMT_MERGE_COLS:
        info[c] = info[c].replace(MGMT_TYPE_MERGE)

    # "도시형 생활주택(아파트)"/"도시형 생활주택(주상복합)" -> "도시형생활주택"로 통합.
    # 소규모 건물이라 ㎡당 관리비가 아파트의 2.8배(4,732원 vs 1,676원, t=9.30, p<0.0001)로 유의하게 다름.
    # 합쳐도 46/3181=1.5%로 RARE_CATEGORY_THRESHOLD(2%) 밑이라, 아래 희귀범주 병합에서 예외로 보호해야 함.
    info["단지유형"] = info["단지유형"].replace({
        "도시형 생활주택(아파트)": "도시형생활주택",
        "도시형 생활주택(주상복합)": "도시형생활주택",
    })
    PROTECTED_CATEGORIES = {"단지유형": {"도시형생활주택"}}

    # 결측은 "결측" 카테고리로, 2% 미만인 희귀 카테고리는 "기타"로 묶기
    # (시군구는 25개 전부 의미있어서 제외, PROTECTED_CATEGORIES는 통계적으로 의미있다고 확인된 소수 범주라 제외,
    #  ⑤ "결측"도 항상 제외 - 안 그러면 결측이 드문 변수에서 결측이 "기타"에 섞여 구분이 안 됨)
    for c in cat_cols_kr:
        info[c] = info[c].fillna("결측")
        if c == "시군구":
            continue
        freq = info[c].value_counts(normalize=True)
        rare = freq[freq < RARE_CATEGORY_THRESHOLD].index
        protect = PROTECTED_CATEGORIES.get(c, set()) | {"결측"}
        rare = [v for v in rare if v not in protect]
        info[c] = info[c].replace({v: "기타" for v in rare})

    dummies = pd.get_dummies(info[cat_cols_kr], prefix=cat_cols_kr, dummy_na=False)
    info = pd.concat([info, dummies], axis=1)
    print(f"범주형 {len(cat_cols_kr)}개(소독방법 제외) -> 원핫 인코딩 후 컬럼 수:", dummies.shape[1])

    final = info.join(agg, how="left")
    final.loc[final["대표값_개월수"].fillna(0) < 10, "제외사유"] += "최근12개월10개월미만;"
    final["분석사용"] = final["제외사유"] == ""

    # bool 타입 전부 0/1 정수로 통일 (get_dummies 결과 포함, True/False 섞여 나오는 거 방지)
    bool_cols = final.select_dtypes(include="bool").columns
    final[bool_cols] = final[bool_cols].astype(int)

    final = final.reset_index().rename(columns={"kaptCode": "단지코드"})

    # 컬럼 재배치: 메타 -> 원본범주형(인코딩 전)+검증상태 -> 수치형 -> Y값(관리비) -> 원-핫 더미 -> 분석여부
    # 순서로 묶어서, 더미화한 것과 안 한 것이 안 섞이게 정리
    META_COLS = ["단지코드", "단지명", "주소", "시도", "읍면", "동리"]
    cat_label_cols = [c for c in cat_cols_kr if c in final.columns]
    status_cols = [c for c in final.columns if c.endswith("_검증상태")]
    dummy_cols = [c for c in dummies.columns if c in final.columns]
    y_cols = [c for c in final.columns if c == "대표값_개월수" or c.startswith("공용관리비_전용당") or c.endswith("_전용당_median")]
    tail_cols = ["제외사유", "분석사용"]

    def dedup_existing(cols):
        out, seen_local = [], set()
        for c in cols:
            if c in final.columns and c not in seen_local:
                out.append(c)
                seen_local.add(c)
        return out

    placed = set(META_COLS) | set(cat_label_cols) | set(status_cols) | set(y_cols) | set(dummy_cols) | set(tail_cols)
    numeric_cols = [c for c in final.columns if c not in placed]

    ordered = (dedup_existing(META_COLS) + dedup_existing(cat_label_cols) + dedup_existing(status_cols)
               + dedup_existing(numeric_cols) + dedup_existing(y_cols) + dedup_existing(dummy_cols)
               + dedup_existing(tail_cols))
    assert len(ordered) == len(final.columns), f"컬럼 재배치 중 누락/중복 발생: {len(ordered)} vs {len(final.columns)}"
    final = final[ordered]
    final.to_csv(OUT_COMPLEX, index=False, encoding="utf-8-sig")
    print("saved complex dataset:", OUT_COMPLEX, final.shape)
    print("분석사용:", final["분석사용"].sum(), "/", len(final))
    print(final["제외사유"].value_counts().head(20))


if __name__ == "__main__":
    main()
