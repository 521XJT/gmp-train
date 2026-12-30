# -*- coding: utf-8 -*-
"""题库打分器：100 分制，低于 85 不允许发布。"""
import difflib
import json
import re
from typing import Dict, List

from ..config import BANK_PASS_SCORE
from ..db import json_load, query, query_one
from .clause_parser import normalize_text

ELIGIBLE = {"shall", "threshold", "approval", "deadline", "record"}


class BankScoreError(Exception):
    pass


def _contains(quote: str, clause_norm: str) -> bool:
    q = normalize_text(quote or "")
    return bool(q) and q in clause_norm


def _options(q: Dict) -> List[str]:
    opts = json_load(q["options"], [])
    return opts if isinstance(opts, list) else []


def _answer_index(q: Dict, opts: List[str]):
    ans = q["answer"]
    if q["qtype"] == "multi":
        try:
            vals = json.loads(ans) if isinstance(ans, str) else ans
            return [int(v) for v in vals] if isinstance(vals, list) else None
        except (ValueError, TypeError):
            return None
    try:
        return int(ans)
    except (ValueError, TypeError):
        if ans in opts:
            return opts.index(ans)
        return None


def score_bank(conn, doc_id: int) -> Dict:
    doc = query_one(conn, "SELECT * FROM docs WHERE id=?", (doc_id,))
    if not doc:
        raise BankScoreError(f"文件不存在：doc_id={doc_id}")
    clauses = {r["id"]: dict(r) for r in query(conn, "SELECT * FROM clauses WHERE doc_id=?", (doc_id,))}
    questions = [dict(r) for r in query(conn, "SELECT * FROM questions WHERE doc_id=? ORDER BY id", (doc_id,))]
    active = [q for q in questions if q["status"] != "retired"]
    items: List[Dict] = []

    # 1) 覆盖 30
    eligible = [c for c in clauses.values() if set(json_load(c["kinds"], [])) & ELIGIBLE]
    covered = {q["clause_id"] for q in active} & {c["id"] for c in eligible}
    ratio = (len(covered) / len(eligible)) if eligible else 0
    coverage_point = 30.0 if ratio >= 0.6 else round(ratio / 0.6 * 30, 1)
    if ratio < 0.6:
        items.append({"scope": "覆盖", "question_id": "", "deduct": round(30 - coverage_point, 1),
                      "reason": f"可考条款覆盖 {len(covered)}/{len(eligible)}（{ratio:.0%}），未达 60%"})

    # 2) 溯源 30：quote 必须是条款正文的连续子串
    trace_deduct = 0
    for q in active:
        c = clauses.get(q["clause_id"])
        if not c or not _contains(q["quote"], c["text_norm"]):
            trace_deduct += 5
            items.append({"scope": "溯源", "question_id": q["id"], "deduct": 5,
                          "reason": "quote 不是条款原文的连续子串"})
    trace_point = max(0, 30 - trace_deduct)

    # 3) 答案一致 20
    consistent_deduct = 0
    for q in active:
        opts = _options(q)
        idx = _answer_index(q, opts)
        bad = ""
        if idx is None or (isinstance(idx, int) and (idx < 0 or idx >= len(opts))):
            bad = "答案下标不在选项范围内"
        elif q["qtype"] == "multi":
            idxs = idx if isinstance(idx, list) else []
            if not idxs:
                bad = "多选题答案为空"
            else:
                quote_norm = normalize_text(q["quote"])
                for i in idxs:
                    if i < 0 or i >= len(opts):
                        bad = "多选题答案下标越界"
                        break
                    if normalize_text(opts[i]) not in quote_norm:
                        bad = f"选项「{opts[i]}」不在 quote 中"
                        break
        else:
            if idx >= len(opts):
                bad = "答案下标越界"
            elif q["qtype"] == "single":
                num = re.search(r"\d+(?:\.\d+)?", opts[idx] if idx < len(opts) else "")
                if num and num.group(0) not in q["quote"]:
                    bad = "答案数值不在 quote 中"
        if bad:
            consistent_deduct += 2
            items.append({"scope": "答案一致", "question_id": q["id"], "deduct": 2, "reason": bad})
    consistent_point = max(0, 20 - consistent_deduct)

    # 4) 干扰项 10
    distractor_deduct = 0
    for q in active:
        opts = _options(q)
        if len(opts) != len(set(opts)):
            distractor_deduct += 1
            items.append({"scope": "干扰项", "question_id": q["id"], "deduct": 1, "reason": "选项有重复"})
        if any("以上都" in o for o in opts):
            distractor_deduct += 1
            items.append({"scope": "干扰项", "question_id": q["id"], "deduct": 1, "reason": "出现「以上都」选项"})
    distractor_point = max(0, 10 - distractor_deduct)

    # 5) 重复度 10
    # 同一句原文的正误两面（judge_true / judge_false）本来就只差一个词，是刻意成对，
    # 不构成「知识点重复」；重复度只看不同原文之间的题干撞车。
    max_sim = 0.0
    max_pair = ("", "")
    # 比的是「考的是哪段原文」而不是套模板的题干：模板一样、原文不同不算重复。
    rows = [(normalize_text(q["quote"] or "") or q["stem"], normalize_text(q["quote"] or ""), q["id"]) for q in active]
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            if rows[i][1] and rows[i][1] == rows[j][1]:
                continue
            sim = difflib.SequenceMatcher(None, rows[i][0], rows[j][0]).ratio()
            if sim > max_sim:
                max_sim = sim
                max_pair = (rows[i][2], rows[j][2])
    if max_sim < 0.85:
        repeat_point = 10.0
    else:
        repeat_point = round(max(0, (1 - max_sim) / 0.15 * 10), 1)
        items.append({"scope": "重复度", "question_id": f"{max_pair[0]}/{max_pair[1]}",
                      "deduct": round(10 - repeat_point, 1),
                      "reason": f"题干最高相似度 {max_sim:.2f}，超过 0.85（题 {max_pair[0]} 与 {max_pair[1]}）"})

    total = round(coverage_point + trace_point + consistent_point + distractor_point + repeat_point, 1)
    worst = sorted(items, key=lambda x: -x["deduct"])[:5]
    return {
        "doc_id": doc_id,
        "score": total,
        "passed": total >= BANK_PASS_SCORE,
        "detail": {
            "coverage": round(coverage_point, 1),
            "traceability": round(trace_point, 1),
            "answer_consistency": round(consistent_point, 1),
            "distractor": round(distractor_point, 1),
            "repetition": round(repeat_point, 1),
        },
        "coverage": {"eligible": len(eligible), "covered": len(covered), "ratio": round(ratio, 3)},
        "question_count": len(active),
        "items": items,
        "worst5": worst,
    }