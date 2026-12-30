# -*- coding: utf-8 -*-
from app.services.qa_engine import answer_question


def test_paraphrases_should_resolve_to_expected_clause(demo):
    cases = [
        ("记录能留多久", "7.1"),
        ("偏差记录保存几年", "7.1"),
        ("清场后多久能生产", "4.6"),
        ("重大偏差谁批", "5.5"),
    ]
    for q, expected in cases:
        r = answer_question(demo, q, log=False)
        assert not r["refused"], q
        assert r["sources"][0]["no"] == expected, (q, r["sources"][0]["no"])