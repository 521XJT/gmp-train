# -*- coding: utf-8 -*-
"""文件上传、解析、条款查询、版本对比接口。"""
import json
import re
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse
from sqlite3 import Connection

from ..config import MAX_FILE_BYTES, MAX_FILE_MB, UPLOAD_DIR
from ..db import get_db, insert, json_load, query, query_one
from ..models import DiffRequest
from ..services.clause_parser import KIND_RULES
from ..services.doc_diagnostics import diagnose_doc
from ..services.doc_parser import DocParseError, parse_bytes
from ..services.version_diff import align_docs, apply_review
from ..security import require_roles

router = APIRouter(prefix="/api", tags=["docs"])


def _safe_name(name: str) -> str:
    name = Path(name).name
    return re.sub(r"[^\w\u4e00-\u9fff\.\-]+", "_", name)


def _doc_out(d) -> dict:
    d = dict(d)
    return d


@router.post("/docs/upload")
async def upload_doc(file: UploadFile = File(...), conn: Connection = Depends(get_db),
                     user: dict = Depends(require_roles("trainer", "admin"))):
    chunks = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_FILE_BYTES:
            raise HTTPException(status_code=413, detail=f"文件超过 {MAX_FILE_MB}MB 上限")
        chunks.append(chunk)
    data = b"".join(chunks)
    try:
        parsed = parse_bytes(data, file.filename or "上传文件")
    except DocParseError as exc:
        raise HTTPException(status_code=exc.code, detail=exc.message)

    duplicated = query_one(conn, "SELECT * FROM docs WHERE sha256=?", (parsed.sha256,))
    if duplicated:
        return {"duplicated": True, "message": "该文件已上传过（sha256 相同），未重复建档",
                "doc_id": duplicated["id"], "clause_count": duplicated["clause_count"],
                "kinds_stat": {}, "unparsed_count": 0, "doc": dict(duplicated)}

    from ..services.clause_parser import ClauseParseError, parse_clauses
    try:
        drafts = parse_clauses(parsed.blocks)
    except ClauseParseError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if not drafts:
        raise HTTPException(status_code=422, detail="未能切出任何条款")

    safe = _safe_name(file.filename or "upload")
    path = UPLOAD_DIR / f"{parsed.sha256[:8]}_{safe}"
    path.write_bytes(data)
    now = datetime.now().isoformat(timespec="seconds")
    doc_id = insert(conn, """INSERT INTO docs(code,title,version,effective_date,source_path,sha256,
        clause_count,created_at,is_current) VALUES(?,?,?,?,?,?,?,?,1)""",
        (parsed.code, parsed.title, parsed.version, parsed.effective_date, str(path),
         parsed.sha256, len(drafts), now))
    if parsed.code:
        conn.execute("UPDATE docs SET is_current=0, replaced_by=? WHERE code=? AND id<>?",
                     (doc_id, parsed.code, doc_id))
    for c in drafts:
        insert(conn, """INSERT INTO clauses(doc_id,no,heading,text,text_norm,start_off,end_off,
            kinds,unparsed,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (doc_id, c.no, c.heading, c.text, c.text_norm, c.start_off, c.end_off,
             json.dumps(c.kinds, ensure_ascii=False), c.unparsed, now))
    actual = query_one(conn, "SELECT COUNT(*) c FROM clauses WHERE doc_id=?", (doc_id,))["c"]
    if actual != len(drafts):
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"条款入库数量不一致（期望 {len(drafts)}，实际 {actual}），已回滚")
    conn.commit()
    kinds_stat = {}
    unparsed = 0
    for c in drafts:
        for k in c.kinds:
            kinds_stat[k] = kinds_stat.get(k, 0) + 1
        unparsed += c.unparsed
    doc = query_one(conn, "SELECT * FROM docs WHERE id=?", (doc_id,))
    return {"duplicated": False, "doc_id": doc_id, "clause_count": len(drafts),
            "kinds_stat": kinds_stat, "unparsed_count": unparsed, "doc": dict(doc)}


@router.get("/docs")
def list_docs(conn: Connection = Depends(get_db)):
    rows = query(conn, """SELECT d.*, (SELECT COUNT(*) FROM questions q WHERE q.doc_id=d.id) AS question_count
        FROM docs d ORDER BY d.id DESC""")
    return {"items": [dict(r) for r in rows]}


@router.get("/docs/{doc_id}/clauses")
def list_clauses(doc_id: int, page: int = 1, size: int = 30, kind: str = "", q: str = "",
                 conn: Connection = Depends(get_db)):
    doc = query_one(conn, "SELECT * FROM docs WHERE id=?", (doc_id,))
    if not doc:
        raise HTTPException(status_code=404, detail="文件不存在")
    rows = [dict(r) for r in query(conn, "SELECT * FROM clauses WHERE doc_id=? ORDER BY id", (doc_id,))]
    if kind:
        rows = [r for r in rows if kind in json_load(r["kinds"], [])]
    if q:
        rows = [r for r in rows if q in r["text"] or q in r["no"]]
    total = len(rows)
    start = max(0, (page - 1) * size)
    items = rows[start:start + size]
    for it in items:
        it["kinds"] = json_load(it["kinds"], [])
    return {"total": total, "page": page, "size": size, "items": items, "doc": dict(doc)}


def _highlights(text: str) -> List[dict]:
    spans = []
    for kind, pattern in KIND_RULES:
        for m in pattern.finditer(text):
            if m.end() > m.start():
                spans.append({"start": m.start(), "end": m.end(), "kind": kind})
    spans.sort(key=lambda x: (x["start"], -(x["end"] - x["start"])))
    merged = []
    for s in spans:
        if merged and s["start"] < merged[-1]["end"]:
            if s["end"] > merged[-1]["end"]:
                merged[-1]["end"] = s["end"]
        else:
            merged.append(s)
    return merged


@router.get("/clauses/{clause_id}")
def get_clause(clause_id: int, conn: Connection = Depends(get_db)):
    row = query_one(conn, """SELECT c.*, d.title AS doc_title, d.version AS doc_version, d.code AS doc_code
        FROM clauses c JOIN docs d ON d.id=c.doc_id WHERE c.id=?""", (clause_id,))
    if not row:
        raise HTTPException(status_code=404, detail="条款不存在")
    out = dict(row)
    out["kinds"] = json_load(out["kinds"], [])
    out["highlights"] = _highlights(out["text"])
    return out


@router.get("/docs/{doc_id}/diagnose")
def diagnose(doc_id: int, conn: Connection = Depends(get_db)):
    try:
        return diagnose_doc(conn, doc_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/docs/{new_id}/diff")
def diff_new(new_id: int, req: DiffRequest, conn: Connection = Depends(get_db)):
    try:
        return align_docs(conn, req.base_id, new_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/docs/diff")
def diff_get(base: int = Query(...), new: int = Query(...), conn: Connection = Depends(get_db)):
    try:
        return align_docs(conn, base, new)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/docs/{new_id}/apply-review")
def do_apply_review(new_id: int, req: DiffRequest, conn: Connection = Depends(get_db),
                    user: dict = Depends(require_roles("trainer", "admin"))):
    try:
        return apply_review(conn, req.base_id, new_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/docs/{new_id}/apply-review-auto")
def do_apply_review_auto(new_id: int, conn: Connection = Depends(get_db),
                         user: dict = Depends(require_roles("trainer", "admin"))):
    new = query_one(conn, "SELECT * FROM docs WHERE id=?", (new_id,))
    if not new:
        raise HTTPException(status_code=404, detail="文件不存在")
    base = query_one(conn, "SELECT * FROM docs WHERE code=? AND id<>? ORDER BY id DESC LIMIT 1",
                     (new["code"], new_id))
    if not base:
        raise HTTPException(status_code=404, detail="没有可对比的旧版本")
    return apply_review(conn, base["id"], new_id)