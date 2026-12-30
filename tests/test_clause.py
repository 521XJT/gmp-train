# -*- coding: utf-8 -*-
import io
import os

import pytest

from app.config import SAMPLE_DIR
from app.services.clause_parser import normalize_text, parse_clauses
from app.services.doc_parser import DocParseError, parse_bytes, parse_file


def blocks(lines):
    return [{"ord": i, "kind": "para", "text": t, "page": 1} for i, t in enumerate(lines)]


def test_subitem_should_belong_to_previous_clause():
    cs = parse_clauses(blocks([
        "第四条 文件的审核与批准：管理规程由 QA 审核、质量负责人批准。",
        "（一）管理规程由 QA 审核。",
        "（二）操作规程由部门负责人审核。",
        "第五条 文件的发放：受控文件应当加盖受控章。",
    ]))
    nos = [c.no for c in cs]
    assert "第四条" in nos
    assert "第四条（一）" in nos
    assert "第四条（二）" in nos
    assert [c.no for c in cs if c.no.startswith("第五条")] == ["第五条"]


def test_cross_page_paragraph_should_merge_without_losing_text():
    cs = parse_clauses(blocks(["4.1 清场应当包括物料清理、文件清理与", "设备清洁，跨页后正文仍然完整。", "4.2 清场有效期是 7 天。"]))
    assert "设备清洁" in cs[0].text
    assert "跨页后正文仍然完整" in cs[0].text


def test_table_cell_with_shall_should_be_tagged():
    import docx
    document = docx.Document()
    document.add_paragraph("2.1 清场职责如下。")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "岗位"
    table.cell(0, 1).text = "要求"
    table.cell(1, 0).text = "操作人员"
    table.cell(1, 1).text = "应当填写清场记录"
    buf = io.BytesIO()
    document.save(buf)
    parsed = parse_bytes(buf.getvalue(), "表格样例.docx")
    cs = parse_clauses(parsed.blocks)
    assert any("shall" in c.kinds for c in cs)
    assert any("应当填写清场记录" in c.text for c in cs)


def test_plain_text_fallback_should_mark_unparsed():
    cs = parse_clauses(blocks(["这是一段没有任何编号的正文，长度足够形成条款。", "这是第二段正文，同样没有编号，但必须显式标明兜底。"]))
    assert len(cs) >= 2
    assert all(c.unparsed == 1 for c in cs)
    assert cs[0].no == "段1"


def test_clause_text_should_be_verbatim_and_offsets_reversible():
    parsed = parse_file(str(SAMPLE_DIR / "SOP-QA-012_偏差处理管理规程_V3.2.docx"))
    cs = parse_clauses(parsed.blocks)
    doc_norm = "".join(c.text_norm for c in cs)
    for c in cs[:20]:
        assert doc_norm[c.start_off:c.end_off] == c.text_norm
        assert len(c.text_norm) == c.end_off - c.start_off


def test_short_heading_fragment_should_merge_into_next_clause():
    cs = parse_clauses(blocks(["1.1 简述", "1.2 这是第一条完整条款，包含足够多的汉字。"]))
    assert [c.no for c in cs] == ["1.2"]
    assert "简述" in cs[0].text


def test_encrypted_pdf_should_raise_doc_parse_error(tmp_path):
    import pymupdf as fitz
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "encrypted sample text for gmp train")
    path = tmp_path / "encrypted.pdf"
    doc.save(str(path), encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="user")
    doc.close()
    with pytest.raises(DocParseError) as exc:
        parse_file(str(path))
    assert "加密" in exc.value.message


def test_encrypted_pdf_http_should_return_422(client, tmp_path):
    import pymupdf as fitz
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "encrypted sample text for http")
    path = tmp_path / "enc.pdf"
    doc.save(str(path), encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="user")
    doc.close()
    with open(path, "rb") as f:
        r = client.post("/api/docs/upload", files={"file": ("enc.pdf", f, "application/pdf")})
    assert r.status_code == 422
    assert "加密" in r.json()["detail"]


def test_duplicate_upload_should_not_create_second_doc(client, clean):
    import docx
    document = docx.Document()
    document.add_paragraph("1.1 本文件用于测试重复上传，内容唯一。")
    document.add_paragraph("2.1 记录应当保存 5 年。")
    buf = io.BytesIO()
    document.save(buf)
    data = buf.getvalue()
    first = client.post("/api/docs/upload", files={"file": ("重复上传样例.docx", data, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
    assert first.status_code == 200
    assert first.json()["duplicated"] is False
    second = client.post("/api/docs/upload", files={"file": ("重复上传样例.docx", data, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
    assert second.status_code == 200
    assert second.json()["duplicated"] is True
    assert second.json()["doc_id"] == first.json()["doc_id"]