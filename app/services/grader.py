# -*- coding: utf-8 -*-
"""答题与判分：幂等交卷、超时标记、多选漏选 1.5 分、通过后写台账。"""
import json
from datetime import datetime, timedelta
from typing import Any, Dict, List

from ..db import insert, json_load, query, query_one
from .exam_builder import ITEM_SCORE


class ExamError(Exception):
    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code


def _answer_index(raw: Any, opts_len: int):
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if 0 <= raw < opts_len else None
    if isinstance(raw, str):
        s = raw.strip()
        if s.isdigit():
            v = int(s)
            return v if 0 <= v < opts_len else None
    return None


def _multi_indices(raw: Any, opts_len: int) -> List[int]:
    if isinstance(raw, list):
        vals = raw
    elif isinstance(raw, str):
        try:
            vals = json.loads(raw)
        except (ValueError, TypeError):
            return []
    else:
        return []
    out = []
    for v in vals:
        try:
            i = int(v)
        except (TypeError, ValueError):
            continue
        if 0 <= i < opts_len and i not in out:
            out.append(i)
    return out


def start_attempt(conn, exam_id: int, user_id: int) -> Dict:
    exam = query_one(conn, "SELECT * FROM exams WHERE id=?", (exam_id,))
    if not exam:
        raise ExamError("试卷不存在", code=404)
    user = query_one(conn, "SELECT * FROM users WHERE id=?", (user_id,))
    if not user:
        raise ExamError("考生不存在", code=404)
    spec = json_load(exam["spec"], {})
    now = datetime.now()
    attempt_id = insert(conn, "INSERT INTO attempts(exam_id,user_id,started_at,detail) VALUES(?,?,?,?)",
                        (exam_id, user_id, now.isoformat(timespec="seconds"), "{}"))
    conn.commit()
    duration = int(spec.get("duration_min", 20))
    return {
        "attempt_id": attempt_id,
        "exam_id": exam_id,
        "title": exam["title"],
        "user": dict(user),
        "duration_min": duration,
        "deadline": (now + timedelta(minutes=duration)).isoformat(timespec="seconds"),
        "questions": exam_questions_for_attempt(conn, exam_id),
    }


def exam_questions_for_attempt(conn, exam_id: int) -> List[Dict]:
    from .exam_builder import exam_questions
    return exam_questions(conn, exam_id, include_answer=False)


def _grade_one(q: Dict, raw: Any) -> Dict:
    opts = json_load(q["options"], [])
    total = ITEM_SCORE.get(q["qtype"], 2.0)
    if q["qtype"] == "multi":
        correct = _multi_indices(q["answer"], len(opts)) if isinstance(q["answer"], str) else _multi_indices(q["answer"], len(opts))
        chosen = _multi_indices(raw, len(opts))
        if not chosen:
            return {"earned": 0.0, "total": total, "your": [], "answer": correct, "partial": False}
        if set(chosen) == set(correct):
            earned = total
            partial = False
        elif set(chosen).issubset(set(correct)):
            earned = round(total / 2, 1)
            partial = True
        else:
            earned = 0.0
            partial = False
        return {"earned": earned, "total": total, "your": chosen, "answer": correct, "partial": partial}
    correct = _answer_index(q["answer"], len(opts))
    chosen = _answer_index(raw, len(opts))
    earned = total if chosen is not None and chosen == correct else 0.0
    return {"earned": earned, "total": total, "your": chosen, "answer": correct, "partial": False}


def _answer_text(q: Dict, idx):
    opts = json_load(q["options"], [])
    if isinstance(idx, list):
        return [opts[i] for i in idx if isinstance(i, int) and 0 <= i < len(opts)]
    if isinstance(idx, int) and 0 <= idx < len(opts):
        return opts[idx]
    return "未作答"


def _write_records(conn, attempt: Dict, exam: Dict, spec: Dict, score: float, now: str):
    doc_ids = [int(x) for x in spec.get("doc_ids", [])]
    versions = spec.get("doc_versions") or {}
    for doc_id in doc_ids:
        version = versions.get(str(doc_id))
        if version is None:
            row = query_one(conn, "SELECT version FROM docs WHERE id=?", (doc_id,))
            version = row["version"] if row else ""
        insert(conn, """INSERT INTO records(user_id,doc_id,doc_version,attempt_id,score,passed,signed_at)
            VALUES(?,?,?,?,?,?,?)""", (attempt["user_id"], doc_id, version, attempt["id"], score, 1, now))
    conn.commit()


def submit_attempt(conn, attempt_id: int, answers: Dict[str, Any], now: datetime | None = None) -> Dict:
    attempt = query_one(conn, "SELECT * FROM attempts WHERE id=?", (attempt_id,))
    if not attempt:
        raise ExamError("答题记录不存在", code=404)
    attempt = dict(attempt)
    if attempt["submitted_at"]:
        detail = json_load(attempt["detail"], {})
        detail["idempotent"] = True
        return detail

    exam = dict(query_one(conn, "SELECT * FROM exams WHERE id=?", (attempt["exam_id"],)))
    spec = json_load(exam["spec"], {})
    started = datetime.fromisoformat(attempt["started_at"])
    now = now or datetime.now()
    deadline = started + timedelta(minutes=int(spec.get("duration_min", 20)))
    timeout = now > deadline

    rows = query(conn, """SELECT i.seq, i.score, q.* FROM exam_items i JOIN questions q ON q.id=i.question_id
        WHERE i.exam_id=? ORDER BY i.seq""", (attempt["exam_id"],))
    earned = 0.0
    max_score = 0.0
    correct_count = 0
    wrong = []
    normalized = {}
    for row in rows:
        q = dict(row)
        qid = str(q["id"])
        raw = answers.get(qid, answers.get(q["id"]))
        if raw is None:
            raw = None
        normalized[qid] = raw
        res = _grade_one(q, raw)
        max_score += res["total"]
        earned += res["earned"]
        if res["earned"] == res["total"] and res["total"] > 0:
            correct_count += 1
        if res["earned"] < res["total"]:
            clause = query_one(conn, "SELECT no FROM clauses WHERE id=?", (q["clause_id"],))
            doc = query_one(conn, "SELECT title, version FROM docs WHERE id=?", (q["doc_id"],))
            wrong.append({
                "question_id": q["id"],
                "stem": q["stem"],
                "qtype": q["qtype"],
                "your": _answer_text(q, res["your"]),
                "answer": _answer_text(q, res["answer"]),
                "partial": res["partial"],
                "clause_no": clause["no"] if clause else "",
                "quote": q["quote"],
                "doc_title": doc["title"] if doc else "",
                "doc_version": doc["version"] if doc else "",
            })

    score = round(earned / max_score * 100, 1) if max_score else 0.0
    pass_score = int(spec.get("pass_score", 80))
    passed = score >= pass_score
    detail = {
        "attempt_id": attempt_id,
        "exam_id": attempt["exam_id"],
        "score": score,
        "passed": passed,
        "pass_score": pass_score,
        "correct_count": correct_count,
        "total": len(rows),
        "earned": round(earned, 1),
        "max_score": max_score,
        "timeout": 1 if timeout else 0,
        "wrong": wrong,
        "answers": normalized,
        "submitted_at": now.isoformat(timespec="seconds"),
    }
    conn.execute("UPDATE attempts SET submitted_at=?, score=?, passed=?, detail=? WHERE id=?",
                 (detail["submitted_at"], score, 1 if passed else 0,
                  json.dumps(detail, ensure_ascii=False), attempt_id))
    conn.commit()
    if passed:
        _write_records(conn, attempt, exam, spec, score, detail["submitted_at"])
    return detail


def get_attempt(conn, attempt_id: int) -> Dict:
    row = query_one(conn, """SELECT a.*, u.name AS user_name, u.post, u.team, e.title AS exam_title
        FROM attempts a JOIN users u ON u.id=a.user_id JOIN exams e ON e.id=a.exam_id WHERE a.id=?""", (attempt_id,))
    if not row:
        raise ExamError("答题记录不存在", code=404)
    out = dict(row)
    out["detail"] = json_load(out["detail"], {})
    out["submitted"] = bool(out["submitted_at"])
    return out