"""추가 마트 템플릿 — 복사해서 src/marts/mart_<이름>.py 로 저장하면 run_all.py 가 자동 실행

규칙 (load_db.py 가 매번 테이블을 지우고 다시 만들기 때문)
1. 테이블은 이 스크립트 안에서 CREATE TABLE IF NOT EXISTS → DELETE → INSERT 로 매번 다시 채운다.
2. 단지는 complex_key 가 아니라 complex_code 로 저장한다 (complex_key 는 재적재 시 바뀔 수 있음).
3. 금액·비율은 여기서 다 계산해 넣는다. 에이전트(LLM)는 조회만 한다.
4. 기준값(예: 1.5배 + 50원)은 파일 위쪽 상수로 두고, 결과 테이블에도 버전·기준을 남긴다.
5. 검증 쿼리가 필요하면 sql/03_checks.sql 에 한 줄 추가한다.
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # src/ 의 config, db 사용
from db import engine  # noqa: E402

TABLE = "mart_example"          # ← 마트 이름 (mart_ 로 시작)
VERSION = "v1"

DDL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    complex_code  VARCHAR(20) NOT NULL,
    value         DOUBLE PRECISION,
    version       VARCHAR(20) NOT NULL,
    created_at    TIMESTAMP NOT NULL,
    PRIMARY KEY (complex_code, version)
)"""

QUERY = """
SELECT c.complex_code, f.fee_m2_median AS value
FROM dim_complex c JOIN mart_complex_fee f ON f.complex_key = c.complex_key
WHERE c.is_current = 1 AND c.use_flag = 1
"""


def main():
    with engine().begin() as con:
        df = pd.DataFrame(con.execute(text(QUERY)).mappings().all())
        # ── 여기서 계산 ──
        df["version"], df["created_at"] = VERSION, datetime.now()
        con.execute(text(DDL))
        con.execute(text(f"DELETE FROM {TABLE} WHERE version = :v"), dict(v=VERSION))
        df.to_sql(TABLE, con, if_exists="append", index=False, method="multi", chunksize=1000)
    print(f"{TABLE}: {len(df):,}행")


if __name__ == "__main__":
    main()
