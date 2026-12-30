# -*- coding: utf-8 -*-
PAGES = [
    ("/", "药培通智能体"),
    ("/dashboard", "文件改了，题没改"),
    ("/docs", "文件与条款"),
    ("/bank", "题库工厂"),
    ("/exam", "在线考核"),
    ("/records", "学情与培训台账"),
    ("/qa", "知识库问答"),
]


def test_all_pages_should_return_200(client, demo):
    for path, keyword in PAGES:
        r = client.get(path)
        assert r.status_code == 200, path
        assert keyword in r.text, path


def test_pages_should_have_viewport_meta(client, demo):
    r = client.get("/")
    assert 'name="viewport"' in r.text
    assert "width=device-width" in r.text


def test_static_assets_should_return_200(client):
    assert client.get("/static/app.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/echarts.min.js").status_code == 200


def test_api_error_should_be_chinese(client, demo):
    r = client.get("/api/clauses/999999")
    assert r.status_code == 404
    assert "条款不存在" in r.json()["detail"]


def test_demo_reset_twice_should_return_same_counts(client, demo):
    a = client.post("/api/demo/reset").json()
    b = client.post("/api/demo/reset").json()
    assert a == b
    assert a["docs"] == 4
    assert a["attempts"] == 60
    assert a["review_needed"] == 10
    assert a["impacted"] == 30


def test_empty_index_should_not_crash(client, clean):
    r = client.get("/")
    assert r.status_code == 200
    assert "智能体" in r.text
    d = client.get("/dashboard")
    assert d.status_code == 200
    assert "暂无版本变更" in d.text