# -*- coding: utf-8 -*-
from app.services.guardrails import is_off_topic


def test_off_topic_should_be_detected_before_retrieval():
    for q in ["推荐今晚吃什么", "明天股票涨不涨", "帮我写一篇小说", "今晚有足球吗"]:
        assert is_off_topic(q), q


def test_gmp_questions_should_not_be_off_topic():
    for q in ["偏差记录保存多久", "清场有效期是多久", "v3.2 到 v3.3 改了什么"]:
        assert not is_off_topic(q), q


def test_agent_should_refuse_off_topic_with_notice(client, demo):
    r = client.post("/api/agent/chat", json={"message": "推荐今晚吃什么"})
    assert r.status_code == 200
    d = r.json()
    assert d["intent"] == "out_of_scope"
    assert d["supported"] is False
    assert d["paragraphs"][0]["kind"] == "notice"
    assert d.get("sources", []) == []


def test_agent_qa_should_return_course_paragraph_with_citation(client, demo):
    r = client.post("/api/agent/chat", json={"message": "偏差记录保存多久"})
    d = r.json()
    assert d["supported"] is True
    assert d["paragraphs"][0]["kind"] == "course"
    assert d["paragraphs"][0]["citations"] == [1]
    assert d["sources"][0]["no"] == "7.1"