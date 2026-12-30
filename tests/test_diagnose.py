# -*- coding: utf-8 -*-
"""真实排版回归样例 + 切分诊断页测试。"""
import json
from pathlib import Path

from app.config import SAMPLE_DIR
from app.db import query_one
from app.services.clause_parser import normalize_text, parse_clauses
from app.services.doc_diagnostics import diagnose_doc
from app.services.doc_parser import parse_file

REG = SAMPLE_DIR / "regression"


def _parse(name):
    parsed = parse_file(str(REG / name), name)
    clauses = parse_clauses(parsed.blocks)
    return parsed, clauses


def test_regression_samples_should_exist_and_parse_without_offset_loss():
    files = sorted(REG.glob("*"))
    assert len(files) >= 6
    for f in files:
        parsed, clauses = _parse(f.name)
        assert clauses, f.name
        doc_norm = "".join(c.text_norm for c in clauses)
        assert all(doc_norm[c.start_off:c.end_off] == c.text_norm for c in clauses), f.name
        nos = [c.no for c in clauses]
        assert len(nos) == len(set(nos)), f"{f.name} 出现重复条款号"


def test_spaced_tiao_and_multilevel_should_be_recognized():
    _, clauses = _parse("REG-101_多级编号_示例.docx")
    nos = [c.no for c in clauses]
    assert "第1条" in nos
    assert "5.1.1" in nos
    assert "5.2（1）" in nos
    assert "5.2（2）" in nos
    assert any("第 1 条" in c.text for c in clauses)


def test_table_should_attach_to_next_clause_and_keep_shall():
    _, clauses = _parse("REG-103_职责表_示例.docx")
    target = next(c for c in clauses if c.no == "3.1")
    assert "应当填写清场记录" in target.text
    assert "shall" in target.kinds


def test_pdf_repeated_header_footer_should_be_removed():
    parsed, clauses = _parse("REG-104_跨页页眉_示例.pdf")
    assert "示例页眉" not in parsed.text
    assert "内部资料" not in parsed.text
    assert len(clauses) >= 3


def test_plain_text_fallback_should_mark_unparsed():
    _, clauses = _parse("REG-102_无编号段落_示例.txt")
    assert len(clauses) == 3
    assert all(c.unparsed == 1 for c in clauses)
    assert clauses[0].no == "段1"


def test_toc_and_chapter_should_not_stick_to_clause_body():
    _, clauses = _parse("REG-106_目录与元数据_示例.txt")
    assert all("........" not in c.text for c in clauses)
    assert all(not c.text.strip().startswith("目录") for c in clauses)
    assert clauses[0].no == "第1条"


def test_numeric_subitems_should_belong_to_previous_clause():
    _, clauses = _parse("REG-105_混合编号_示例.docx")
    nos = [c.no for c in clauses]
    assert "5.1（1）" in nos
    assert "5.1（2）" in nos


def test_diagnose_demo_doc_should_pass_reverse_check(demo):
    doc_id = query_one(demo, "SELECT id FROM docs WHERE code='SOP-QA-012' AND version='3.2'")["id"]
    r = diagnose_doc(demo, doc_id)
    assert r["status"] in ("ok", "attention")
    assert r["stats"]["reverse_failed"] == 0
    assert r["stats"]["clauses_reparsed"] >= 30
    assert r["excluded"]
    assert r["kinds_stat"]


def test_diagnose_api_and_page_should_work(client, demo):
    doc_id = query_one(demo, "SELECT id FROM docs WHERE code='SOP-QA-012' AND version='3.2'")["id"]
    api = client.get(f"/api/docs/{doc_id}/diagnose")
    assert api.status_code == 200
    data = api.json()
    assert data["source"]["exists"] is True
    assert data["stats"]["reverse_failed"] == 0
    page = client.get(f"/docs/diagnose?doc_id={doc_id}")
    assert page.status_code == 200
    assert "切分诊断" in page.text
    assert "diag-doc" in page.text


def test_diagnose_missing_source_should_fail_explicitly(demo):
    from datetime import datetime
    cur = demo.execute("""INSERT INTO docs(code,title,version,effective_date,source_path,sha256,clause_count,created_at)
        VALUES('REG-MISS','缺源文件','1.0','2026-01-01','C:/not/exists/REG-MISS.docx','',0,?)""",
        (datetime.now().isoformat(timespec="seconds"),))
    doc_id = cur.lastrowid
    demo.commit()
    r = diagnose_doc(demo, doc_id)
    assert r["status"] == "failed"
    assert r["source"]["exists"] is False
    assert "源文件不存在" in r["issues"][0]["message"]
    demo.execute("DELETE FROM docs WHERE id=?", (doc_id,))
    demo.commit()


def test_diagnose_should_flag_quote_text_mismatch_if_db_is_stale(demo):
    doc_id = query_one(demo, "SELECT id FROM docs WHERE code='SOP-QA-012' AND version='3.2'")["id"]
    first = query_one(demo, "SELECT * FROM clauses WHERE doc_id=? ORDER BY id LIMIT 1", (doc_id,))
    old = first["text"]
    demo.execute("UPDATE clauses SET text=? WHERE id=?", (old + "（旧版残留）", first["id"]))
    demo.execute("UPDATE clauses SET text_norm=? WHERE id=?", (normalize_text(old + "（旧版残留）"), first["id"]))
    demo.commit()
    r = diagnose_doc(demo, doc_id)
    messages = " ".join(i["message"] for i in r["issues"])
    assert "不一致" in messages
    demo.execute("UPDATE clauses SET text=?, text_norm=? WHERE id=?", (old, normalize_text(old), first["id"]))
    demo.commit()