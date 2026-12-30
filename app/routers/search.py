# -*- coding: utf-8 -*-
"""全局条款搜索：跨文件找条款，不只看当前文件。"""
from fastapi import APIRouter, Depends, Query
from sqlite3 import Connection

from ..db import get_db, json_load, query
from ..services.clause_parser import normalize_text
from ..services.qa_engine import tokenize

router = APIRouter(prefix="/api", tags=["search"])


@router.get("/search")
def search(q: str = Query(""), limit: int = 20, conn: Connection = Depends(get_db)):
    text = (q or "").strip()
    if not text:
        return {"total": 0, "items": [], "q": text}
    qn = normalize_text(text)
    terms = [t for t in dict.fromkeys(tokenize(text)) if len(t) > 1 or t.isdigit()]
    rows = query(conn, """SELECT c.*, d.title AS doc_title, d.version AS doc_version, d.code AS doc_code,
        d.is_current FROM clauses c JOIN docs d ON d.id=c.doc_id ORDER BY d.is_current DESC, c.id""")
    items = []
    for r in rows:
        c = dict(r)
        score = 0
        if qn and qn in c["text_norm"]:
            score += 10
        if qn and qn in normalize_text(c["heading"]):
            score += 6
        if qn and (qn in normalize_text(c["no"]) or qn in normalize_text(c["doc_title"])):
            score += 4
        matched = sum(1 for t in terms if t in c["text_norm"])
        score += matched * 2
        if c["is_current"]:
            score += 1
        if score <= 1:
            continue
        items.append({
            "clause_id": c["id"], "doc_id": c["doc_id"], "doc_title": c["doc_title"],
            "doc_code": c["doc_code"], "version": c["doc_version"], "no": c["no"],
            "heading": c["heading"], "text": c["text"], "kinds": json_load(c["kinds"], []),
            "score": score, "is_current": c["is_current"],
        })
    items.sort(key=lambda x: (-x["score"], x["doc_id"], x["clause_id"]))
    return {"total": len(items), "items": items[:max(1, min(limit, 100))], "q": text}