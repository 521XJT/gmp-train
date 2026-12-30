# -*- coding: utf-8 -*-
"""学情聚合与培训台账：岗位热力图、薄弱条款、版本对比、xlsx 导出。"""
import json
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from ..config import EXPORT_DIR
from ..db import json_load, query, query_one


def _submitted(conn, doc_id: Optional[int] = None) -> List[Dict]:
    rows = query(conn, """SELECT a.*, u.name, u.post, u.team, e.spec AS exam_spec
        FROM attempts a JOIN users u ON u.id=a.user_id JOIN exams e ON e.id=a.exam_id
        WHERE a.submitted_at IS NOT NULL ORDER BY a.id""")
    out = []
    for r in rows:
        d = dict(r)
        spec = json_load(d.get("exam_spec"), {})
        d["doc_ids"] = [int(x) for x in spec.get("doc_ids", [])]
        d["detail"] = json_load(d["detail"], {})
        if doc_id is not None and doc_id not in d["doc_ids"]:
            continue
        out.append(d)
    return out


def _exam_clause_map(conn, exam_id: int) -> Dict[str, str]:
    rows = query(conn, """SELECT c.id, c.no FROM exam_items i JOIN questions q ON q.id=i.question_id
        JOIN clauses c ON c.id=q.clause_id WHERE i.exam_id=?""", (exam_id,))
    return {str(r["id"]): r["no"] for r in rows}


def overview(conn) -> Dict:
    attempts = _submitted(conn)
    total = len(attempts)
    passed = sum(1 for a in attempts if a["passed"])
    avg = round(sum(a["score"] or 0 for a in attempts) / total, 1) if total else 0.0
    pending = pending_retake_count(conn)
    return {
        "attempts": total,
        "pass_rate": round(passed / total * 100, 1) if total else 0.0,
        "avg_score": avg,
        "pending_retake": pending,
    }


def pending_retake_count(conn) -> int:
    from .version_diff import impacted_for_code
    count = 0
    codes = [r["code"] for r in query(conn, "SELECT DISTINCT code FROM docs WHERE code<>''")]
    for code in codes:
        count += len(impacted_for_code(conn, code))
    return count


def weak_clauses(conn, doc_id: int) -> List[Dict]:
    attempts = _submitted(conn, doc_id)
    clauses = {r["id"]: dict(r) for r in query(conn, "SELECT * FROM clauses WHERE doc_id=?", (doc_id,))}
    no_to_clause = {c["no"]: c for c in clauses.values()}
    exposure: Dict[str, set] = {}
    wrong_attempts: Dict[str, set] = {}
    wrong_posts: Dict[str, set] = {}
    for a in attempts:
        cmap = _exam_clause_map(conn, a["exam_id"])
        exposed_nos = set(cmap.values())
        for no in exposed_nos:
            exposure.setdefault(no, set()).add(a["id"])
        for w in a["detail"].get("wrong", []):
            no = w.get("clause_no")
            if no in exposed_nos:
                wrong_attempts.setdefault(no, set()).add(a["id"])
                wrong_posts.setdefault(no, set()).add(a["post"])
    rows = []
    for no, exp in exposure.items():
        total = len(exp)
        if total < 3:
            continue
        wrong = len(wrong_attempts.get(no, set()))
        c = no_to_clause.get(no, {})
        rows.append({
            "clause_no": no,
            "clause_id": c.get("id"),
            "summary": (c.get("heading") or c.get("text", ""))[:40],
            "attempts": total,
            "wrong": wrong,
            "rate": round(wrong / total, 3),
            "posts": sorted(wrong_posts.get(no, set())),
        })
    rows.sort(key=lambda x: (-x["rate"], -x["wrong"], x["clause_no"]))
    return rows[:10]


def _resolve_doc(conn, doc_id: int) -> int:
    """当前版本可能刚上传、还没有考试数据；展示时回退到同编号最近的有数据版本。"""
    if _submitted(conn, doc_id):
        return doc_id
    doc = query_one(conn, "SELECT * FROM docs WHERE id=?", (doc_id,))
    if not doc or not doc["code"]:
        return doc_id
    older = query(conn, "SELECT id FROM docs WHERE code=? AND id<>? ORDER BY id DESC", (doc["code"], doc_id))
    for r in older:
        if _submitted(conn, r["id"]):
            return r["id"]
    return doc_id


def heatmap(conn, doc_id: int, top: int = 15) -> Dict:
    requested = doc_id
    doc_id = _resolve_doc(conn, doc_id)
    attempts = _submitted(conn, doc_id)
    posts = sorted({a["post"] for a in attempts if a["post"]})
    weak = []
    if attempts:
        weak = weak_clauses(conn, doc_id)[:top]
        if len(weak) < top:
            # 参考人次不够 3 的条款不进薄弱榜，但热力图仍可展示
            clauses = [dict(r) for r in query(conn, "SELECT * FROM clauses WHERE doc_id=? ORDER BY id", (doc_id,))]
            seen = {w["clause_no"] for w in weak}
            for c in clauses:
                if c["no"] in seen:
                    continue
                exp = [a for a in attempts if c["id"] in _exam_clause_ids(conn, a["exam_id"])]
                if not exp:
                    continue
                wrong = sum(1 for a in exp if any(w.get("clause_no") == c["no"] for w in a["detail"].get("wrong", [])))
                weak.append({"clause_no": c["no"], "clause_id": c["id"], "summary": c["heading"],
                             "attempts": len(exp), "wrong": wrong, "rate": round(wrong / len(exp), 3),
                             "posts": sorted({a["post"] for a in exp if a["post"]})})
                if len(weak) >= top:
                    break
    clauses_out = []
    for w in weak:
        cells = []
        for post in posts:
            post_attempts = [a for a in attempts if a["post"] == post]
            exp = [a for a in post_attempts if w["clause_id"] in _exam_clause_ids(conn, a["exam_id"])]
            wrong = [a for a in exp if any(x.get("clause_no") == w["clause_no"] for x in a["detail"].get("wrong", []))]
            cells.append({
                "post": post,
                "exposed": len(exp),
                "wrong": len(wrong),
                "rate": round(len(wrong) / len(exp), 3) if exp else 0,
                "names": sorted({a["name"] for a in wrong}),
            })
        head = query_one(conn, "SELECT heading FROM clauses WHERE id=?", (w["clause_id"],))
        clauses_out.append({"clause_no": w["clause_no"], "heading": (head["heading"] if head else ""),
                            "summary": w["summary"], "cells": cells})
    doc = query_one(conn, "SELECT id, code, title, version FROM docs WHERE id=?", (doc_id,))
    return {"posts": posts, "clauses": clauses_out, "doc_id": doc_id,
            "requested_doc_id": requested, "doc": dict(doc) if doc else None}


def _exam_clause_ids(conn, exam_id: int) -> set:
    rows = query(conn, """SELECT DISTINCT q.clause_id FROM exam_items i JOIN questions q ON q.id=i.question_id
        WHERE i.exam_id=?""", (exam_id,))
    return {r["clause_id"] for r in rows}


def version_stats(conn, code: str) -> List[Dict]:
    docs = [dict(r) for r in query(conn, "SELECT * FROM docs WHERE code=? ORDER BY version, id", (code,))]
    if not docs:
        return []
    attempts = _submitted(conn)
    out = []
    for doc in docs:
        rel = [a for a in attempts if doc["id"] in a["doc_ids"]]
        total = len(rel)
        passed = sum(1 for a in rel if a["passed"])
        avg = round(sum(a["score"] or 0 for a in rel) / total, 1) if total else 0.0
        out.append({
            "doc_id": doc["id"],
            "version": doc["version"],
            "effective_date": doc["effective_date"],
            "is_current": doc["is_current"],
            "attempts": total,
            "passed": passed,
            "pass_rate": round(passed / total * 100, 1) if total else 0.0,
            "avg_score": avg,
        })
    return out


def query_records(conn, post: str = "", team: str = "", doc_id: str = "", version: str = "",
                  page: int = 1, size: int = 20) -> Dict:
    where = ["1=1"]
    params: List = []
    if post:
        where.append("u.post=?")
        params.append(post)
    if team:
        where.append("u.team=?")
        params.append(team)
    if doc_id:
        where.append("r.doc_id=?")
        params.append(int(doc_id))
    if version:
        where.append("r.doc_version=?")
        params.append(version)
    cond = " AND ".join(where)
    total = query_one(conn, f"""SELECT COUNT(*) c FROM records r JOIN users u ON u.id=r.user_id
        JOIN docs d ON d.id=r.doc_id WHERE {cond}""", tuple(params))["c"]
    rows = query(conn, f"""SELECT r.*, u.name, u.post, u.team, d.code, d.title,
        a.detail AS attempt_detail
        FROM records r JOIN users u ON u.id=r.user_id JOIN docs d ON d.id=r.doc_id
        LEFT JOIN attempts a ON a.id=r.attempt_id
        WHERE {cond} ORDER BY r.score DESC, r.id DESC LIMIT ? OFFSET ?""",
        tuple(params + [size, (page - 1) * size]))
    items = []
    for r in rows:
        d = dict(r)
        detail = json_load(d.pop("attempt_detail"), {})
        d["wrong_clauses"] = sorted({w.get("clause_no") for w in detail.get("wrong", []) if w.get("clause_no")})
        items.append(d)
    return {"total": total, "page": page, "size": size, "items": items}


PROFILE_DIMENSIONS = [
    ("coverage", "知识覆盖"),
    ("accuracy", "答题正确率"),
    ("pass_rate", "一次通过率"),
    ("currency", "版本及时"),
    ("weakest_type", "题型均衡"),
]


def _exam_type_counts(conn, exam_id: int) -> Dict[str, int]:
    rows = query(conn, """SELECT q.qtype, COUNT(*) c FROM exam_items i JOIN questions q ON q.id=i.question_id
        WHERE i.exam_id=? GROUP BY q.qtype""", (exam_id,))
    return {r["qtype"]: r["c"] for r in rows}


def _current_doc_id(conn, doc_id: int) -> int:
    doc = query_one(conn, "SELECT * FROM docs WHERE id=?", (doc_id,))
    if not doc or not doc["code"]:
        return doc_id
    row = query_one(conn, "SELECT id FROM docs WHERE code=? AND is_current=1 ORDER BY id DESC LIMIT 1",
                    (doc["code"],))
    return row["id"] if row else doc_id


def learner_profile(conn, doc_id: int, user_id: int) -> Dict:
    """员工在这份文件上的五维能力画像 + 错题归因。

    五维全部由既有台账可复算，不引入新字段：
    - 知识覆盖：本人做过的命中「可考条款」数 / 可考条款总数；
    - 答题正确率：累计答对题数 / 累计作答题数；
    - 一次通过率：通过的交卷次数 / 交卷次数；
    - 版本及时：是否在最新版留下通过记录（是=100，否=0）；
    - 题型均衡：judge/single/multi 三类正确率的最低值（无题的类型不计）。
    """
    user = query_one(conn, "SELECT * FROM users WHERE id=?", (user_id,))
    doc = query_one(conn, "SELECT id, code, title, version, is_current FROM docs WHERE id=?", (doc_id,))
    if not user:
        return {"found": False, "reason": "员工不存在"}
    if not doc:
        return {"found": False, "reason": "文件不存在"}
    attempts = [a for a in _submitted(conn, doc_id) if a["user_id"] == user_id]
    if not attempts:
        return {"found": True, "has_data": False, "user": dict(user), "doc": dict(doc),
                "radar": [{"key": k, "label": label, "score": 0} for k, label in PROFILE_DIMENSIONS],
                "attribution": {"group": [], "personal": []},
                "summary": "该员工在这份文件上还没有交卷记录。"}

    ok_clause_ids = {r["clause_id"] for r in query(
        conn, "SELECT DISTINCT clause_id FROM questions WHERE doc_id=? AND status='ok'", (doc_id,))}
    covered: set = set()
    total_items = total_correct = 0
    type_total: Dict[str, int] = {}
    type_wrong: Dict[str, int] = {}
    wrong_clauses: Dict[str, int] = {}
    for a in attempts:
        covered |= (_exam_clause_ids(conn, a["exam_id"]) & ok_clause_ids)
        detail = a["detail"]
        total_items += detail.get("total", 0) or 0
        total_correct += detail.get("correct_count", 0) or 0
        for qt, n in _exam_type_counts(conn, a["exam_id"]).items():
            type_total[qt] = type_total.get(qt, 0) + n
        for w in detail.get("wrong", []):
            qt = w.get("qtype") or "single"
            type_wrong[qt] = type_wrong.get(qt, 0) + 1
            cn = w.get("clause_no")
            if cn:
                wrong_clauses[cn] = wrong_clauses.get(cn, 0) + 1

    coverage = round(len(covered) / len(ok_clause_ids) * 100) if ok_clause_ids else 0
    accuracy = round(total_correct / total_items * 100) if total_items else 0
    pass_rate = round(sum(1 for a in attempts if a["passed"]) / len(attempts) * 100)
    latest_doc_id = _current_doc_id(conn, doc_id)
    cur_pass = query_one(conn, "SELECT COUNT(*) c FROM records WHERE user_id=? AND doc_id=? AND passed=1",
                         (user_id, latest_doc_id))["c"]
    currency = 100 if cur_pass else 0
    type_acc = [1 - type_wrong.get(qt, 0) / n for qt, n in type_total.items() if n]
    weakest = round(min(type_acc) * 100) if type_acc else 0

    scores = {"coverage": coverage, "accuracy": accuracy, "pass_rate": pass_rate,
              "currency": currency, "weakest_type": weakest}
    radar = [{"key": k, "label": label, "score": int(scores[k])} for k, label in PROFILE_DIMENSIONS]

    global_weak = {w["clause_no"]: w for w in weak_clauses(conn, doc_id)}
    group, personal = [], []
    for no, cnt in wrong_clauses.items():
        gw = global_weak.get(no)
        global_rate = gw["rate"] if gw else None
        item = {"clause_no": no, "wrong_count": cnt,
                "summary": (gw["summary"] if gw else "")[:40],
                "global_rate": round(global_rate * 100) if global_rate is not None else None}
        if global_rate is not None and global_rate >= 0.5:
            group.append(item)
        else:
            personal.append(item)
    group.sort(key=lambda x: (-x["global_rate"], -x["wrong_count"]))
    personal.sort(key=lambda x: -x["wrong_count"])

    if group and personal:
        summary = f"整体 {accuracy} 分正确率：{len(group)} 条属集体薄弱（建议复训/核对文件），{len(personal)} 条属个人薄弱（建议单独辅导）。"
    elif group:
        summary = f"{len(group)} 条错题在全体学员中均高频出错，优先复查培训讲义与文件表述。"
    elif personal:
        summary = f"{len(personal)} 条错题主要是个人短板，建议按条款单独补训。"
    else:
        summary = "本文件上没有错题记录，保持当前培训节奏即可。"
    return {"found": True, "has_data": True, "user": dict(user), "doc": dict(doc),
            "radar": radar, "attribution": {"group": group, "personal": personal},
            "attempts": len(attempts), "accuracy": accuracy, "summary": summary}


def export_records(conn, filters: Optional[Dict] = None) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    filters = filters or {}
    res = query_records(conn, post=filters.get("post", ""), team=filters.get("team", ""),
                        doc_id=filters.get("doc_id", ""), version=filters.get("version", ""),
                        page=1, size=100000)
    wb = Workbook()
    ws = wb.active
    ws.title = "台账"
    headers = ["姓名", "岗位", "班组", "文件", "版本", "分数", "是否通过", "错题条款", "签字时间"]
    ws.append(headers)
    for c in range(1, len(headers) + 1):
        ws.cell(row=1, column=c).font = Font(bold=True, color="FFFFFF")
        ws.cell(row=1, column=c).fill = PatternFill("solid", fgColor="2F5D62")
    for r in res["items"]:
        ws.append([r["name"], r["post"], r["team"], r["title"], r["doc_version"], r["score"],
                   "通过" if r["passed"] else "未通过", "、".join(r["wrong_clauses"]), r["signed_at"]])
    ws2 = wb.create_sheet("薄弱项")
    headers2 = ["条款号", "条款摘要", "参考人次", "错误人次", "错误率", "涉及岗位"]
    ws2.append(headers2)
    for c in range(1, len(headers2) + 1):
        ws2.cell(row=1, column=c).font = Font(bold=True, color="FFFFFF")
        ws2.cell(row=1, column=c).fill = PatternFill("solid", fgColor="2F5D62")
    doc_ids = [r["doc_id"] for r in res["items"]]
    weak = []
    if doc_ids:
        weak = weak_clauses(conn, doc_ids[0])
    for w in weak:
        ws2.append([w["clause_no"], w["summary"], w["attempts"], w["wrong"], w["rate"], "、".join(w["posts"])])
    widths = [12, 16, 10, 22, 8, 8, 10, 24, 20]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for i, w in enumerate([10, 32, 10, 10, 10, 18], start=1):
        ws2.column_dimensions[get_column_letter(i)].width = w
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = EXPORT_DIR / f"培训台账_{stamp}.xlsx"
    wb.save(path)
    return path