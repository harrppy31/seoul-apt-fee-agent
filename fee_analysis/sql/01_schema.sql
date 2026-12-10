-- 01_schema.sql : 스타스키마 + Mart 테이블 생성 (PostgreSQL)
-- 재실행 안전: 매번 DROP 후 생성 (원본은 data/ CSV에 있으므로 언제든 다시 적재 가능)

DROP VIEW IF EXISTS v_similar_item_compare;
DROP VIEW IF EXISTS v_complex_card;
DROP VIEW IF EXISTS v_newbuild_card;
-- 화면·챗봇 조회 마트 (src/marts/mart_report.py 가 다시 만듦). 재적재 후 옛 값이 남지 않도록 함께 지움
DROP TABLE IF EXISTS mart_report_complex, mart_report_gu, mart_report_similar,
                     mart_report_factor, mart_report_item, mart_report_monthly CASCADE;
DROP TABLE IF EXISTS mart_prediction CASCADE;
DROP TABLE IF EXISTS mart_factor CASCADE;
DROP TABLE IF EXISTS mart_similar CASCADE;
DROP TABLE IF EXISTS mart_complex_item CASCADE;
DROP TABLE IF EXISTS mart_complex_fee CASCADE;
DROP TABLE IF EXISTS mart_model_metric CASCADE;
DROP TABLE IF EXISTS fact_fee CASCADE;
DROP TABLE IF EXISTS dim_fee_status CASCADE;
DROP TABLE IF EXISTS dim_fee_item CASCADE;
DROP TABLE IF EXISTS dim_month CASCADE;
DROP TABLE IF EXISTS dim_complex CASCADE;
DROP TABLE IF EXISTS etl_log CASCADE;

-- ── 차원 ────────────────────────────────────────────────
CREATE TABLE dim_complex (
    complex_key        INTEGER PRIMARY KEY,
    complex_code       VARCHAR(20) NOT NULL,      -- K-apt 단지코드
    complex_name       VARCHAR(200),
    address            VARCHAR(300),
    gu                 VARCHAR(20),               -- 시군구
    dong               VARCHAR(50),
    sale_type          VARCHAR(20),               -- 분양형태 (분양/임대/혼합)
    complex_type       VARCHAR(20),               -- 단지유형
    heating            VARCHAR(20),
    corridor           VARCHAR(20),
    mgmt_type          VARCHAR(20),
    households         INTEGER,
    buildings          INTEGER,
    max_floor          INTEGER,
    approval_date      VARCHAR(10),
    building_age       DOUBLE PRECISION,
    priv_area_total    DOUBLE PRECISION,                      -- 전용면적합계 (교차검증 확정값)
    denom_area         DOUBLE PRECISION,                      -- ㎡당 금액 분모로 쓴 면적
    denom_source       VARCHAR(20),                           -- privArea / 2배보정 / 실거래판정 / 면적정보
    denom_check        INTEGER,                               -- 분모 판별 불가 = 1
    avg_priv_area      DOUBLE PRECISION,                      -- 세대당 평균전용면적
    ratio_le60         DOUBLE PRECISION,
    ratio_60_85        DOUBLE PRECISION,
    ratio_85_135       DOUBLE PRECISION,
    ratio_gt135        DOUBLE PRECISION,
    mgmt_staff_100     DOUBLE PRECISION,
    guard_staff_100    DOUBLE PRECISION,
    clean_staff_100    DOUBLE PRECISION,
    elevator_100       DOUBLE PRECISION,
    parking_100        DOUBLE PRECISION,
    subway_walk_min    DOUBLE PRECISION,
    chk_households     VARCHAR(30),               -- 교차검증 상태
    chk_priv_area      VARCHAR(30),
    chk_mgmt_staff     VARCHAR(30),
    chk_guard_staff    VARCHAR(30),
    chk_clean_staff    VARCHAR(30),
    chk_max_floor      VARCHAR(30),
    complex_status     VARCHAR(10) NOT NULL DEFAULT '기존',   -- 기존 / 신축(관리비 이력 없음)
    data_source        VARCHAR(20) NOT NULL DEFAULT 'K-apt',  -- K-apt / 청약홈
    move_in_month      VARCHAR(7),                            -- 신축 입주예정월 (YYYY-MM)
    use_flag           INTEGER NOT NULL,          -- 분석사용 1/0
    exclude_reason     VARCHAR(200),
    valid_from         VARCHAR(6) NOT NULL,       -- SCD Type 2
    valid_to           VARCHAR(6) NOT NULL DEFAULT '999912',
    is_current         INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX ux_dim_complex_cur ON dim_complex(complex_code, valid_from);

CREATE TABLE dim_month (
    month_key   INTEGER PRIMARY KEY,              -- YYYYMM
    year        INTEGER NOT NULL,
    month       INTEGER NOT NULL,
    quarter     INTEGER NOT NULL,
    is_heating  INTEGER NOT NULL                  -- 11~3월 = 1
);

CREATE TABLE dim_fee_item (
    item_key    INTEGER PRIMARY KEY,
    item_name   VARCHAR(50) NOT NULL UNIQUE,
    item_group  VARCHAR(50) NOT NULL,             -- 일반관리비 / 청소비 / 경비비 ...
    fee_class   VARCHAR(20) NOT NULL,             -- 공용관리비 / 개별사용료 / 장기수선충당금
    is_staff    INTEGER NOT NULL                  -- 인력비 여부
);

CREATE TABLE dim_fee_status (                     -- 정크 차원: 품질 표시 조합
    status_key   INTEGER PRIMARY KEY,
    fee_status   VARCHAR(20) NOT NULL,            -- ok / mismatch / not_reported
    is_outlier   INTEGER NOT NULL,                -- 단지 중앙값 3배 초과·1/3 미만
    has_negative INTEGER NOT NULL,                -- 음수 항목 있음
    use_in_stat  INTEGER NOT NULL,                -- 대표값 계산에 쓰는지 (ok 이면서 이상치 아님)
    UNIQUE (fee_status, is_outlier, has_negative)
);

-- ── 팩트 (grain: 단지 × 월 × 항목) ──────────────────────
CREATE TABLE fact_fee (
    complex_key  INTEGER NOT NULL REFERENCES dim_complex(complex_key),
    month_key    INTEGER NOT NULL REFERENCES dim_month(month_key),
    item_key     INTEGER NOT NULL REFERENCES dim_fee_item(item_key),
    status_key   INTEGER NOT NULL REFERENCES dim_fee_status(status_key),
    amount       DOUBLE PRECISION,                            -- 원
    amount_per_m2 DOUBLE PRECISION,                           -- 전용㎡당 원 (분모 = dim_complex.denom_area)
    in_recent12  INTEGER NOT NULL DEFAULT 0,      -- 대표값 기간(최근 12개월) 여부
    PRIMARY KEY (complex_key, month_key, item_key)
);

-- ── Mart (서비스·에이전트는 여기만 조회) ─────────────────
CREATE TABLE mart_complex_fee (                   -- 단지별 12개월 대표값
    complex_key   INTEGER PRIMARY KEY REFERENCES dim_complex(complex_key),
    fee_m2_median DOUBLE PRECISION,
    fee_m2_p25    DOUBLE PRECISION,
    fee_m2_p75    DOUBLE PRECISION,
    n_months      INTEGER,
    period        VARCHAR(20)                     -- 예: 202508-202607
);

CREATE TABLE mart_complex_item (                  -- 단지 × 항목 대표값
    complex_key   INTEGER NOT NULL REFERENCES dim_complex(complex_key),
    item_key      INTEGER NOT NULL REFERENCES dim_fee_item(item_key),
    fee_m2_median DOUBLE PRECISION,
    PRIMARY KEY (complex_key, item_key)
);

CREATE TABLE mart_similar (                       -- 유사단지 Top-K
    complex_key   INTEGER NOT NULL REFERENCES dim_complex(complex_key),
    rank_no       INTEGER NOT NULL,
    neighbor_key  INTEGER NOT NULL REFERENCES dim_complex(complex_key),
    distance      DOUBLE PRECISION NOT NULL,
    model_version VARCHAR(20) NOT NULL,
    PRIMARY KEY (complex_key, rank_no)
);

CREATE TABLE mart_factor (                        -- 회귀 계수
    term          VARCHAR(100) PRIMARY KEY,
    variable      VARCHAR(50),
    transform     VARCHAR(10),                    -- none / log1p / dummy
    coef          DOUBLE PRECISION,
    pct_effect    DOUBLE PRECISION,                           -- (exp(coef)-1)*100
    se_hc3        DOUBLE PRECISION,
    p_hc3         DOUBLE PRECISION,
    model_version VARCHAR(20) NOT NULL
);

CREATE TABLE mart_prediction (                    -- 신축 예상 관리비
    complex_key    INTEGER PRIMARY KEY REFERENCES dim_complex(complex_key),
    pred_fee_m2    DOUBLE PRECISION NOT NULL,      -- 예측 ㎡당 공용관리비 (원)
    pred_low       DOUBLE PRECISION,               -- 예측 범위 하한
    pred_high      DOUBLE PRECISION,               -- 예측 범위 상한
    interval_level VARCHAR(20),                    -- 예: 10~90%
    model_name     VARCHAR(50) NOT NULL,
    model_version  VARCHAR(20) NOT NULL,
    error_metric   VARCHAR(100),                   -- 오차율을 잰 방법
    error_value    DOUBLE PRECISION,               -- %
    n_train        INTEGER,
    predicted_at   TIMESTAMP NOT NULL
);

CREATE TABLE mart_model_metric (
    model_version VARCHAR(20) NOT NULL,
    metric        VARCHAR(50) NOT NULL,
    value         DOUBLE PRECISION,
    PRIMARY KEY (model_version, metric)
);

CREATE TABLE etl_log (
    run_at      TIMESTAMP NOT NULL,
    step        VARCHAR(50) NOT NULL,
    table_name  VARCHAR(50),
    n_rows      INTEGER,
    note        VARCHAR(300)
);
