# -*- coding: utf-8 -*-
"""质量抽检页与 API 测试。"""
import io
from pathlib import Path

from openpyxl import load_workbook

from app.db import query_one
from app.services.quality_audit import build_quality, build_quality_report, qa_regression


def _doc_id(conn):
    return query_one(conn, "SELECT id FROM docs WHERE code='SOP-QA-012' AND version='3.2'")["id"]


def test_quality_overview_should_pass(demo):
    payload = build_quality(demo, _doc_id(demo), 10)
    assert payload["overview"]["bank_score"] >= 85
    assert payload["overview"]["qa_passed"] >= 18
    assert payload["overview"]["reverse_failed"] == 0
    assert payload["overview"]["defect_count"] == 0


def test_quality_sample_should_be_stratified(demo):
    payload = build_quality(demo, _doc_id(demo), 10)
    assert len(payload["sample"]) == 10
    for row in payload["sample"]:
        assert set(row["checks"]) == {
            "quote_substring", "options_unique", "no_above_all", "answer_in_options",
            "numeric_traceable", "multi_in_quote", "judge_mutation", "offset_reverse",
        }
        assert row["verdict"] in ("通过", "需复核")
    templates = {r["template"] for r in payload["sample"]}
    assert "judge_true" in templates and "single_number" in templates


def test_quality_full_sample_should_cover_more_than_40(demo):
    payload = build_quality(demo, _doc_id(demo), 0)
    assert len(payload["sample"]) >= 40


def test_quality_should_catch_bad_quote(demo):
    doc_id = _doc_id(demo)
    q = query_one(demo, "SELECT * FROM questions WHERE doc_id=? LIMIT 1", (doc_id,))
    old = q["quote"]
    demo.execute("UPDATE questions SET quote='这段文字绝对不在原文里' WHERE id=?", (q["id"],))
    demo.commit()
    payload = build_quality(demo, doc_id, 0)
    assert payload["overview"]["defect_count"] > 0
    assert any("quote" in " ".join(r["failed_checks"]) for r in payload["defects"])
    demo.execute("UPDATE questions SET quote=? WHERE id=?", (old, q["id"]))
    demo.commit()


def test_qa_regression_should_include_refusals(demo):
    qa = qa_regression(demo)
    assert qa["summary"]["total"] == 20
    assert qa["summary"]["passed"] >= 18
    assert qa["summary"]["refused"] >= 5


def test_quality_report_should_export_three_files(demo, tmp_path):
    result = build_quality_report(demo, _doc_id(demo), 10)
    for key in ("markdown", "json", "xlsx"):
        p = Path(result[key])
        assert p.exists() and p.stat().st_size > 0
    wb = load_workbook(result["xlsx"])
    assert {"总览", "题库抽检", "问答回归", "缺陷清单"} <= set(wb.sheetnames)
    text = Path(result["markdown"]).read_text(encoding="utf-8")
    assert "药培通质量抽检报告" in text
    assert "问答回归" in text


def test_quality_api_should_be_trainer_only(demo, client):
    doc_id = _doc_id(demo)
    trainee = query_one(demo, "SELECT id FROM users WHERE role='trainee' LIMIT 1")["id"]
    trainer = query_one(demo, "SELECT id FROM users WHERE role='trainer' LIMIT 1")["id"]
    assert client.get(f"/api/quality?doc_id={doc_id}", headers={"X-User-Id": str(trainee)}).status_code == 403
    r = client.get(f"/api/quality?doc_id={doc_id}&limit=5", headers={"X-User-Id": str(trainer)})
    assert r.status_code == 200
    assert r.json()["overview"]["bank_score"] >= 85


def test_quality_page_should_render(client, demo):
    r = client.get("/quality")
    assert r.status_code == 200
    assert "质量抽检" in r.text
    assert "q-doc" in r.text


def test_quality_export_api_should_return_xlsx(demo, client):
    doc_id = _doc_id(demo)
    trainer = query_one(demo, "SELECT id FROM users WHERE role='trainer' LIMIT 1")["id"]
    r = client.get(f"/api/quality/export?doc_id={doc_id}&limit=5", headers={"X-User-Id": str(trainer)})
    assert r.status_code == 200
    assert "spreadsheetml" in r.headers.get("content-type", "")