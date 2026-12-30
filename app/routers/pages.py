# -*- coding: utf-8 -*-
"""页面路由：六个主页面 + 版本对比页。"""
import os
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.templating import Jinja2Templates
from sqlite3 import Connection

from ..config import BASE_DIR
from ..db import get_db, json_load, query

# 反代到子路径（如 Caddy 的 /gmp）时，页面里的绝对链接要带上前缀；
# 本地直连时 URL_PREFIX 为空，模板渲染结果与原来完全一致。
URL_PREFIX = (os.environ.get("URL_PREFIX") or "").rstrip("/")

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
templates.env.globals["prefix"] = URL_PREFIX
router = APIRouter(tags=["pages"])


def _base_ctx(request: Request, conn: Connection, active: str):
    users = [dict(r) for r in query(conn, "SELECT * FROM users ORDER BY id")]
    docs = [dict(r) for r in query(conn, "SELECT id, code, title, version, is_current FROM docs ORDER BY id DESC")]
    current = next((d for d in docs if d["is_current"] and d["code"]), docs[0] if docs else None)
    return {"request": request, "active": active, "users": users, "docs": docs,
            "current_doc": current}


@router.get("/")
def agent_page(request: Request, conn: Connection = Depends(get_db)):
    return templates.TemplateResponse(request=request, name="agent.html", context=_base_ctx(request, conn, "agent"))


@router.get("/dashboard")
def index(request: Request, conn: Connection = Depends(get_db)):
    ctx = _base_ctx(request, conn, "dashboard")
    counts = {t: query(conn, f"SELECT COUNT(*) c FROM {t}")[0]["c"]
              for t in ("docs", "clauses", "questions", "exams", "attempts", "records")}
    counts["ok_questions"] = query(conn, "SELECT COUNT(*) c FROM questions WHERE status='ok'")[0]["c"]
    counts["needs_review"] = query(conn, "SELECT COUNT(*) c FROM questions WHERE status='needs_review'")[0]["c"]
    counts["draft_questions"] = query(conn, "SELECT COUNT(*) c FROM questions WHERE status='draft'")[0]["c"]
    from ..services.analytics import overview
    ov = overview(conn)
    affected = ov["pending_retake"]
    return templates.TemplateResponse(request=request, name="index.html", context={**ctx, "counts": counts, "overview": ov, "affected": affected})


@router.get("/search")
def search_page(request: Request, conn: Connection = Depends(get_db), q: str = ""):
    return templates.TemplateResponse(request=request, name="search.html", context={**_base_ctx(request, conn, "search"), "q": q})


@router.get("/docs")
def docs_page(request: Request, conn: Connection = Depends(get_db)):
    return templates.TemplateResponse(request=request, name="docs.html", context=_base_ctx(request, conn, "docs"))


@router.get("/bank")
def bank_page(request: Request, conn: Connection = Depends(get_db)):
    return templates.TemplateResponse(request=request, name="bank.html", context=_base_ctx(request, conn, "bank"))


@router.get("/exam")
def exam_page(request: Request, conn: Connection = Depends(get_db)):
    return templates.TemplateResponse(request=request, name="exam.html", context=_base_ctx(request, conn, "exam"))


@router.get("/records")
def records_page(request: Request, conn: Connection = Depends(get_db)):
    return templates.TemplateResponse(request=request, name="records.html", context=_base_ctx(request, conn, "records"))


@router.get("/quality")
def quality_page(request: Request, conn: Connection = Depends(get_db)):
    return templates.TemplateResponse(request=request, name="quality.html", context=_base_ctx(request, conn, "quality"))


@router.get("/qa")
def qa_page(request: Request, conn: Connection = Depends(get_db)):
    return templates.TemplateResponse(request=request, name="qa.html", context=_base_ctx(request, conn, "qa"))


@router.get("/models")
def models_page(request: Request, conn: Connection = Depends(get_db)):
    return templates.TemplateResponse(request=request, name="models.html",
                                      context=_base_ctx(request, conn, "models"))


@router.get("/docs/diagnose")
def diagnose_page(request: Request, conn: Connection = Depends(get_db), doc_id: int = 0):
    ctx = _base_ctx(request, conn, "docs")
    return templates.TemplateResponse(request=request, name="diagnose.html", context={**ctx, "doc_id": doc_id})


@router.get("/docs/diff")
def diff_page(request: Request, conn: Connection = Depends(get_db), base: int = 0, new: int = 0):
    ctx = _base_ctx(request, conn, "docs")
    return templates.TemplateResponse(request=request, name="diff.html", context={**ctx, "base_id": base, "new_id": new})