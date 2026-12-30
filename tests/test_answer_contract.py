# -*- coding: utf-8 -*-
from app.services.answer_contract import general, notice, qa_response, validate


def _source():
    return {"doc_title": "偏差处理管理规程", "version": "3.3", "no": "7.1",
            "text": "偏差相关记录应当保存 6 年。", "score": 0.8}


def test_course_paragraph_with_valid_citation_should_be_supported():
    r = validate({"reply": "答", "sources": [_source()],
                  "paragraphs": [{"kind": "course", "text": "偏差相关记录应当保存 6 年。", "citations": [1]}]})
    assert r["supported"] is True
    assert r["paragraphs"][0]["citations"] == [1]


def test_invalid_citation_should_fail_contract():
    r = validate({"reply": "答", "sources": [_source()],
                  "paragraphs": [{"kind": "course", "text": "x", "citations": [9]}]})
    assert r["supported"] is False
    assert r["contract_errors"]


def test_general_paragraph_should_be_supported_without_citation():
    r = general("当前题库 100 分。")
    assert r["supported"] is True
    assert r["paragraphs"][0]["kind"] == "general"
    assert r["paragraphs"][0]["citations"] == []


def test_notice_should_be_explicitly_unsupported():
    r = notice("这份文件里没有写这一条。")
    assert r["supported"] is False
    assert r["paragraphs"][0]["kind"] == "notice"


def test_qa_response_should_turn_quote_into_course_paragraph():
    r = qa_response({"answer": "根据《偏差处理管理规程》3.3 7.1：偏差相关记录应当保存 6 年。",
                     "sources": [_source()], "refused": 0, "quote": "偏差相关记录应当保存 6 年。",
                     "score": 0.8})
    assert r["supported"] is True
    assert r["paragraphs"][0]["kind"] == "course"
    assert r["paragraphs"][0]["citations"] == [1]