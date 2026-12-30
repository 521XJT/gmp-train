# -*- coding: utf-8 -*-
import json
from datetime import datetime, timedelta

from app.db import json_load, query, query_one
from app.services.exam_builder import build_exam, exam_questions
from app.services.grader import _grade_one, start_attempt, submit_attempt
from tests.conftest import doc_id_by_version


def make_exam(conn, doc_id, counts=None, seed="test-exam"):
    spec = {"doc_ids": [doc_id], "counts": counts or {"judge": 4, "single": 2, "multi": 2},
            "difficulty_mix": {"easy": 0.3, "mid": 0.5, "hard": 0.2},
            "pass_score": 80, "duration_min": 20}
    return build_exam(conn, spec, seed=seed)


def answers_all_correct(conn, exam_id):
    rows = query(conn, """SELECT q.id, q.qtype, q.answer FROM exam_items i JOIN questions q ON q.id=i.question_id
        WHERE i.exam_id=?""", (exam_id,))
    out = {}
    for q in rows:
        out[str(q["id"])] = json_load(q["answer"], []) if q["qtype"] == "multi" else int(q["answer"])
    return out


def test_shortage_should_return_409(client, demo):
    doc_id = doc_id_by_version(demo, "3.2")
    r = client.post("/api/exam", json={"doc_ids": [doc_id], "counts": {"judge": 200, "single": 0, "multi": 0}})
    assert r.status_code == 409
    assert "缺" in r.json()["message"]


def test_exam_should_not_repeat_question(demo):
    exam = make_exam(demo, doc_id_by_version(demo, "3.2"))
    rows = query(demo, "SELECT question_id FROM exam_items WHERE exam_id=?", (exam["exam_id"],))
    ids = [r["question_id"] for r in rows]
    assert len(ids) == len(set(ids))


def test_same_clause_questions_should_not_be_adjacent(demo):
    exam = make_exam(demo, doc_id_by_version(demo, "3.2"))
    rows = query(demo, """SELECT q.clause_id FROM exam_items i JOIN questions q ON q.id=i.question_id
        WHERE i.exam_id=? ORDER BY i.seq""", (exam["exam_id"],))
    ids = [r["clause_id"] for r in rows]
    assert all(a != b for a, b in zip(ids, ids[1:]))


def test_multi_leak_should_get_half_score():
    q = {"qtype": "multi", "options": json.dumps(["A", "B", "C", "D"]), "answer": json.dumps([0, 1, 2])}
    res = _grade_one(q, [0, 1])
    assert res["earned"] == 1.5
    assert res["partial"] is True


def test_multi_wrong_choice_should_get_zero():
    q = {"qtype": "multi", "options": json.dumps(["A", "B", "C", "D"]), "answer": json.dumps([0, 1])}
    res = _grade_one(q, [0, 3])
    assert res["earned"] == 0


def test_duplicate_submit_should_be_idempotent(demo):
    exam = make_exam(demo, doc_id_by_version(demo, "3.2"))
    started = start_attempt(demo, exam["exam_id"], 5)
    first = submit_attempt(demo, started["attempt_id"], {})
    second = submit_attempt(demo, started["attempt_id"], {})
    assert second["idempotent"] is True
    assert second["score"] == first["score"]


def test_timeout_unanswered_should_be_wrong_and_flagged(demo):
    exam = make_exam(demo, doc_id_by_version(demo, "3.2"))
    old = datetime.now() - timedelta(hours=2)
    cur = demo.execute("INSERT INTO attempts(exam_id,user_id,started_at,detail) VALUES(?,?,?,?)",
                       (exam["exam_id"], 5, old.isoformat(timespec="seconds"), "{}"))
    aid = cur.lastrowid
    demo.commit()
    detail = submit_attempt(demo, aid, {})
    assert detail["timeout"] == 1
    assert len(detail["wrong"]) == detail["total"]


def test_pass_should_write_records_with_version(demo):
    doc_id = doc_id_by_version(demo, "3.2")
    exam = make_exam(demo, doc_id, counts={"judge": 2, "single": 1, "multi": 1}, seed="pass-exam")
    started = start_attempt(demo, exam["exam_id"], 8)
    detail = submit_attempt(demo, started["attempt_id"], answers_all_correct(demo, exam["exam_id"]))
    assert detail["score"] == 100.0
    rec = query_one(demo, "SELECT * FROM records WHERE attempt_id=?", (started["attempt_id"],))
    assert rec is not None
    assert rec["doc_version"] == "3.2"
    assert rec["passed"] == 1


def test_fail_should_not_write_records(demo):
    doc_id = doc_id_by_version(demo, "3.2")
    exam = make_exam(demo, doc_id, counts={"judge": 2, "single": 1, "multi": 1}, seed="fail-exam")
    started = start_attempt(demo, exam["exam_id"], 9)
    detail = submit_attempt(demo, started["attempt_id"], {})
    assert detail["passed"] is False
    assert query_one(demo, "SELECT * FROM records WHERE attempt_id=?", (started["attempt_id"],)) is None


def test_exam_response_should_not_include_answer(demo):
    exam = make_exam(demo, doc_id_by_version(demo, "3.2"))
    items = exam_questions(demo, exam["exam_id"])
    assert all("answer" not in q for q in items)
    assert all("quote" not in q for q in items)