# -*- coding: utf-8 -*-
"""应用入口：静态目录、模板、路由、统一异常处理、健康检查。"""
import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import APP_VERSION, BASE_DIR
from .db import connect, init_db, query_one
from .routers import agent, bank, demo, docs, exam, models, pages, qa, quality, records, search

logging.basicConfig(level=logging.INFO)
app = FastAPI(title="药培通 gmp-train", version=APP_VERSION, docs_url="/api/docs-openapi")

app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
init_db()

app.include_router(pages.router)
app.include_router(agent.router)
app.include_router(docs.router)
app.include_router(bank.router)
app.include_router(exam.router)
app.include_router(records.router)
app.include_router(quality.router)
app.include_router(search.router)
app.include_router(qa.router)
app.include_router(demo.router)
app.include_router(models.router)


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"code": 422, "message": "请求参数不合法，请检查后重试",
                                                  "detail": exc.errors()})


@app.exception_handler(Exception)
async def generic_handler(request: Request, exc: Exception):
    logging.exception("未处理异常: %s", exc)
    return JSONResponse(status_code=500, content={"code": 500, "message": "服务器内部错误，请稍后重试"})


@app.get("/health")
def health():
    conn = connect()
    try:
        row = query_one(conn, "SELECT COUNT(*) c FROM clauses")
        clause_count = row["c"] if row else 0
        ok = True
        db_status = "ok"
    except Exception as exc:
        ok = False
        db_status = f"error: {exc}"
        clause_count = 0
    finally:
        conn.close()
    return {"ok": ok, "db": db_status, "version": APP_VERSION, "clause_count": clause_count}