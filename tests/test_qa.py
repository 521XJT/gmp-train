# -*- coding: utf-8 -*-
import json
from pathlib import Path

from app.services.qa_engine import answer_question

CASES = json.loads((Path(__file__).parent / "qa_cases.json").read_text(encoding="utf-8"))


def test_qa_regression_should_pass_at_least_18(demo):
    passed = 0
    rows = []
    for case in CASES:
        r = answer_question(demo, case["q"])
        if case.get("expect_refused"):
            ok = bool(r["refused"])
        else:
            ok = (not r["refused"]) and any(s["no"] == case.get("expect_clause_no") for s in r["sources"][:1])
        rows.append((case["q"], ok, r["score"], r["sources"][0]["no"] if r["sources"] else ""))
        passed += 1 if ok else 0
    print("\n问答回归：")
    for row in rows:
        print("  ", "PASS" if row[1] else "FAIL", row[0], row[2], row[3])
    assert passed >= 18


def test_all_refusal_cases_should_refuse(demo):
    refused = [c for c in CASES if c.get("expect_refused")]
    assert len(refused) >= 5
    for case in refused:
        r = answer_question(demo, case["q"])
        assert r["refused"] == 1
        assert "没有写" in r["answer"]


def test_positive_answer_should_carry_clause_no(demo):
    r = answer_question(demo, "偏差记录保存多久")
    assert r["refused"] == 0
    assert "7.1" in r["answer"]
    assert r["sources"][0]["no"] == "7.1"


def test_qa_logs_should_be_written(demo):
    before = demo.execute("SELECT COUNT(*) c FROM qa_logs").fetchone()["c"]
    answer_question(demo, "清场有效期是多久")
    after = demo.execute("SELECT COUNT(*) c FROM qa_logs").fetchone()["c"]
    assert after == before + 1