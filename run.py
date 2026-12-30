# -*- coding: utf-8 -*-
"""本地启动：等价于 uvicorn app.main:app --host 127.0.0.1 --port 8020。"""
import uvicorn

from app.config import HOST, PORT

if __name__ == "__main__":
    uvicorn.run("app.main:app", host=HOST, port=PORT, reload=False)