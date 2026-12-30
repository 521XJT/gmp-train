# -*- coding: utf-8 -*-
"""智能体入口：聊天、写操作确认、对话内上传。"""
from sqlite3 import Connection
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel

from ..db import get_db
from ..security import current_user, require_roles
from ..services.agent import execute_proposal, handle_message, ingest_upload
from ..services.clause_parser import ClauseParseError
from ..services.doc_parser import DocParseError

router = APIRouter(prefix="/api", tags=["agent"])


class ChatRequest(BaseModel):
    message: str
    doc_id: Optional[int] = None


class ExecuteRequest(BaseModel):
    proposal_id: str


@router.post("/agent/chat")
def chat(body: ChatRequest, conn: Connection = Depends(get_db), user: dict = Depends(current_user)):
    return handle_message(conn, user, body.message, body.doc_id)


@router.post("/agent/execute")
def execute(body: ExecuteRequest, conn: Connection = Depends(get_db), user: dict = Depends(current_user)):
    return execute_proposal(conn, user, body.proposal_id)


@router.post("/agent/upload")
async def upload(file: UploadFile = File(...), conn: Connection = Depends(get_db),
                 user: dict = Depends(require_roles("trainer", "admin"))):
    data = await file.read()
    try:
        result = ingest_upload(conn, file.filename or "上传文件", data)
    except DocParseError as exc:
        raise HTTPException(status_code=exc.code, detail=exc.message)
    except (ClauseParseError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return result