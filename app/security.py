# -*- coding: utf-8 -*-
"""轻量 RBAC：演示模式使用 X-User-Id 头识别当前用户。

说明：这不是安全认证，不替代登录；目的是让比赛演示能体现
trainee / trainer / admin 三种角色在页面入口与服务端接口上的差异。
没有携带 X-User-Id 的请求（例如脚本、测试）按 admin 兼容处理。
"""
from sqlite3 import Connection
from typing import Optional

from fastapi import Depends, Header, HTTPException

from .db import get_db, query_one

ROLE_LEVEL = {"trainee": 1, "trainer": 2, "admin": 3}
ROLE_LABEL = {"trainee": "受训人员", "trainer": "培训师", "admin": "管理员"}


def _system_admin() -> dict:
    return {"id": 0, "name": "系统", "post": "", "team": "", "role": "admin"}


def current_user(conn: Connection = Depends(get_db),
                 x_user_id: Optional[str] = Header(default=None, alias="X-User-Id")) -> dict:
    if not x_user_id:
        return _system_admin()
    try:
        user_id = int(x_user_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=401, detail="演示用户无效")
    row = query_one(conn, "SELECT * FROM users WHERE id=?", (user_id,))
    if not row:
        raise HTTPException(status_code=401, detail="演示用户不存在")
    return dict(row)


def require_roles(*roles: str):
    def dependency(user: dict = Depends(current_user)) -> dict:
        role = user.get("role", "trainee")
        if role not in roles:
            names = "、".join(ROLE_LABEL.get(r, r) for r in roles)
            raise HTTPException(status_code=403, detail=f"当前角色为{ROLE_LABEL.get(role, role)}，此操作仅限：{names}")
        return user
    return dependency