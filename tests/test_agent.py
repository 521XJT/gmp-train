# -*- coding: utf-8 -*-
"""智能体入口：查询、提案、确认执行与权限。"""
from app.db import query_one


def _uid(conn, role):
    return query_one(conn, "SELECT id FROM users WHERE role=? ORDER BY id LIMIT 1", (role,))["id"]


def _headers(conn, role):
    return {"X-User-Id": str(_uid(conn, role))}


def test_agent_page_should_be_root(client, demo):
    r = client.get("/")
    assert r.status_code == 200
    assert "药培通智能体" in r.text
    assert "agent-thread" in r.text


def test_dashboard_should_remain_available(client, demo):
    r = client.get("/dashboard")
    assert r.status_code == 200
    assert "文件改了，题没改" in r.text


def test_agent_help_should_list_capabilities(client, demo):
    r = client.post("/api/agent/chat", json={"message": "你能做什么？"}, headers=_headers(demo, "trainee"))
    assert r.status_code == 200
    d = r.json()
    assert d["intent"] == "help"
    assert len(d["cards"]) >= 3


def test_agent_should_answer_clause_question(client, demo):
    r = client.post("/api/agent/chat", json={"message": "偏差记录保存多久？"}, headers=_headers(demo, "trainee"))
    assert r.status_code == 200
    d = r.json()
    assert d["intent"] == "qa"
    assert "7.1" in d["reply"]
    assert d["sources"] and d["sources"][0]["no"] == "7.1"


def test_agent_should_summarize_quality(client, demo):
    r = client.post("/api/agent/chat", json={"message": "当前题库质量怎么样？"}, headers=_headers(demo, "trainer"))
    assert r.status_code == 200
    d = r.json()
    assert d["intent"] == "quality"
    assert any(c["label"] == "题库分" and float(c["value"]) == 100.0 for c in d["cards"])


def test_agent_should_summarize_version_diff(client, demo):
    r = client.post("/api/agent/chat", json={"message": "v3.2 到 v3.3 改了什么？"}, headers=_headers(demo, "trainer"))
    d = r.json()
    assert d["intent"] == "diff"
    assert any(c["label"] == "修改" and int(c["value"]) == 4 for c in d["cards"])


def test_trainee_write_intent_should_be_denied(client, demo):
    r = client.post("/api/agent/chat", json={"message": "帮我生成 20 道偏差处理题"}, headers=_headers(demo, "trainee"))
    d = r.json()
    assert d["mode"] == "answer"
    assert "不能" in d["reply"]
    assert not d.get("proposal")


def test_trainer_write_intent_should_return_proposal_and_execute(client, demo):
    r = client.post("/api/agent/chat", json={"message": "帮我生成 20 道偏差处理题"}, headers=_headers(demo, "trainer"))
    d = r.json()
    assert d["mode"] == "proposal"
    pid = d["proposal"]["id"]
    e = client.post("/api/agent/execute", json={"proposal_id": pid}, headers=_headers(demo, "trainer"))
    assert e.status_code == 200
    assert "已生成" in e.json()["reply"]


def test_unknown_proposal_should_fail_explicitly(client, demo):
    r = client.post("/api/agent/execute", json={"proposal_id": "not-exists"}, headers=_headers(demo, "admin"))
    assert r.status_code == 200
    assert r.json()["ok"] is False


def test_agent_status_should_return_cards(client, demo):
    r = client.post("/api/agent/chat", json={"message": "当前状态怎么样？"}, headers=_headers(demo, "trainee"))
    d = r.json()
    assert d["intent"] == "overview"
    assert len(d["cards"]) == 4

def test_cross_user_proposal_should_be_rejected(client, demo):
    r = client.post("/api/agent/chat", json={"message": "帮我生成 20 道偏差处理题"}, headers=_headers(demo, "trainer"))
    pid = r.json()["proposal"]["id"]
    e = client.post("/api/agent/execute", json={"proposal_id": pid}, headers=_headers(demo, "admin"))
    assert e.status_code == 200
    assert e.json()["ok"] is False


def test_expired_proposal_should_be_rejected(client, demo):
    from app.services.agent import PROPOSALS
    r = client.post("/api/agent/chat", json={"message": "帮我生成 20 道偏差处理题"}, headers=_headers(demo, "trainer"))
    pid = r.json()["proposal"]["id"]
    PROPOSALS[pid]["expires"] = 0
    e = client.post("/api/agent/execute", json={"proposal_id": pid}, headers=_headers(demo, "trainer"))
    assert e.json()["ok"] is False


def test_proposal_with_missing_doc_should_be_rejected(client, demo):
    from app.services.agent import PROPOSALS
    r = client.post("/api/agent/chat", json={"message": "帮我生成 20 道偏差处理题"}, headers=_headers(demo, "trainer"))
    pid = r.json()["proposal"]["id"]
    PROPOSALS[pid]["action"]["doc_id"] = 999999
    e = client.post("/api/agent/execute", json={"proposal_id": pid}, headers=_headers(demo, "trainer"))
    assert e.json()["ok"] is False
    assert "文件已不存在" in e.json()["reply"]
