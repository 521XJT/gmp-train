# -*- coding: utf-8 -*-
"""测试环境：独立 SQLite 文件，绝不碰 data/gmp.db。"""
import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="gmp_test_")
os.environ["GMP_DB_PATH"] = os.path.join(_TMP, "test.db")
os.environ.pop("GMP_HOME", None)

import pytest  # noqa: E402

from app.db import connect, init_db  # noqa: E402

init_db()


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def demo():
    from app.services.seed_demo import reset_demo
    conn = connect()
    reset_demo(conn)
    yield conn
    conn.close()


@pytest.fixture()
def clean():
    conn = connect()
    for t in ("qa_logs", "records", "attempts", "exam_items", "exams", "questions", "clauses", "docs", "users"):
        conn.execute(f"DELETE FROM {t}")
    conn.commit()
    yield conn
    conn.close()


def doc_id_by_version(conn, version="3.2"):
    row = conn.execute("SELECT id FROM docs WHERE code='SOP-QA-012' AND version=?", (version,)).fetchone()
    return row["id"] if row else None