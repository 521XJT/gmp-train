# -*- coding: utf-8 -*-
import difflib
import json
import re

from app.db import json_load, query, query_one
from app.services.bank_score import score_bank
from app.services.clause_parser import normalize_text
from app.services.question_factory import generate_bank
from tests.conftest import doc_id_by_version


def test_v32_bank_should_have_at_least_40_questions(demo):
    doc_id = doc_id_by_version(demo, "3.2")
    n = query_one(demo, "SELECT COUNT(*) c FROM questions WHERE doc_id=?", (doc_id,))["c"]
    assert n >= 40


def test_v32_bank_should_cover_five_templates(demo):
    doc_id = doc_id_by_version(demo, "3.2")
    templates = {r["template"] for r in query(demo, "SELECT template FROM questions WHERE doc_id=?", (doc_id,))}
    assert {"judge_true", "judge_false", "single_number", "single_deadline", "single_approval", "multi_record"} <= templates


def test_bank_score_should_reach_85_and_traceability_full(demo):
    doc_id = doc_id_by_version(demo, "3.2")
    result = score_bank(demo, doc_id)
    assert result["score"] >= 85
    assert result["detail"]["traceability"] == 30


def test_judge_pair_should_not_count_as_repetition(demo):
    # 同一句原文的正误两面是刻意成对，重复度只看不同原文之间的撞车
    doc_id = doc_id_by_version(demo, "3.2")
    result = score_bank(demo, doc_id)
    assert result["detail"]["repetition"] == 10


def test_judge_false_should_change_only_one_place(demo):
    doc_id = doc_id_by_version(demo, "3.2")
    rows = query(demo, """SELECT q.* FROM questions q WHERE q.doc_id=? AND q.template='judge_false' LIMIT 1""", (doc_id,))
    q = dict(rows[0])
    changed = q["stem"].split("对照原文判断：", 1)[-1]
    ops = [o for o in difflib.SequenceMatcher(None, q["quote"], changed).get_opcodes() if o[0] != "equal"]
    assert len(ops) == 1


def test_numeric_single_answer_should_exist_in_quote(demo):
    doc_id = doc_id_by_version(demo, "3.2")
    rows = query(demo, "SELECT * FROM questions WHERE doc_id=? AND template='single_number'", (doc_id,))
    assert rows
    for q in rows:
        q = dict(q)
        opts = json_load(q["options"], [])
        ans = opts[int(q["answer"])]
        for num in re.findall(r"\d+(?:\.\d+)?", ans):
            assert num in q["quote"]


def test_options_should_be_unique_and_no_above_all(demo):
    doc_id = doc_id_by_version(demo, "3.2")
    for q in query(demo, "SELECT * FROM questions WHERE doc_id=?", (doc_id,)):
        opts = json_load(q["options"], [])
        assert len(opts) == len(set(opts))
        assert not any("以上都" in o for o in opts)


def test_multi_correct_options_should_all_be_in_quote(demo):
    doc_id = doc_id_by_version(demo, "3.2")
    for q in query(demo, "SELECT * FROM questions WHERE doc_id=? AND qtype='multi'", (doc_id,)):
        q = dict(q)
        opts = json_load(q["options"], [])
        ans = json.loads(q["answer"])
        assert ans
        for i in ans:
            assert normalize_text(opts[i]) in normalize_text(q["quote"])


def test_same_clause_should_have_at_most_two_questions(demo):
    doc_id = doc_id_by_version(demo, "3.2")
    rows = query(demo, "SELECT clause_id, COUNT(*) c FROM questions WHERE doc_id=? GROUP BY clause_id", (doc_id,))
    assert all(r["c"] <= 2 for r in rows)


def test_quote_not_substring_should_deduct_traceability(demo):
    doc_id = doc_id_by_version(demo, "3.2")
    before = score_bank(demo, doc_id)
    q = query_one(demo, "SELECT * FROM questions WHERE doc_id=? LIMIT 1", (doc_id,))
    old = q["quote"]
    demo.execute("UPDATE questions SET quote='这段文字不在原文里' WHERE id=?", (q["id"],))
    demo.commit()
    after = score_bank(demo, doc_id)
    demo.execute("UPDATE questions SET quote=? WHERE id=?", (old, q["id"]))
    demo.commit()
    assert after["detail"]["traceability"] < before["detail"]["traceability"]


def test_no_questions_should_score_below_85(demo):
    doc_id = doc_id_by_version(demo, "3.2")
    # 新建一个空文件，可考条款没有题
    from datetime import datetime
    cur = demo.execute("""INSERT INTO docs(code,title,version,effective_date,source_path,sha256,clause_count,created_at)
        VALUES('EMPTY-001','空题库文件','1.0','2026-01-01','','',0,?)""", (datetime.now().isoformat(timespec="seconds"),))
    empty_id = cur.lastrowid
    demo.commit()
    result = score_bank(demo, empty_id)
    assert result["score"] < 85
    demo.execute("DELETE FROM docs WHERE id=?", (empty_id,))
    demo.commit()


def test_generate_should_skip_instead_of_fabricate(demo):
    doc_id = doc_id_by_version(demo, "3.2")
    result = generate_bank(demo, doc_id, limit=10)
    # 已生成过的题干不会重复，全部跳过也不会硬造
    assert result["created"] == 0
    assert result["skipped"]


def test_patch_conflicting_answer_should_be_rejected(client, demo):
    doc_id = doc_id_by_version(demo, "3.2")
    q = dict(query_one(demo, "SELECT * FROM questions WHERE doc_id=? AND qtype='single' LIMIT 1", (doc_id,)))
    opts = json_load(q["options"], [])
    bad = next(i for i in range(len(opts)) if i != int(q["answer"]))
    r = client.patch(f"/api/questions/{q['id']}", json={"answer": bad})
    assert r.status_code == 400
    assert "拒绝保存" in r.text or "不在" in r.text


def test_illegal_status_transition_should_be_rejected(client, demo):
    doc_id = doc_id_by_version(demo, "3.2")
    q = dict(query_one(demo, "SELECT * FROM questions WHERE doc_id=? LIMIT 1", (doc_id,)))
    demo.execute("UPDATE questions SET status='draft' WHERE id=?", (q["id"],))
    demo.commit()
    r = client.post(f"/api/questions/{q['id']}/status", json={"status": "retired"})
    assert r.status_code == 400
    demo.execute("UPDATE questions SET status=? WHERE id=?", (q["status"], q["id"]))
    demo.commit()