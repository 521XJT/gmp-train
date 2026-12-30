# -*- coding: utf-8 -*-
"""语义意图回归：同一意图换说法也要能认出来。"""
import json
from pathlib import Path

from app.services.intent_router import extract_limit, route

CASES = json.loads((Path(__file__).parent.parent / "app" / "data" / "agent_intent_cases.json").read_text(encoding="utf-8"))


def test_intent_accuracy_should_be_at_least_90_percent():
    bad = []
    for case in CASES:
        r = route(case["message"])
        if r["intent"] != case["intent"]:
            bad.append((case["message"], case["intent"], r["intent"], r["confidence"]))
    accuracy = (len(CASES) - len(bad)) / len(CASES)
    print(f"\n意图回归：{len(CASES) - len(bad)}/{len(CASES)} = {accuracy:.1%}")
    for b in bad[:10]:
        print("  未命中", b)
    assert accuracy >= 0.9


def test_limit_should_be_extracted_from_chinese_and_arabic():
    assert extract_limit("帮我生成 20 道题") == 20
    assert extract_limit("给我来十道判断题") == 10
    assert extract_limit("加3道题") == 3
    assert extract_limit("随便来几道") == 20


def test_action_without_clear_intent_should_clarify():
    r = route("帮我处理一下")
    assert r["intent"] == "clarify"
    assert r["ambiguous"] is True