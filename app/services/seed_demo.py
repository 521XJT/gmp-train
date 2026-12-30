# -*- coding: utf-8 -*-
"""演示数据：固定种子、固定时间、可重复。"""
import json
from datetime import datetime, timedelta

from ..config import SAMPLE_DIR
from ..db import insert, json_load, query, query_one
from .clause_parser import parse_clauses
from .doc_parser import parse_file
from .exam_builder import build_exam
from .grader import submit_attempt
from .question_factory import generate_bank, mark_generated_ok
from .version_diff import apply_review, impacted_employees

POSTS = ["偏差处理", "清场操作", "文件管理", "设备操作", "物料管理"]
TEAMS = ["甲班", "乙班", "丙班"]
STAFF = [
    ("陈偏差", "偏差处理", "甲班"), ("林偏差", "偏差处理", "乙班"),
    ("黄偏差", "偏差处理", "丙班"), ("周偏差", "偏差处理", "甲班"),
    ("徐偏差", "偏差处理", "乙班"), ("马偏差", "偏差处理", "丙班"),
    ("吴清场", "清场操作", "甲班"), ("郑清场", "清场操作", "乙班"),
    ("孙清场", "清场操作", "丙班"), ("钱清场", "清场操作", "甲班"),
    ("朱清场", "清场操作", "乙班"), ("胡清场", "清场操作", "丙班"),
    ("冯文件", "文件管理", "乙班"), ("蒋文件", "文件管理", "丙班"),
    ("沈文件", "文件管理", "甲班"), ("韩文件", "文件管理", "乙班"),
    ("杨文件", "文件管理", "丙班"), ("曹文件", "文件管理", "甲班"),
    ("何设备", "设备操作", "甲班"), ("罗设备", "设备操作", "乙班"),
    ("高设备", "设备操作", "丙班"), ("梁设备", "设备操作", "甲班"),
    ("宋设备", "设备操作", "乙班"), ("唐设备", "设备操作", "丙班"),
    ("许物料", "物料管理", "甲班"), ("邓物料", "物料管理", "乙班"),
    ("彭物料", "物料管理", "丙班"), ("曾物料", "物料管理", "甲班"),
    ("萧物料", "物料管理", "乙班"), ("田物料", "物料管理", "丙班"),
]
ROLE_USERS = [
    ("张培训", "培训管理", "培训部", "trainee"),
    ("李培训师", "QA 培训", "质量部", "trainer"),
    ("王管理员", "系统管理", "质量部", "admin"),
]
TARGET_CLAUSES = {"5.3", "5.3（一）", "5.3（二）", "5.4"}


def _clear(conn):
    for table in ("qa_logs", "records", "attempts", "exam_items", "exams", "questions", "clauses", "docs", "users"):
        conn.execute(f"DELETE FROM {table}")
    try:
        conn.execute("DELETE FROM sqlite_sequence")
    except Exception:
        pass
    conn.commit()


def _ingest(conn, filename: str, now: str) -> int:
    path = SAMPLE_DIR / filename
    parsed = parse_file(str(path), filename)
    drafts = parse_clauses(parsed.blocks)
    doc_id = insert(conn, """INSERT INTO docs(code,title,version,effective_date,source_path,sha256,
        clause_count,created_at,is_current) VALUES(?,?,?,?,?,?,?,?,1)""",
        (parsed.code, parsed.title, parsed.version, parsed.effective_date,
         f"samples/{filename}",
         parsed.sha256, len(drafts), now))
    if parsed.code:
        conn.execute("UPDATE docs SET is_current=0, replaced_by=? WHERE code=? AND id<>?",
                     (doc_id, parsed.code, doc_id))
    for c in drafts:
        insert(conn, """INSERT INTO clauses(doc_id,no,heading,text,text_norm,start_off,end_off,
            kinds,unparsed,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (doc_id, c.no, c.heading, c.text, c.text_norm, c.start_off, c.end_off,
             json.dumps(c.kinds, ensure_ascii=False), c.unparsed, now))
    conn.commit()
    return doc_id


def _demo_exams(conn, doc_id: int):
    spec = {"doc_ids": [doc_id], "counts": {"judge": 6, "single": 3, "multi": 2},
            "difficulty_mix": {"easy": 0.4, "mid": 0.4, "hard": 0.2},
            "pass_score": 80, "duration_min": 20, "title": "偏差处理管理规程 V3.2 培训考核"}
    exams = []
    for seed in ("demo-2026-a", "demo-2026-b", "demo-2026-c"):
        try:
            exams.append(build_exam(conn, spec, seed=seed))
        except Exception:
            continue
    return exams


def _items(conn, exam_id: int):
    rows = query(conn, """SELECT i.seq, i.score, q.id, q.qtype, q.answer, q.options,
        c.no AS clause_no FROM exam_items i JOIN questions q ON q.id=i.question_id
        JOIN clauses c ON c.id=q.clause_id WHERE i.exam_id=? ORDER BY i.seq""", (exam_id,))
    return [dict(r) for r in rows]


def _answers(items, wrong_ids):
    answers = {}
    for q in items:
        opts = json_load(q["options"], [])
        if q["qtype"] == "multi":
            correct = json_load(q["answer"], [])
            correct = [int(x) for x in correct] if isinstance(correct, list) else []
            if q["id"] in wrong_ids:
                bad = [i for i in range(len(opts)) if i not in correct]
                answers[str(q["id"])] = bad[:1] if bad else []
            else:
                answers[str(q["id"])] = correct
        else:
            correct = int(q["answer"])
            if q["id"] in wrong_ids:
                answers[str(q["id"])] = (correct + 1) % len(opts)
            else:
                answers[str(q["id"])] = correct
    return answers


def _run_attempt(conn, exam_id: int, user_id: int, started: datetime, wrong_ids):
    items = _items(conn, exam_id)
    answers = _answers(items, wrong_ids)
    cur = conn.execute("INSERT INTO attempts(exam_id,user_id,started_at,detail) VALUES(?,?,?,?)",
                       (exam_id, user_id, started.isoformat(timespec="seconds"), "{}"))
    attempt_id = cur.lastrowid
    conn.commit()
    return submit_attempt(conn, attempt_id, answers, now=started + timedelta(minutes=12))


def reset_demo(conn) -> dict:
    _clear(conn)
    now = "2026-09-01T09:00:00"
    for name, post, team, role in ROLE_USERS:
        insert(conn, "INSERT INTO users(name,post,team,role) VALUES(?,?,?,?)", (name, post, team, role))
    for name, post, team in STAFF:
        insert(conn, "INSERT INTO users(name,post,team,role) VALUES(?,?,?,?)", (name, post, team, "trainee"))

    v32 = _ingest(conn, "SOP-QA-012_偏差处理管理规程_V3.2.docx", now)
    pr = _ingest(conn, "SOP-PR-007_清场管理规程_V1.0.docx", now)
    gmp = _ingest(conn, "GMP-2010_文件管理规程_节选.txt", now)
    v33 = _ingest(conn, "SOP-QA-012_偏差处理管理规程_V3.3.docx", "2026-10-01T09:00:00")

    generate_bank(conn, v32, limit=80)
    mark_generated_ok(conn, v32)
    generate_bank(conn, pr, limit=40)
    mark_generated_ok(conn, pr)
    generate_bank(conn, gmp, limit=24)
    mark_generated_ok(conn, gmp)

    exams = _demo_exams(conn, v32)
    if not exams:
        raise RuntimeError("演示试卷生成失败")

    staff = [dict(r) for r in query(conn, "SELECT * FROM users WHERE role='trainee' AND post IN ('偏差处理','清场操作','文件管理','设备操作','物料管理') ORDER BY id")]
    attempts = 0
    for idx, user in enumerate(staff):
        exam = exams[idx % len(exams)]
        items = _items(conn, exam["exam_id"])
        target = [q for q in items if q["clause_no"] in TARGET_CLAUSES]
        judges = [q for q in items if q["qtype"] == "judge" and q not in target]
        multis = [q for q in items if q["qtype"] == "multi"]
        day = datetime(2026, 9, 10 + (idx % 5), 9, 0, 0)
        post = user["post"]
        if post == "偏差处理":
            wrong1 = [q["id"] for q in target[:2]] + [q["id"] for q in judges[:1]] + [q["id"] for q in multis[:1]]
        elif post == "物料管理":
            wrong1 = [q["id"] for q in target[:1]] + [q["id"] for q in judges[:2]]
        else:
            wrong1 = []
        _run_attempt(conn, exam["exam_id"], user["id"], day, wrong1)
        attempts += 1
        _run_attempt(conn, exam["exam_id"], user["id"], day + timedelta(days=2), [])
        attempts += 1

    review = apply_review(conn, v32, v33)
    conn.commit()

    def count(table):
        return query_one(conn, f"SELECT COUNT(*) c FROM {table}")["c"]

    return {
        "docs": count("docs"),
        "clauses": count("clauses"),
        "questions": count("questions"),
        "exams": count("exams"),
        "attempts": count("attempts"),
        "records": count("records"),
        "review_needed": query_one(conn, "SELECT COUNT(*) c FROM questions WHERE status='needs_review'")["c"],
        "impacted": len(impacted_employees(conn, v32, v33)),
        "marked_questions": len(review["marked_questions"]),
        "changed": review["stat"]["changed"],
        "moved": review["stat"]["moved"],
        "added": review["stat"]["added"],
        "removed": review["stat"]["removed"],
    }