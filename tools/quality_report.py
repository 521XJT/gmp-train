# -*- coding: utf-8 -*-
"""质量抽检 CLI：生成 Markdown + JSON + xlsx，低于门槛退出码 2。"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import connect, query_one  # noqa: E402
from app.services.quality_audit import build_quality_report  # noqa: E402


def _pick_doc(conn, doc_id):
    if doc_id:
        return doc_id
    row = query_one(conn, "SELECT id FROM docs WHERE code='SOP-QA-012' AND version='3.2'")
    if row:
        return row["id"]
    row = query_one(conn, "SELECT d.id FROM docs d WHERE (SELECT COUNT(*) FROM questions q WHERE q.doc_id=d.id)>0 ORDER BY d.id DESC LIMIT 1")
    return row["id"] if row else None


def main():
    parser = argparse.ArgumentParser(description="质量抽检报告")
    parser.add_argument("--doc-id", type=int, default=0)
    parser.add_argument("--limit", type=int, default=20, help="0 表示全部抽检")
    args = parser.parse_args()
    conn = connect()
    try:
        doc_id = _pick_doc(conn, args.doc_id)
        if not doc_id:
            print("没有可用文件", file=sys.stderr)
            return 4
        result = build_quality_report(conn, doc_id, args.limit)
    finally:
        conn.close()
    s = result["summary"]
    q = result["qa"]
    print(f"文件 doc_id={s.get('doc_id', doc_id)}  题库分={s['bank_score']}  "
          f"覆盖={s['coverage'].get('covered')}/{s['coverage'].get('eligible')}  "
          f"问答={q['passed']}/{q['total']}  回读失败={s['reverse_failed']}  缺陷={s['defect_count']}")
    print("Markdown:", result["markdown"])
    print("JSON    :", result["json"])
    print("XLSX    :", result["xlsx"])
    if s["status"] == "failed" or s["bank_score"] < 85 or q["passed"] < 18:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())