# -*- coding: utf-8 -*-
"""PostgreSQL 연결 (api 공통).
DB 주소는 코드에 적지 않고 환경변수 FEE_DB_URL 또는 api/.env 파일의 FEE_DB_URL=... 한 줄에서 읽는다.
예) FEE_DB_URL=postgresql+psycopg://<계정>:<비밀번호>@localhost:5432/fee
"""
from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

_engine: Engine | None = None


def _db_url() -> str:
    url = os.environ.get("FEE_DB_URL")
    env = Path(__file__).resolve().parent / ".env"
    if not url and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("FEE_DB_URL="):
                url = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not url:
        raise RuntimeError("DB 주소가 없어요. api/.env 에 FEE_DB_URL=... 을 넣거나 환경변수로 설정하세요.")
    return url


def engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = create_engine(_db_url(), pool_pre_ping=True)
    return _engine
