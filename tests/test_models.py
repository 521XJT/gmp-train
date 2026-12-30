# -*- coding: utf-8 -*-
"""模型接入测试：供应商清单、密钥掩码、保存/激活、未配置连接失败。"""
import json

from app.db import query_one


def _headers(conn, role="admin"):
    u = query_one(conn, "SELECT id FROM users WHERE role=? ORDER BY id LIMIT 1", (role,))
    return {"X-User-Id": str(u["id"])}


def test_providers_should_include_huawei_and_deepseek(client, demo):
    r = client.get("/api/models", headers=_headers(demo, "admin"))
    assert r.status_code == 200
    ids = [p["id"] for p in r.json()["providers"]]
    assert "deepseek" in ids and "huawei_maas" in ids


def test_trainee_should_not_access_models(client, demo):
    assert client.get("/api/models", headers=_headers(demo, "trainee")).status_code == 403


def test_save_key_should_be_masked_and_activatable(client, demo, monkeypatch, tmp_path):
    monkeypatch.setenv("GMP_MODEL_CONFIG", str(tmp_path / "model_config.json"))
    h = _headers(demo, "admin")
    r = client.post("/api/models/config", headers=h, json={
        "provider_id": "deepseek",
        "base_url": "https://api.deepseek.com/v1/chat/completions",
        "model": "deepseek-chat",
        "api_key": "sk-unit-test-123456",
    })
    assert r.status_code == 200
    body = r.json()
    deep = next(p for p in body["providers"] if p["id"] == "deepseek")
    assert deep["configured"] is True
    assert deep["key_masked"].endswith("3456")
    assert "sk-unit-test-123456" not in json.dumps(body, ensure_ascii=False)

    r2 = client.post("/api/models/active", headers=h, json={"provider_id": "deepseek"})
    assert r2.status_code == 200
    assert r2.json()["active"] == "deepseek"


def test_connection_without_key_should_fail(client, demo, monkeypatch, tmp_path):
    monkeypatch.setenv("GMP_MODEL_CONFIG", str(tmp_path / "empty.json"))
    r = client.post("/api/models/test", headers=_headers(demo, "admin"),
                    json={"provider_id": "custom"})
    assert r.status_code == 200
    assert r.json()["ok"] is False


def test_models_page_should_return_200(client):
    assert client.get("/models").status_code == 200