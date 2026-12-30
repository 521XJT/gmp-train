# -*- coding: utf-8 -*-
"""考核接口：组卷、开考、交卷、查结果。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlite3 import Connection

from ..db import get_db, json_load, query, query_one
from ..models import ExamSpec, StartRequest, SubmitRequest
from ..services.exam_builder import ExamBuildError, build_exam, exam_questions
from ..services.grader import ExamError, get_attempt, start_attempt, submit_attempt
from ..security import require_roles

router = APIRouter(prefix="/api", tags=["exam"])


@router.post("/exam")
def create_exam(spec: ExamSpec, conn: Connection = Depends(get_db),
                user: dict = Depends(require_roles("trainer", "admin"))):
    payload = spec.model_dump()
    try:
        result = build_exam(conn, payload)
    except ExamBuildError as exc:
        return _error(exc.code, exc.message, shortage=exc.shortage)
    return result


def _error(code: int, message: str, **extra):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=code, content={"code": code, "message": message, **extra})


@router.get("/exams")
def list_exams(conn: Connection = Depends(get_db)):
    rows = query(conn, """SELECT e.*, (SELECT COUNT(*) FROM exam_items i WHERE i.exam_id=e.id) AS total,
        (SELECT COUNT(*) FROM attempts a WHERE a.exam_id=e.id AND a.submitted_at IS NOT NULL) AS attempts
        FROM exams e ORDER BY e.id DESC LIMIT 50""")
    items = []
    for r in rows:
        d = dict(r)
        d["spec"] = json_load(d["spec"], {})
        items.append(d)
    return {"items": items}


@router.post("/exam/{exam_id}/start")
def start(exam_id: int, body: StartRequest, conn: Connection = Depends(get_db)):
    try:
        return start_attempt(conn, exam_id, body.user_id)
    except ExamError as exc:
        raise HTTPException(status_code=exc.code, detail=exc.message)


@router.post("/attempts/{attempt_id}/submit")
def submit(attempt_id: int, body: SubmitRequest, conn: Connection = Depends(get_db)):
    try:
        return submit_attempt(conn, attempt_id, body.answers)
    except ExamError as exc:
        raise HTTPException(status_code=exc.code, detail=exc.message)


@router.get("/attempts/{attempt_id}")
def get_one(attempt_id: int, conn: Connection = Depends(get_db)):
    try:
        return get_attempt(conn, attempt_id)
    except ExamError as exc:
        raise HTTPException(status_code=exc.code, detail=exc.message)


@router.get("/exam/{exam_id}/questions")
def questions(exam_id: int, conn: Connection = Depends(get_db)):
    exam = query_one(conn, "SELECT * FROM exams WHERE id=?", (exam_id,))
    if not exam:
        raise HTTPException(status_code=404, detail="试卷不存在")
    return {"exam_id": exam_id, "title": exam["title"], "items": exam_questions(conn, exam_id)}