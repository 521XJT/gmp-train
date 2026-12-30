# -*- coding: utf-8 -*-
"""知识库问答接口。"""
from fastapi import APIRouter, Depends
from sqlite3 import Connection

from ..db import get_db
from ..models import QARequest
from ..services.qa_engine import answer_question

router = APIRouter(prefix="/api", tags=["qa"])


@router.post("/qa")
def ask(body: QARequest, conn: Connection = Depends(get_db)):
    return answer_question(conn, body.question, body.doc_ids)