-- 03_checks.sql : 적재 후 검증. 각 쿼리는 (check_name, n_bad) 를 반환하고 n_bad = 0 이어야 정상.
-- load_db.py 가 쿼리 단위로 나눠 실행하고 결과를 etl_log 에 남긴다. (주석에 세미콜론 쓰지 말 것)

SELECT 'dim_complex 현재행 단지코드 중복' AS check_name, COUNT(*) AS n_bad
FROM (SELECT complex_code FROM dim_complex WHERE is_current = 1
      GROUP BY complex_code HAVING COUNT(*) > 1) t;

SELECT '분석사용 단지인데 대표값 없음', COUNT(*)
FROM dim_complex c LEFT JOIN mart_complex_fee f ON f.complex_key = c.complex_key
WHERE c.use_flag = 1 AND f.fee_m2_median IS NULL;

SELECT '대표값 개월수 10 미만인데 분석사용', COUNT(*)
FROM dim_complex c JOIN mart_complex_fee f ON f.complex_key = c.complex_key
WHERE c.use_flag = 1 AND f.n_months < 10;

SELECT '대표값 0 이하', COUNT(*) FROM mart_complex_fee WHERE fee_m2_median <= 0;

SELECT '항목 대표값 단지 수가 17개 아님', COUNT(*)
FROM (SELECT complex_key FROM mart_complex_item GROUP BY complex_key HAVING COUNT(*) <> 17) t;

SELECT '유사단지가 자기 자신', COUNT(*) FROM mart_similar WHERE complex_key = neighbor_key;

SELECT '유사단지가 분석 제외 단지', COUNT(*)
FROM mart_similar s JOIN dim_complex c ON c.complex_key = s.neighbor_key
WHERE c.use_flag = 0;

SELECT '임대-비임대 섞인 유사단지', COUNT(*)
FROM mart_similar s
JOIN dim_complex a ON a.complex_key = s.complex_key
JOIN dim_complex b ON b.complex_key = s.neighbor_key
WHERE (a.sale_type = '임대') <> (b.sale_type = '임대');

SELECT 'fact_fee (단지,월,항목) 중복', COUNT(*)
FROM (SELECT complex_key, month_key, item_key FROM fact_fee
      GROUP BY complex_key, month_key, item_key HAVING COUNT(*) > 1) t;

SELECT '월별 ok·비이상치인데 대표값 기간 ㎡당 금액 결측 (분석 단지)', COUNT(*)
FROM fact_fee f JOIN dim_fee_status s ON s.status_key = f.status_key
JOIN dim_complex c ON c.complex_key = f.complex_key
WHERE s.use_in_stat = 1 AND f.in_recent12 = 1 AND c.use_flag = 1
  AND f.item_key = 1 AND f.amount IS NOT NULL AND f.amount_per_m2 IS NULL;

SELECT '신축 단지인데 분석사용', COUNT(*) FROM dim_complex WHERE complex_status = '신축' AND use_flag = 1;

SELECT '신축 단지인데 예측값 없음 (predict.py 실행 후)', COUNT(*)
FROM dim_complex c LEFT JOIN mart_prediction p ON p.complex_key = c.complex_key
WHERE c.complex_status = '신축' AND p.complex_key IS NULL;

SELECT '예측값이 범위 밖', COUNT(*) FROM mart_prediction
WHERE pred_fee_m2 < pred_low OR pred_fee_m2 > pred_high;
