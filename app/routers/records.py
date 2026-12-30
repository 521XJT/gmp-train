# -*- coding: utf-8 -*-
"""学情、台账与人员接口。"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlite3 import Connection

from ..db import get_db, query
from ..services import analytics
from ..security import current_user, require_roles

router = APIRouter(prefix="/api", tags=["records"])


@router.get("/analytics/overview")
def overview(conn: Connection = Depends(get_db),
             user: dict = Depends(require_roles("trainer", "admin"))):
    return analytics.overview(conn)


@router.get("/analytics/heatmap")
def heatmap(doc_id: int = Query(...), top: int = 15, conn: Connection = Depends(get_db),
            user: dict = Depends(require_roles("trainer", "admin"))):
    return analytics.heatmap(conn, doc_id, top)


@router.get("/analytics/weak")
def weak(doc_id: int = Query(...), conn: Connection = Depends(get_db),
         user: dict = Depends(require_roles("trainer", "admin"))):
    return {"items": analytics.weak_clauses(conn, doc_id)}


@router.get("/analytics/profile")
def profile(doc_id: int = Query(...), user_id: int = Query(...), conn: Connection = Depends(get_db),
            user: dict = Depends(require_roles("trainer", "admin"))):
    return analytics.learner_profile(conn, doc_id, user_id)


@router.get("/analytics/versions")
def versions(code: str = Query(...), conn: Connection = Depends(get_db),
             user: dict = Depends(require_roles("trainer", "admin"))):
    return {"items": analytics.version_stats(conn, code)}


@router.get("/records")
def records(post: str = "", team: str = "", doc_id: str = "", version: str = "",
            page: int = 1, size: int = 20, conn: Connection = Depends(get_db),
            user: dict = Depends(require_roles("trainer", "admin"))):
    return analytics.query_records(conn, post, team, doc_id, version, page, size)


@router.get("/records/export")
def export(post: str = "", team: str = "", doc_id: str = "", version: str = "",
           conn: Connection = Depends(get_db),
           user: dict = Depends(require_roles("trainer", "admin"))):
    path = analytics.export_records(conn, {"post": post, "team": team, "doc_id": doc_id, "version": version})
    return FileResponse(path, filename=path.name)


@router.get("/users")
def users(role: str = "", conn: Connection = Depends(get_db)):
    if role:
        rows = query(conn, "SELECT * FROM users WHERE role=? ORDER BY id", (role,))
    else:
        rows = query(conn, "SELECT * FROM users ORDER BY id")
    return {"items": [dict(r) for r in rows]}


@router.get("/filters")
def filters(conn: Connection = Depends(get_db),
            user: dict = Depends(require_roles("trainer", "admin"))):
    posts = [r["post"] for r in query(conn, "SELECT DISTINCT post FROM users WHERE post<>'' ORDER BY post")]
    teams = [r["team"] for r in query(conn, "SELECT DISTINCT team FROM users WHERE team<>'' ORDER BY team")]
    docs = [dict(r) for r in query(conn, "SELECT id, code, title, version, is_current FROM docs ORDER BY id DESC")]
    return {"posts": posts, "teams": teams, "docs": docs}


@router.get("/me")
def me(user: dict = Depends(current_user)):
    return user


@router.get("/status")
def status(conn: Connection = Depends(get_db)):
    # 首页数字所有角色可见
    counts = {}
    for t in ("docs", "clauses", "questions", "exams", "attempts", "records", "users"):
        counts[t] = query(conn, f"SELECT COUNT(*) c FROM {t}")[0]["c"]
    counts["needs_review"] = query(conn, "SELECT COUNT(*) c FROM questions WHERE status='needs_review'")[0]["c"]
    counts["ok_questions"] = query(conn, "SELECT COUNT(*) c FROM questions WHERE status='ok'")[0]["c"]
    counts["draft_questions"] = query(conn, "SELECT COUNT(*) c FROM questions WHERE status='draft'")[0]["c"]
    return counts