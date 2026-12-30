# -*- coding: utf-8 -*-
from pathlib import Path


def test_search_api_should_find_clause_across_files(client, demo):
    r = client.get("/api/search?q=清场有效期")
    assert r.status_code == 200
    d = r.json()
    assert d["total"] >= 1
    assert any("清场" in x["doc_title"] for x in d["items"])
    assert d["items"][0]["no"] == "4.6"


def test_search_page_should_render(client, demo):
    r = client.get("/search?q=偏差")
    assert r.status_code == 200
    assert "全局条款搜索" in r.text
    assert "search-results" in r.text


def test_search_empty_should_return_zero(client, demo):
    d = client.get("/api/search?q=").json()
    assert d["total"] == 0 and d["items"] == []


def test_dashboard_should_show_todo(client, demo):
    r = client.get("/dashboard")
    assert r.status_code == 200
    assert "今日待办" in r.text
    assert "待复核题" in r.text
    assert "草稿题" in r.text


def test_sidebar_should_be_fixed_in_css():
    css = Path("static/app.css").read_text(encoding="utf-8")
    assert "position: fixed" in css
    assert "margin-left: 220px" in css
    assert "top-search" in css