# -*- coding: utf-8 -*-
"""数据库初始化 CLI：--check / --reset / --seed。"""
import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import DB_PATH  # noqa: E402
from app.db import TABLES, connect, init_db  # noqa: E402
from app.services.seed_demo import reset_demo  # noqa: E402


def check(conn):
    print(f"数据库：{DB_PATH}")
    missing = []
    for t in TABLES:
        try:
            n = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            print(f"  {t:<12} {n:>6} 行")
        except sqlite3.OperationalError:
            missing.append(t)
            print(f"  {t:<12} 缺失")
    if missing:
        print(f"缺少表：{', '.join(missing)}")
        return 2
    print("9 张表齐全")
    return 0


def main():
    parser = argparse.ArgumentParser(description="gmp-train 数据库工具")
    parser.add_argument("--check", action="store_true", help="只检查表与行数")
    parser.add_argument("--reset", action="store_true", help="删库重建")
    parser.add_argument("--seed", action="store_true", help="插入 3 个角色用户")
    parser.add_argument("--demo", action="store_true", help="灌入完整演示数据")
    args = parser.parse_args()
    if args.reset and DB_PATH.exists():
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(DB_PATH) + suffix)
            if p.exists():
                p.unlink()
        print("已删除旧库")
    conn = connect()
    init_db(conn)
    if args.seed:
        roles = [("张培训", "培训管理", "培训部", "trainee"),
                 ("李培训师", "QA 培训", "质量部", "trainer"),
                 ("王管理员", "系统管理", "质量部", "admin")]
        for name, post, team, role in roles:
            if not conn.execute("SELECT 1 FROM users WHERE name=?", (name,)).fetchone():
                conn.execute("INSERT INTO users(name,post,team,role) VALUES(?,?,?,?)", (name, post, team, role))
        conn.commit()
        print("已插入 3 个角色用户")
    if args.demo:
        result = reset_demo(conn)
        print("演示数据：", result)
    if args.check or not (args.seed or args.demo):
        code = check(conn)
        conn.close()
        return code
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())