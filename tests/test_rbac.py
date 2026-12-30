# -*- coding: utf-8 -*-
"""RBAC：服务端接口按演示角色校验，前端入口另行隐藏。"""
import io

import docx

from app.db import query_one


def _uid(conn, role):
    return query_one(conn, "SELECT id FROM users WHERE role=? ORDER BY id LIMIT 1", (role,))["id"]


def _headers(conn, role):
    return {"X-User-Id": str(_uid(conn, role))}


def test_me_should_return_role(demo, client):
    h = _headers(demo, "trainee")
    r = client.get("/api/me", headers=h)
    assert r.status_code == 200
    assert r.json()["role"] == "trainee"


def test_trainee_should_not_generate_bank(demo, client):
    doc_id = query_one(demo, "SELECT id FROM docs WHERE code='SOP-QA-012' AND version='3.2'")["id"]
    r = client.post("/api/bank/generate", headers=_headers(demo, "trainee"),
                    json={"doc_id": doc_id, "limit": 5})
    assert r.status_code == 403
    assert "仅限" in r.json()["detail"]


def test_trainer_can_generate_bank(demo, client):
    doc_id = query_one(demo, "SELECT id FROM docs WHERE code='SOP-QA-012' AND version='3.2'")["id"]
    r = client.post("/api/bank/generate", headers=_headers(demo, "trainer"),
                    json={"doc_id": doc_id, "limit": 5})
    assert r.status_code == 200


def test_trainee_should_not_upload_doc(demo, client):
    document = docx.Document()
    document.add_paragraph("1.1 权限测试文件，内容唯一。")
    buf = io.BytesIO()
    document.save(buf)
    r = client.post("/api/docs/upload", headers=_headers(demo, "trainee"),
                    files={"file": ("rbac-test.docx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
    assert r.status_code == 403


def test_trainee_should_not_read_records(demo, client):
    assert client.get("/api/records", headers=_headers(demo, "trainee")).status_code == 403
    assert client.get("/api/records", headers=_headers(demo, "trainer")).status_code == 200


def test_only_admin_can_reset_demo(demo, client):
    assert client.post("/api/demo/reset", headers=_headers(demo, "trainer")).status_code == 403
    r = client.post("/api/demo/reset", headers=_headers(demo, "admin"))
    assert r.status_code == 200
    assert r.json()["docs"] == 4


def test_no_header_should_be_backward_compatible_admin(demo, client):
    assert client.get("/api/records").status_code == 200


def test_invalid_user_header_should_be_rejected(client):
    r = client.get("/api/me", headers={"X-User-Id": "999999"})
    assert r.status_code == 401
    assert "不存在" in r.json()["detail"]