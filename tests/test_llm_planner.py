# -*- coding: utf-8 -*-
"""可选 LLM planner：白名单、回退、参数约束。"""
import json

from app.services import llm_planner


def test_parse_plan_should_accept_fenced_json_and_clamp_limit():
    p = llm_planner.parse_plan('```json\n{"intent":"generate_bank","confidence":0.91,"limit":999,"doc_version":"3.2","reason":"ok"}\n```')
    assert p["intent"] == "generate_bank"
    assert p["limit"] == 100
    assert p["doc_version"] == "3.2"


def test_parse_plan_should_reject_unknown_intent_and_bad_json():
    assert llm_planner.parse_plan('{"intent":"drop_table","confidence":0.99}') is None
    assert llm_planner.parse_plan('not json') is None


def test_planner_should_fallback_to_rules_when_disabled(monkeypatch):
    monkeypatch.delenv("GMP_AGENT_LLM", raising=False)
    r = llm_planner.plan_intent("帮我处理一下")
    assert r["intent"] == "clarify"
    assert r["source"] == "rules"


def test_planner_should_use_llm_only_for_ambiguous_and_validate(monkeypatch):
    monkeypatch.setenv("GMP_AGENT_LLM", "on")
    monkeypatch.setenv("GMP_AGENT_LLM_MODE", "always")
    monkeypatch.setenv("GMP_LLM_KEY", "test-key")
    monkeypatch.setattr(llm_planner, "_call_llm",
                        lambda message: '{"intent":"quality","confidence":0.92,"reason":"题库质量"}')
    r = llm_planner.plan_intent("帮我处理一下")
    assert r["intent"] == "quality"
    assert r["source"] == "llm"


def test_planner_should_fallback_when_llm_returns_garbage(monkeypatch):
    monkeypatch.setenv("GMP_AGENT_LLM", "on")
    monkeypatch.setenv("GMP_AGENT_LLM_MODE", "always")
    monkeypatch.setenv("GMP_LLM_KEY", "test-key")
    monkeypatch.setattr(llm_planner, "_call_llm", lambda message: "【模型胡说】")
    r = llm_planner.plan_intent("帮我处理一下")
    assert r["source"] == "rules"
    assert r["intent"] == "clarify"
    assert "planner_error" in r