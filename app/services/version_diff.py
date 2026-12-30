# -*- coding: utf-8 -*-
"""版本差异与失效题标记：no → heading → 正文 三级对齐，moved 不标红。"""
import difflib
import json
import re
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from ..db import insert, json_load, query, query_one
from .clause_parser import normalize_text

TOKEN_RE = re.compile(r"[\u4e00-\u9fff]|[A-Za-z]+|\d+(?:\.\d+)?|[^\s]")
NUM_UNIT = re.compile(r"(\d+(?:\.\d+)?)\s*(个工作日|工作日|小时|分钟|天|日|年|个月|月|周|次|人|项|学时|%)")


def _sim(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a or "", b or "").ratio()


def _word_diff(old: str, new: str) -> List[Dict]:
    a = TOKEN_RE.findall(old or "")
    b = TOKEN_RE.findall(new or "")
    sm = difflib.SequenceMatcher(None, a, b)
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            out.append({"op": "equal", "old": "".join(a[i1:i2]), "new": "".join(b[j1:j2])})
        elif tag == "replace":
            out.append({"op": "replace", "old": "".join(a[i1:i2]), "new": "".join(b[j1:j2])})
        elif tag == "delete":
            out.append({"op": "delete", "old": "".join(a[i1:i2]), "new": ""})
        elif tag == "insert":
            out.append({"op": "insert", "old": "", "new": "".join(b[j1:j2])})
    return out


def _summary(old: str, new: str) -> str:
    old_nums = {(m.group(1), m.group(2)) for m in NUM_UNIT.finditer(old)}
    new_nums = {(m.group(1), m.group(2)) for m in NUM_UNIT.finditer(new)}
    if old_nums and new_nums and old_nums != new_nums:
        parts = []
        for unit in {u for _, u in old_nums | new_nums}:
            ov = sorted(v for v, u in old_nums if u == unit)
            nv = sorted(v for v, u in new_nums if u == unit)
            if ov != nv:
                parts.append(f"{unit}由 {'/'.join(ov) or '无'} 改为 {'/'.join(nv) or '无'}")
        if parts:
            return "数值变更：" + "；".join(parts)
    diff = _word_diff(old, new)
    changed = "".join(x["new"] for x in diff if x["op"] in ("replace", "insert"))[:60]
    return f"正文修改，新增/替换：{changed}" if changed else "正文有修改"


def align_docs(conn, base_id: int, new_id: int) -> Dict:
    base = query_one(conn, "SELECT * FROM docs WHERE id=?", (base_id,))
    new = query_one(conn, "SELECT * FROM docs WHERE id=?", (new_id,))
    if not base or not new:
        raise ValueError("版本对比的文件不存在")
    if base["code"] and new["code"] and base["code"] != new["code"]:
        raise ValueError("只能对比同一文件编号的不同版本")
    old_rows = [dict(r) for r in query(conn, "SELECT * FROM clauses WHERE doc_id=? ORDER BY id", (base_id,))]
    new_rows = [dict(r) for r in query(conn, "SELECT * FROM clauses WHERE doc_id=? ORDER BY id", (new_id,))]
    new_by_id = {c["id"]: c for c in new_rows}
    matched_new = set()
    pair: List[Tuple[Dict, Optional[Dict]]] = []
    old_unmatched = []

    for old in old_rows:
        cand = next((n for n in new_rows if n["no"] == old["no"] and n["id"] not in matched_new), None)
        # 编号相同但正文完全不同的，不能硬配：先让内容对齐去识别 removed/moved
        content_sim = _sim(normalize_text(old["text"]), normalize_text(cand["text"])) if cand else 0.0
        if cand and content_sim >= 0.75:
            matched_new.add(cand["id"])
            pair.append((old, cand))
        else:
            old_unmatched.append(old)

    still_old = []
    for old in old_unmatched:
        cand = None
        best = 0.0
        for n in new_rows:
            if n["id"] in matched_new:
                continue
            s = _sim(old["heading"], n["heading"])
            if s > best:
                best, cand = s, n
        if cand and best >= 0.6:
            matched_new.add(cand["id"])
            pair.append((old, cand))
        else:
            still_old.append(old)

    old_unmatched = []
    for old in still_old:
        cand = None
        best = 0.0
        for n in new_rows:
            if n["id"] in matched_new:
                continue
            s = _sim(normalize_text(old["text"]), normalize_text(n["text"]))
            if s > best:
                best, cand = s, n
        if cand and best >= 0.75:
            matched_new.add(cand["id"])
            pair.append((old, cand))
        else:
            old_unmatched.append(old)

    added = [n for n in new_rows if n["id"] not in matched_new]
    changes = []
    for old, n in pair:
        if n is None:
            continue
        text_sim = _sim(normalize_text(old["text"]), normalize_text(n["text"]))
        moved = old["no"] != n["no"]
        old_nums = {(m.group(1), m.group(2)) for m in NUM_UNIT.finditer(old["text"])}
        new_nums = {(m.group(1), m.group(2)) for m in NUM_UNIT.finditer(n["text"])}
        if text_sim < 0.95 or old_nums != new_nums:
            ctype = "changed"
        elif moved:
            ctype = "moved"
        else:
            ctype = "unchanged"
        item = {
            "type": ctype,
            "old_id": old["id"],
            "new_id": n["id"],
            "old_no": old["no"],
            "new_no": n["no"],
            "heading": n["heading"],
            "text_similarity": round(text_sim, 3),
            "summary": _summary(old["text"], n["text"]) if ctype == "changed" else "内容未变",
            "word_diff": _word_diff(old["text"], n["text"]) if ctype == "changed" else [],
        }
        changes.append(item)
    for old in old_unmatched:
        changes.append({
            "type": "removed", "old_id": old["id"], "new_id": None,
            "old_no": old["no"], "new_no": "", "heading": old["heading"],
            "text_similarity": 0, "summary": "条款被删除", "word_diff": [],
        })
    for n in added:
        changes.append({
            "type": "added", "old_id": None, "new_id": n["id"],
            "old_no": "", "new_no": n["no"], "heading": n["heading"],
            "text_similarity": 0, "summary": "新增条款", "word_diff": [],
        })
    stat = {k: sum(1 for c in changes if c["type"] == k) for k in ("added", "removed", "changed", "moved", "unchanged")}
    return {"base": dict(base), "new": dict(new), "changes": changes, "stat": stat}


def _review_reason(change: Dict) -> str:
    if change["type"] == "removed":
        return f"{change['old_no']}「{change['heading']}」条款已删除，本题失去原文依据。"
    reason = f"{change['new_no']}「{change['heading']}」内容已变更：{change['summary']}，本题答案需复核。"
    return reason


def apply_review(conn, base_id: int, new_id: int) -> Dict:
    aligned = align_docs(conn, base_id, new_id)
    marked = []
    moved = []
    for change in aligned["changes"]:
        if change["type"] in ("changed", "removed") and change["old_id"]:
            rows = query(conn, "SELECT * FROM questions WHERE clause_id=?", (change["old_id"],))
            for q in rows:
                q = dict(q)
                if q["status"] == "retired":
                    continue
                if q["status"] != "needs_review":
                    marked.append({"question_id": q["id"], "stem": q["stem"], "old_status": q["status"],
                                   "reason": _review_reason(change), "clause_no": change["old_no"]})
                    conn.execute("UPDATE questions SET status='needs_review', review_reason=? WHERE id=?",
                                 (_review_reason(change), q["id"]))
                else:
                    conn.execute("UPDATE questions SET review_reason=? WHERE id=?",
                                 (_review_reason(change), q["id"]))
        elif change["type"] == "moved" and change["old_id"]:
            rows = query(conn, "SELECT * FROM questions WHERE clause_id=?", (change["old_id"],))
            for q in rows:
                q = dict(q)
                if q["status"] != "retired":
                    conn.execute("UPDATE questions SET source_version=? WHERE id=?",
                                 (aligned["new"]["version"], q["id"]))
                    moved.append({"question_id": q["id"], "old_no": change["old_no"], "new_no": change["new_no"]})
    conn.commit()
    impacted = impacted_employees(conn, base_id, new_id)
    return {
        "base": aligned["base"],
        "new": aligned["new"],
        "stat": aligned["stat"],
        "changes": aligned["changes"],
        "marked_questions": marked,
        "moved_questions": moved,
        "impacted": impacted,
    }


def impacted_employees(conn, base_id: int, new_id: int) -> List[Dict]:
    base = query_one(conn, "SELECT * FROM docs WHERE id=?", (base_id,))
    new = query_one(conn, "SELECT * FROM docs WHERE id=?", (new_id,))
    if not base or not new:
        return []
    old_docs = [r["id"] for r in query(conn, "SELECT id FROM docs WHERE code=? AND id<>?",
                                       (new["code"], new_id))]
    if not old_docs:
        return []
    marks = ",".join("?" for _ in old_docs)
    rows = query(conn, f"""SELECT r.*, u.name, u.post, u.team FROM records r JOIN users u ON u.id=r.user_id
        WHERE r.doc_id IN ({marks}) AND r.passed=1 ORDER BY r.signed_at DESC""", tuple(old_docs))
    passed_new = {r["user_id"] for r in query(conn,
                  "SELECT DISTINCT user_id FROM records WHERE doc_id=? AND passed=1", (new_id,))}
    seen = set()
    out = []
    for r in rows:
        if r["user_id"] in passed_new or r["user_id"] in seen:
            continue
        seen.add(r["user_id"])
        out.append({"user_id": r["user_id"], "user": r["name"], "post": r["post"], "team": r["team"],
                    "last_version": r["doc_version"], "last_score": r["score"],
                    "last_passed_at": r["signed_at"]})
    return out


def impacted_for_code(conn, code: str) -> List[Dict]:
    docs = [dict(r) for r in query(conn, "SELECT * FROM docs WHERE code=? ORDER BY id", (code,))]
    if len(docs) < 2:
        return []
    current = [d for d in docs if d["is_current"]] or [docs[-1]]
    base = [d for d in docs if d["id"] != current[-1]["id"]]
    if not base:
        return []
    return impacted_employees(conn, base[-1]["id"], current[-1]["id"])