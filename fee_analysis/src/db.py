"""PostgreSQL 연결 공통 함수"""
from __future__ import annotations
import re
from datetime import datetime

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine

import config as cfg

_engine: Engine | None = None


def engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = create_engine(cfg.DB_URL)
    return _engine


def statements(name: str) -> list[str]:
    """SQL 파일을 문장 단위로 나눔 (주석 제거 후 ';' 기준)"""
    body = (cfg.SQL / name).read_text(encoding="utf-8")
    body = re.sub(r"--[^\n]*", "", body)
    return [s.strip() for s in body.split(";") if s.strip()]


def run_sql_file(con: Connection, name: str):
    for s in statements(name):
        con.execute(text(s))


def log(con: Connection, step: str, table: str | None, n: int, note: str = ""):
    con.execute(text("INSERT INTO etl_log VALUES (:t, :s, :tb, :n, :note)"),
                dict(t=datetime.now().isoformat(timespec="seconds"), s=step, tb=table,
                     n=int(n), note=note))


def complex_keys(con: Connection) -> dict[str, int]:
    return dict(con.execute(text(
        "SELECT complex_code, complex_key FROM dim_complex WHERE is_current = 1")).all())
