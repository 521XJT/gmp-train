# -*- coding: utf-8 -*-
"""质量抽检接口：总览、分层抽样、问答回归、xlsx 导出。"""
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlite3 import Connection

from ..db import get_db
from ..security import require_roles
from ..services.quality_audit import build_quality, build_quality_report

router = APIRouter(prefix="/api", tags=["quality"])


@router.get("/quality")
def quality(doc_id: int = Query(...), limit: int = 20, conn: Connection = Depends(get_db),
            user: dict = Depends(require_roles("trainer", "admin"))):
    try:
        return build_quality(conn, doc_id, limit)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/quality/export")
def export(doc_id: int = Query(...), limit: int = 20, conn: Connection = Depends(get_db),
           user: dict = Depends(require_roles("trainer", "admin"))):
    try:
        result = build_quality_report(conn, doc_id, limit)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return FileResponse(result["xlsx"], filename=result["xlsx"].split("\\")[-1].split("/")[-1])