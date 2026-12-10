-- 02_views.sql : 에이전트 도구가 조회하는 뷰 (Mart 위에 얹음, 계산 없음)

DROP VIEW IF EXISTS v_complex_card;
DROP VIEW IF EXISTS v_newbuild_card;
DROP VIEW IF EXISTS v_similar_item_compare;

-- search_complex / estimate_fee : 단지 기본정보 + 대표값
CREATE VIEW v_complex_card AS
SELECT c.complex_code, c.complex_name, c.gu, c.sale_type, c.complex_type,
       c.households, c.building_age, c.avg_priv_area,
       f.fee_m2_median, f.fee_m2_p25, f.fee_m2_p75, f.n_months, f.period
FROM dim_complex c
JOIN mart_complex_fee f ON f.complex_key = c.complex_key
WHERE c.is_current = 1 AND c.use_flag = 1;

-- find_similar : 항목별로 내 단지 값 vs 유사단지 각각의 값
-- (중앙값은 SQL 방언마다 달라서 서비스 코드에서 계산)
CREATE VIEW v_similar_item_compare AS
SELECT me.complex_code   AS complex_code,
       s.rank_no,
       nb.complex_code   AS neighbor_code,
       nb.complex_name   AS neighbor_name,
       s.distance,
       i.item_name,
       mi_me.fee_m2_median AS my_fee_m2,
       mi_nb.fee_m2_median AS neighbor_fee_m2
FROM mart_similar s
JOIN dim_complex me      ON me.complex_key = s.complex_key
JOIN dim_complex nb      ON nb.complex_key = s.neighbor_key
JOIN mart_complex_item mi_nb ON mi_nb.complex_key = s.neighbor_key
JOIN dim_fee_item i      ON i.item_key = mi_nb.item_key
JOIN mart_complex_item mi_me ON mi_me.complex_key = s.complex_key
                            AND mi_me.item_key = mi_nb.item_key;

-- predict_new : 신축 단지 정보 + 예측값·범위
CREATE VIEW v_newbuild_card AS
SELECT c.complex_code, c.complex_name, c.gu, c.complex_type, c.households, c.avg_priv_area,
       c.move_in_month, c.data_source,
       p.pred_fee_m2, p.pred_low, p.pred_high, p.interval_level,
       p.model_name, p.error_metric, p.error_value, p.predicted_at
FROM dim_complex c
JOIN mart_prediction p ON p.complex_key = c.complex_key
WHERE c.is_current = 1 AND c.complex_status = '신축';
