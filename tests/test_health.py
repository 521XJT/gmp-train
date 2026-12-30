# -*- coding: utf-8 -*-
from app.db import TABLES, connect


def test_health_should_return_ok(client):
    r = client.get("/health")
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert data["db"] == "ok"
    assert "clause_count" in data


def test_nine_tables_should_exist():
    conn = connect()
    names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()
    for t in TABLES:
        assert t in names


def test_empty_index_should_return_200(client, clean):
    r = client.get("/")
    assert r.status_code == 200
    assert "药培通" in r.text
    assert "智能体" in r.text