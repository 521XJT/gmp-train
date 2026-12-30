# -*- coding: utf-8 -*-
"""题库接口：生成、筛选、编辑校验、状态流转、导出。"""
import json
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlite3 import Connection

from ..db import get_db, json_load, query, query_one
from ..models import GenerateRequest, QuestionPatch, StatusRequest
from ..services.bank_score import score_bank
from ..services.clause_parser import normalize_text
from ..services.question_factory import generate_bank
from ..security import require_roles

router = APIRouter(prefix="/api", tags=["bank"])

ALLOWED_TRANSITIONS = {("draft", "ok"), ("draft", "needs_review"), ("needs_review", "ok"),
                       ("needs_review", "draft"), ("ok", "retired")}


def _validate_question(q: dict, clause: dict) -> Optional[str]:
    opts = q["options"] if isinstance(q["options"], list) else json_load(q["options"], [])
    if not opts:
        return "选项不能为空"
    if len(set(opts)) != len(opts):
        return "选项有重复"
    if any("以上都" in str(o) for o in opts):
        return "不允许使用「以上都对/以上都不对」"
    if not q["quote"] or normalize_text(q["quote"]) not in clause["text_norm"]:
        return "quote 不是条款原文的连续子串，拒绝保存"
    ans = q["answer"]
    if q["qtype"] == "multi":
        try:
            idxs = json.loads(ans) if isinstance(ans, str) else ans
            idxs = [int(i) for i in idxs]
        except (ValueError, TypeError):
            return "多选题答案必须是下标数组"
        if not idxs or any(i < 0 or i >= len(opts) for i in idxs):
            return "多选题答案下标越界或为空"
        qn = normalize_text(q["quote"])
        for i in idxs:
            if normalize_text(opts[i]) not in qn:
                return f"选项「{opts[i]}」在 quote 中找不到，拒绝保存"
    else:
        try:
            i = int(ans)
        except (ValueError, TypeError):
            return "答案必须是选项下标"
        if i < 0 or i >= len(opts):
            return "答案下标越界，拒绝保存"
        if q["qtype"] == "single":
            import re
            nums = re.findall(r"\d+(?:\.\d+)?", opts[i])
            for n in nums:
                if n not in q["quote"]:
                    return f"答案数值 {n} 不在 quote 中，拒绝保存"
    return None


@router.post("/bank/generate")
def generate(req: GenerateRequest, conn: Connection = Depends(get_db),
             user: dict = Depends(require_roles("trainer", "admin"))):
    try:
        result = generate_bank(conn, req.doc_id, req.limit, req.clause_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    result["score"] = score_bank(conn, req.doc_id)
    return result


@router.get("/bank")
def list_bank(doc_id: Optional[int] = None, status: str = "", qtype: str = "",
              page: int = 1, size: int = 20, conn: Connection = Depends(get_db),
              user: dict = Depends(require_roles("trainer", "admin"))):
    where = ["1=1"]
    params: List = []
    if doc_id:
        where.append("q.doc_id=?")
        params.append(doc_id)
    if status:
        where.append("q.status=?")
        params.append(status)
    if qtype:
        where.append("q.qtype=?")
        params.append(qtype)
    cond = " AND ".join(where)
    total = query_one(conn, f"SELECT COUNT(*) c FROM questions q WHERE {cond}", tuple(params))["c"]
    rows = query(conn, f"""SELECT q.*, c.no AS clause_no, c.text AS clause_text, d.title AS doc_title,
        d.version AS doc_version FROM questions q JOIN clauses c ON c.id=q.clause_id
        JOIN docs d ON d.id=q.doc_id WHERE {cond} ORDER BY q.id DESC LIMIT ? OFFSET ?""",
        tuple(params + [size, (page - 1) * size]))
    items = []
    for r in rows:
        d = dict(r)
        d["options"] = json_load(d["options"], [])
        d["kinds"] = []
        items.append(d)
    return {"total": total, "page": page, "size": size, "items": items}


@router.patch("/questions/{question_id}")
def patch_question(question_id: int, body: QuestionPatch, conn: Connection = Depends(get_db),
                   user: dict = Depends(require_roles("trainer", "admin"))):
    row = query_one(conn, "SELECT * FROM questions WHERE id=?", (question_id,))
    if not row:
        raise HTTPException(status_code=404, detail="题目不存在")
    q = dict(row)
    if body.stem is not None:
        q["stem"] = body.stem.strip()
    if body.options is not None:
        q["options"] = body.options
        q["options"] = json.dumps(body.options, ensure_ascii=False)
    if body.answer is not None:
        if isinstance(body.answer, (list, int)):
            q["answer"] = json.dumps(body.answer) if isinstance(body.answer, list) else str(body.answer)
        else:
            q["answer"] = str(body.answer)
    clause = dict(query_one(conn, "SELECT * FROM clauses WHERE id=?", (q["clause_id"],)))
    err = _validate_question(q, clause)
    if err:
        raise HTTPException(status_code=400, detail=err)
    if body.status is not None:
        if body.status not in ("draft", "ok", "needs_review", "retired"):
            raise HTTPException(status_code=400, detail="非法状态")
    conn.execute("UPDATE questions SET stem=?, options=?, answer=?, status=? WHERE id=?",
                 (q["stem"], q["options"], q["answer"], body.status or q["status"], question_id))
    conn.commit()
    return {"ok": True, "question_id": question_id}


@router.post("/questions/{question_id}/status")
def change_status(question_id: int, body: StatusRequest, conn: Connection = Depends(get_db),
                  user: dict = Depends(require_roles("trainer", "admin"))):
    row = query_one(conn, "SELECT * FROM questions WHERE id=?", (question_id,))
    if not row:
        raise HTTPException(status_code=404, detail="题目不存在")
    old = row["status"]
    if body.status not in ("draft", "ok", "needs_review", "retired"):
        raise HTTPException(status_code=400, detail="非法状态")
    if (old, body.status) not in ALLOWED_TRANSITIONS:
        raise HTTPException(status_code=400, detail=f"不允许从 {old} 流转到 {body.status}")
    if body.status == "ok":
        clause = query_one(conn, "SELECT * FROM clauses WHERE id=?", (row["clause_id"],))
        q = dict(row)
        q["options"] = json_load(q["options"], [])
        err = _validate_question(q, dict(clause))
        if err:
            raise HTTPException(status_code=400, detail=err)
    conn.execute("UPDATE questions SET status=? WHERE id=?", (body.status, question_id))
    conn.commit()
    return {"ok": True, "from": old, "to": body.status}


@router.post("/questions/bulk-ok")
def bulk_ok(payload: dict, conn: Connection = Depends(get_db),
            user: dict = Depends(require_roles("trainer", "admin"))):
    ids = [int(x) for x in payload.get("ids", [])]
    changed = 0
    for qid in ids:
        row = query_one(conn, "SELECT * FROM questions WHERE id=?", (qid,))
        if not row:
            continue
        clause = dict(query_one(conn, "SELECT * FROM clauses WHERE id=?", (row["clause_id"],)))
        q = dict(row)
        q["options"] = json_load(q["options"], [])
        if _validate_question(q, clause):
            continue
        conn.execute("UPDATE questions SET status='ok' WHERE id=?", (qid,))
        changed += 1
    conn.commit()
    return {"ok": True, "changed": changed}


@router.get("/bank/export")
def export_bank(doc_id: int = Query(...), conn: Connection = Depends(get_db),
                user: dict = Depends(require_roles("trainer", "admin"))):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    from ..config import EXPORT_DIR
    doc = query_one(conn, "SELECT * FROM docs WHERE id=?", (doc_id,))
    if not doc:
        raise HTTPException(status_code=404, detail="文件不存在")
    rows = query(conn, """SELECT q.*, c.no AS clause_no FROM questions q JOIN clauses c ON c.id=q.clause_id
        WHERE q.doc_id=? ORDER BY q.id""", (doc_id,))
    wb = Workbook()
    ws = wb.active
    ws.title = "题库"
    headers = ["ID", "类型", "难度", "题干", "选项", "答案", "条款号", "原文", "状态", "来源版本"]
    ws.append(headers)
    for c in range(1, len(headers) + 1):
        ws.cell(row=1, column=c).font = Font(bold=True, color="FFFFFF")
        ws.cell(row=1, column=c).fill = PatternFill("solid", fgColor="2F5D62")
    for r in rows:
        r = dict(r)
        opts = json_load(r["options"], [])
        ans = r["answer"]
        if r["qtype"] == "multi":
            try:
                idxs = json.loads(ans)
                ans = "；".join(opts[i] for i in idxs if 0 <= i < len(opts))
            except (ValueError, TypeError):
                pass
        elif str(ans).isdigit() and int(ans) < len(opts):
            ans = opts[int(ans)]
        ws.append([r["id"], {"judge": "判断", "single": "单选", "multi": "多选"}.get(r["qtype"], r["qtype"]),
                   r["difficulty"], r["stem"], "\n".join(opts), ans, r["clause_no"], r["quote"],
                   r["status"], r["source_version"]])
    for i, w in enumerate([6, 8, 8, 50, 40, 18, 10, 50, 12, 10], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = EXPORT_DIR / f"题库_{doc['code'] or doc['id']}_{stamp}.xlsx"
    wb.save(path)
    return FileResponse(path, filename=path.name)