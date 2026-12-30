# -*- coding: utf-8 -*-
"""演示模式：一键重置为固定种子数据。"""
from fastapi import APIRouter, Depends
from sqlite3 import Connection

from ..db import get_db
from ..services.seed_demo import reset_demo
from ..security import require_roles

router = APIRouter(prefix="/api", tags=["demo"])


@router.post("/demo/reset")
def demo_reset(conn: Connection = Depends(get_db),
               user: dict = Depends(require_roles("admin"))):
    return reset_demo(conn)