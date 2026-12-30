# -*- coding: utf-8 -*-
from app.db import query, query_one
from app.services.version_diff import align_docs, apply_review, impacted_employees
from tests.conftest import doc_id_by_version


def test_v32_v33_diff_should_be_exactly_expected(demo):
    base = doc_id_by_version(demo, "3.2")
    new = doc_id_by_version(demo, "3.3")
    r = align_docs(demo, base, new)
    assert r["stat"] == {"added": 1, "removed": 1, "changed": 4, "moved": 5, "unchanged": 27}
    changed = {c["new_no"] for c in r["changes"] if c["type"] == "changed"}
    assert changed == {"5.2", "5.4", "5.5", "7.1"}
    added = [c for c in r["changes"] if c["type"] == "added"]
    assert added[0]["new_no"] == "5.11"
    removed = [c for c in r["changes"] if c["type"] == "removed"]
    assert removed[0]["old_no"] == "5.6"


def test_numeric_change_should_be_in_summary(demo):
    base = doc_id_by_version(demo, "3.2")
    new = doc_id_by_version(demo, "3.3")
    r = align_docs(demo, base, new)
    by = {c["new_no"]: c for c in r["changes"] if c["type"] == "changed"}
    assert "24" in by["5.4"]["summary"] and "12" in by["5.4"]["summary"]
    assert "5" in by["7.1"]["summary"] and "6" in by["7.1"]["summary"]


def test_moved_should_keep_content_and_not_mark_red(demo):
    base = doc_id_by_version(demo, "3.2")
    new = doc_id_by_version(demo, "3.3")
    r = align_docs(demo, base, new)
    moved = {(c["old_no"], c["new_no"]) for c in r["changes"] if c["type"] == "moved"}
    assert ("5.7", "5.6") in moved
    assert ("5.11", "5.10") in moved
    old5_7 = query_one(demo, "SELECT id FROM clauses WHERE doc_id=? AND no='5.7'", (base,))
    rows = query(demo, "SELECT status FROM questions WHERE clause_id=?", (old5_7["id"],))
    assert rows and all(r["status"] != "needs_review" for r in rows)


def test_apply_review_should_be_idempotent_and_explain_reason(demo):
    base = doc_id_by_version(demo, "3.2")
    new = doc_id_by_version(demo, "3.3")
    aligned = align_docs(demo, base, new)
    for c in aligned["changes"]:
        if c["type"] in ("changed", "removed") and c["old_id"]:
            demo.execute("UPDATE questions SET status='ok', review_reason='' WHERE clause_id=?", (c["old_id"],))
    demo.commit()
    first = apply_review(demo, base, new)
    second = apply_review(demo, base, new)
    assert len(first["marked_questions"]) >= 8
    assert len(second["marked_questions"]) == 0
    needs = demo.execute("SELECT COUNT(*) c FROM questions WHERE status='needs_review'").fetchone()["c"]
    assert needs == len(first["marked_questions"])
    reasons = {m["clause_no"]: m["reason"] for m in first["marked_questions"]}
    assert "24" in reasons["5.4"] and "12" in reasons["5.4"]
    assert "5" in reasons["7.1"] and "6" in reasons["7.1"]


def test_impacted_employees_should_only_count_old_pass_new_not_pass(demo):
    base = doc_id_by_version(demo, "3.2")
    new = doc_id_by_version(demo, "3.3")
    impacted = impacted_employees(demo, base, new)
    assert len(impacted) == 30
    assert all(u["last_version"] == "3.2" for u in impacted)
    names = {u["user"] for u in impacted}
    assert "陈偏差" in names


def test_changed_clause_questions_should_be_marked_needs_review(demo):
    base = doc_id_by_version(demo, "3.2")
    new = doc_id_by_version(demo, "3.3")
    apply_review(demo, base, new)
    for no in ("5.2", "5.4", "5.5", "7.1"):
        clause = query_one(demo, "SELECT id FROM clauses WHERE doc_id=? AND no=?", (base, no))
        rows = query(demo, "SELECT status FROM questions WHERE clause_id=?", (clause["id"],))
        assert rows and all(r["status"] == "needs_review" for r in rows)
        for r in rows:
            pass