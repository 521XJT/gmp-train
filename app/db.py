# -*- coding: utf-8 -*-
"""SQLite 连接、事务、建表与迁移。

设计说明：
- 不用 ORM，不用迁移框架，CREATE TABLE IF NOT EXISTS 幂等建表。
- 时间统一存 ISO8601 字符串。
- 在 P0 数据契约之外，Extra 列仅用于承载 S3/S7 明确要求落库的
  generated / borrowed_from / review_reason / is_current / replaced_by，
  原有字段名一个也没有改。
"""
import json
import sqlite3
from contextlib import contextmanager
from typing import Any, Iterable, Optional, Sequence

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    version TEXT NOT NULL DEFAULT '',
    effective_date TEXT NOT NULL DEFAULT '',
    source_path TEXT NOT NULL DEFAULT '',
    sha256 TEXT NOT NULL DEFAULT '',
    clause_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    is_current INTEGER NOT NULL DEFAULT 1,
    replaced_by INTEGER
);

CREATE TABLE IF NOT EXISTS clauses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL,
    no TEXT NOT NULL,
    heading TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    text_norm TEXT NOT NULL,
    start_off INTEGER NOT NULL DEFAULT 0,
    end_off INTEGER NOT NULL DEFAULT 0,
    kinds TEXT NOT NULL DEFAULT '[]',
    unparsed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (doc_id) REFERENCES docs(id)
);

CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL,
    clause_id INTEGER NOT NULL,
    qtype TEXT NOT NULL,
    stem TEXT NOT NULL,
    options TEXT NOT NULL DEFAULT '[]',
    answer TEXT NOT NULL DEFAULT '',
    quote TEXT NOT NULL DEFAULT '',
    difficulty TEXT NOT NULL DEFAULT 'mid',
    status TEXT NOT NULL DEFAULT 'draft',
    source_version TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    generated INTEGER NOT NULL DEFAULT 0,
    borrowed_from TEXT NOT NULL DEFAULT '',
    review_reason TEXT NOT NULL DEFAULT '',
    template TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (doc_id) REFERENCES docs(id),
    FOREIGN KEY (clause_id) REFERENCES clauses(id)
);

CREATE TABLE IF NOT EXISTS exams (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    spec TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS exam_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exam_id INTEGER NOT NULL,
    question_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    score REAL NOT NULL DEFAULT 2,
    FOREIGN KEY (exam_id) REFERENCES exams(id),
    FOREIGN KEY (question_id) REFERENCES questions(id)
);

CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exam_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    submitted_at TEXT,
    score REAL,
    passed INTEGER,
    detail TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY (exam_id) REFERENCES exams(id),
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    post TEXT NOT NULL DEFAULT '',
    team TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'trainee'
);

CREATE TABLE IF NOT EXISTS records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    doc_id INTEGER NOT NULL,
    doc_version TEXT NOT NULL DEFAULT '',
    attempt_id INTEGER NOT NULL,
    score REAL NOT NULL,
    passed INTEGER NOT NULL DEFAULT 1,
    signed_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (doc_id) REFERENCES docs(id),
    FOREIGN KEY (attempt_id) REFERENCES attempts(id)
);

CREATE TABLE IF NOT EXISTS qa_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    clause_ids TEXT NOT NULL DEFAULT '[]',
    refused INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_clauses_doc ON clauses(doc_id);
CREATE INDEX IF NOT EXISTS idx_questions_clause ON questions(clause_id);
CREATE INDEX IF NOT EXISTS idx_questions_doc ON questions(doc_id);
CREATE INDEX IF NOT EXISTS idx_attempts_exam ON attempts(exam_id);
CREATE INDEX IF NOT EXISTS idx_records_user ON records(user_id);
CREATE INDEX IF NOT EXISTS idx_exam_items_exam ON exam_items(exam_id);
"""

TABLES = ["docs", "clauses", "questions", "exams", "exam_items", "attempts", "users", "records", "qa_logs"]


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def get_db():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def db_session():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(conn: Optional[sqlite3.Connection] = None) -> None:
    own = conn is None
    conn = conn or connect()
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        if own:
            conn.close()


def execute(conn: sqlite3.Connection, sql: str, params: Sequence[Any] = ()) -> sqlite3.Cursor:
    return conn.execute(sql, params)


def insert(conn: sqlite3.Connection, sql: str, params: Sequence[Any] = ()) -> int:
    cur = conn.execute(sql, params)
    return int(cur.lastrowid)


def query(conn: sqlite3.Connection, sql: str, params: Sequence[Any] = ()) -> list:
    return conn.execute(sql, params).fetchall()


def query_one(conn: sqlite3.Connection, sql: str, params: Sequence[Any] = ()):
    return conn.execute(sql, params).fetchone()


def rows_to_dicts(rows: Iterable[sqlite3.Row]) -> list:
    return [dict(r) for r in rows]


def json_load(value: str, default: Any):
    if value is None or value == "":
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def now_iso(clock=None) -> str:
    from datetime import datetime
    return (clock or datetime.now()).isoformat(timespec="seconds")