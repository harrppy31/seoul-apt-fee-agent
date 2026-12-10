# -*- coding: utf-8 -*-
"""신축 단지(관리비 이력 없음) 예측용 입력 데이터 생성
- 입주예정물량정보(한국부동산원)로 서울 신축 단지 후보(분양/분양임대)를 뽑고
- K-apt 등록정보 > 청약홈 분양정보 > 인허가 데이터 순으로 매칭해 구조 변수를 채움
- 끝까지 못 채운 변수는 NaN으로 남겨둠 (모델 쪽에서 median 대체)
- 출력: newbuild_complexes.csv (예측 대상: 후보 중 K-apt·청약홈 매칭 + 평형 비율 있음, 28곳)
"""
import re
import pandas as pd
import numpy as np
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent  # 저장소 루트
DATA = BASE / "data"
TODAY_YEAR = 2026

OUT_FILE = DATA / "newbuild_complexes.csv"   # 예측 대상 (DB 적재·예측에 사용)


def norm(s):
    if pd.isna(s):
        return ""
    s = str(s)
    s = re.sub(r"[\s\(\)\[\]]", "", s)
    for junk in ["아파트", "청년안심주택", "가로주택정비사업"]:
        s = s.replace(junk, "")
    return s


def parse_dong_bun_ji(addr):
    m = re.search(r"([가-힣0-9]+동)\s+(\d+)(?:-(\d+))?", str(addr))
    if not m:
        return None, None, None
    dong, bun, ji = m.group(1), m.group(2), m.group(3) or "0"
    return dong, bun.zfill(4), ji.zfill(4)


def area_bucket_ratio(seg_values):
    """4구간 세대수 -> 4개 비율 변수(60이하, 60~85, 85~135, 135초과) 반환. 합이 0이면 전부 NaN."""
    a60, a60_85, a85_135, a135 = seg_values
    total = np.nansum([a60, a60_85, a85_135, a135])
    if not total or total == 0:
        return np.nan, np.nan, np.nan, np.nan
    return a60 / total, a60_85 / total, a85_135 / total, a135 / total


def main():
    upcoming = pd.read_csv(DATA / "한국부동산원_주택공급정보_입주예정물량정보_20260630.csv", encoding="utf-8-sig")
    seoul = upcoming[upcoming["지역"] == "서울"].copy()
    seoul = seoul[seoul["사업유형"].isin(["분양", "분양임대"])].reset_index(drop=True)
    seoul["name_norm"] = seoul["아파트명"].apply(norm)
    print("대상(서울, 분양/분양임대):", len(seoul))

    kapt = pd.read_csv(DATA / "서울시 공동주택 아파트 정보.csv", encoding="cp949", low_memory=False)
    kapt["name_norm"] = kapt["k-아파트명"].apply(norm)
    kapt_idx = kapt.set_index("name_norm")

    bunyang = pd.read_csv(DATA / "한국부동산원_청약홈_APT 분양정보_20251128.csv", encoding="cp949", low_memory=False)
    bunyang["name_norm"] = bunyang["주택명"].apply(norm)
    bunyang_idx = bunyang.set_index("name_norm")

    jutaek = pd.read_csv(DATA / "한국부동산원_청약홈_APT 주택형별 분양정보_20251128.csv", encoding="cp949", low_memory=False)

    permit = pd.read_csv(DATA / "인허가_daneun_20261112014604.csv", encoding="utf-8-sig", low_memory=False)
    permit["bun4"] = permit["번"].apply(lambda x: str(x).zfill(4) if pd.notna(x) else "")
    permit["ji4"] = permit["지"].apply(lambda x: str(int(x)).zfill(4) if pd.notna(x) else "0000")

    kapt_names = set(kapt["name_norm"])
    bunyang_names = set(bunyang["name_norm"])

    rows = []
    for _, r in seoul.iterrows():
        rec = {
            "아파트명": r["아파트명"], "주소": r["주소"], "세대수_공급": r["세대수"],
            "입주예정월": r["입주예정월"], "사업유형": r["사업유형"],
            "데이터출처": None, "단지유형": np.nan, "시군구": np.nan, "난방방식": np.nan,
            "복도유형": np.nan, "동수": np.nan, "세대당_평균전용면적": np.nan,
            "전용60이하세대수_비율": np.nan, "전용60초과85이하세대수_비율": np.nan,
            "전용85초과135이하세대수_비율": np.nan, "전용136이상세대수_비율": np.nan,
            "건축연령": np.nan, "매칭근거": np.nan,
        }
        dong, bun, ji = parse_dong_bun_ji(r["주소"])
        rec["시군구"] = re.search(r"서울특별시\s*([가-힣]+구)", str(r["주소"]))
        rec["시군구"] = rec["시군구"].group(1) if rec["시군구"] else np.nan

        n = r["name_norm"]

        # 1순위: K-apt 등록정보
        if n and n in kapt_names:
            kr = kapt_idx.loc[n]
            if isinstance(kr, pd.DataFrame):
                kr = kr.iloc[0]
            rec["데이터출처"] = "K-apt"
            rec["단지유형"] = kr.get("k-단지분류(아파트,주상복합등등)")
            rec["난방방식"] = kr.get("k-난방방식")
            rec["복도유형"] = kr.get("k-복도유형")
            rec["동수"] = kr.get("k-전체동수")
            hhld = r["세대수"]  # 입주예정물량정보 세대수를 신뢰(K-apt 세대수는 0 등 깨진 값 있을 수 있음)
            priv_area = kr.get("k-주거전용면적")
            if hhld and priv_area and hhld > 0:
                rec["세대당_평균전용면적"] = priv_area / hhld * 10000 if priv_area < 100 else priv_area / hhld
                # 단위 보정: k-주거전용면적이 ha 단위로 들어오는 경우 방지용 체크는 생략, 원자료 단위(㎡) 그대로 사용
                rec["세대당_평균전용면적"] = priv_area / hhld
            seg = [kr.get("k-전용면적별세대현황(60㎡이하)"), kr.get("k-전용면적별세대현황(60㎡~85㎡이하)"),
                   kr.get("k-85㎡~135㎡이하"), kr.get("k-135㎡초과")]
            (rec["전용60이하세대수_비율"], rec["전용60초과85이하세대수_비율"],
             rec["전용85초과135이하세대수_비율"], rec["전용136이상세대수_비율"]) = area_bucket_ratio(seg)
            apr = kr.get("k-사용검사일-사용승인일")
            if pd.notna(apr):
                try:
                    rec["건축연령"] = TODAY_YEAR - int(str(apr)[:4])
                except Exception:
                    rec["건축연령"] = 0
            else:
                rec["건축연령"] = 0
            rec["매칭근거"] = kr.get("k-아파트명")

        # 2순위: 청약홈 분양정보 + 주택형별 분양정보
        elif n and n in bunyang_names:
            br = bunyang_idx.loc[n]
            if isinstance(br, pd.DataFrame):
                br = br.iloc[0]
            rec["데이터출처"] = "청약홈"
            # 청약홈 주택구분코드명은 영문 코드(APT)라서 K-apt 쪽 한글 범주("아파트")로 맞춰줘야
            # 학습 데이터와 같은 카테고리로 인식됨 (안 그러면 OneHotEncoder가 "모르는 범주"로 처리해 무시해버림)
            rec["단지유형"] = {"APT": "아파트"}.get(br.get("주택구분코드명"), br.get("주택구분코드명"))
            rec["매칭근거"] = br.get("주택명")
            hno = br.get("주택관리번호")
            jt = jutaek[jutaek["주택관리번호"] == hno]
            if len(jt):
                jt = jt.copy()
                jt["세대수_형"] = jt["일반공급세대수"].fillna(0) + jt["특별공급세대수"].fillna(0)
                tot_hh = jt["세대수_형"].sum()
                if tot_hh > 0:
                    rec["세대당_평균전용면적"] = (jt["주택공급면적"] * jt["세대수_형"]).sum() / tot_hh
                    a60 = jt.loc[jt["주택공급면적"] <= 60, "세대수_형"].sum()
                    a60_85 = jt.loc[(jt["주택공급면적"] > 60) & (jt["주택공급면적"] <= 85), "세대수_형"].sum()
                    a85_135 = jt.loc[(jt["주택공급면적"] > 85) & (jt["주택공급면적"] <= 135), "세대수_형"].sum()
                    a135 = jt.loc[jt["주택공급면적"] > 135, "세대수_형"].sum()
                    (rec["전용60이하세대수_비율"], rec["전용60초과85이하세대수_비율"],
                     rec["전용85초과135이하세대수_비율"], rec["전용136이상세대수_비율"]) = area_bucket_ratio([a60, a60_85, a85_135, a135])
            rec["건축연령"] = 0  # 분양 단계 = 완공 전

        # 3순위: 인허가 데이터(법정동+번지 주소매칭)
        elif dong:
            hit = permit[(permit["법정동"] == dong) & (permit["bun4"] == bun)]
            if len(hit):
                rec["데이터출처"] = "인허가(주소매칭,검증필요)"
                names = [x for x in hit["건물명"].dropna().unique().tolist() if x]
                rec["매칭근거"] = "; ".join(names[:3])
                main_purps = hit["주용도(동)"].fillna(hit["주용도"])
                is_apt = main_purps.astype(str).str.contains("공동주택", na=False)
                rec["단지유형"] = "공동주택" if is_apt.any() else main_purps.iloc[0]
                rec["동수"] = is_apt.sum() if is_apt.sum() > 0 else len(hit)
                rec["건축연령"] = 0

        rows.append(rec)

    out = pd.DataFrame(rows)
    col_order = ["아파트명", "주소", "시군구", "세대수_공급", "입주예정월", "사업유형",
                 "데이터출처", "매칭근거", "단지유형", "난방방식", "복도유형", "동수",
                 "세대당_평균전용면적", "전용60이하세대수_비율", "전용60초과85이하세대수_비율",
                 "전용85초과135이하세대수_비율", "전용136이상세대수_비율", "건축연령"]
    out = out[col_order]
    print(f"\n후보 {len(out)}곳 데이터출처별 건수:")
    print(out["데이터출처"].value_counts(dropna=False))

    # 예측 대상: 구조 정보를 K-apt·청약홈에서 확인했고 평형 비율이 있는 단지만
    #   (인허가 주소매칭은 검증이 필요하고, 평형 비율이 없으면 예측 입력이 부족함)
    final = out[out["데이터출처"].isin(["K-apt", "청약홈"]) & out["전용60이하세대수_비율"].notna()]
    final = final.drop(columns=["전용136이상세대수_비율"])   # 예측 모델에서 쓰지 않는 열
    final.to_csv(OUT_FILE, index=False, encoding="utf-8-sig")

    print("\n예측 대상 저장:", OUT_FILE, final.shape)
    print("\n변수별 결측 아닌 개수:")
    for c in final.columns[8:]:
        print(f"  {c}: {final[c].notna().sum()} / {len(final)}")


if __name__ == "__main__":
    main()
