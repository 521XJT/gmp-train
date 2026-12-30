# -*- coding: utf-8 -*-
"""组卷：只从 status=ok 的题里选，条款覆盖优先，缺题显式报错。"""
import json
import random
from datetime import datetime
from typing import Dict, List

from ..db import insert, json_load, query, query_one

TYPE_ORDER = ["judge", "single", "multi"]
DIFF_ORDER = ["easy", "mid", "hard"]
ITEM_SCORE = {"judge": 2.0, "single": 2.0, "multi": 3.0}


class ExamBuildError(Exception):
    def __init__(self, message: str, shortage: Dict | None = None, code: int = 409):
        super().__init__(message)
        self.message = message
        self.shortage = shortage or {}
        self.code = code


def _fetch_candidates(conn, doc_ids: List[int]) -> List[Dict]:
    if not doc_ids:
        raise ExamBuildError("请至少选择一个文件范围", code=400)
    marks = ",".join("?" for _ in doc_ids)
    rows = query(conn, f"""SELECT q.*, c.no AS clause_no, d.title AS doc_title, d.version AS doc_version
        FROM questions q JOIN clauses c ON c.id=q.clause_id JOIN docs d ON d.id=q.doc_id
        WHERE q.status='ok' AND q.doc_id IN ({marks})""", tuple(doc_ids))
    return [dict(r) for r in rows]


def _pick(pool: List[Dict], selected_ids: set, clause_counts: Dict[int, int], diff_counts: Dict[str, int],
          diff_targets: Dict[str, int], rng: random.Random, need_type: str) -> Dict | None:
    candidates = [q for q in pool if q["id"] not in selected_ids and q["qtype"] == need_type]
    candidates = [q for q in candidates if clause_counts.get(q["clause_id"], 0) < 2]
    if not candidates:
        return None
    def score(q):
        s = 0.0
        if clause_counts.get(q["clause_id"], 0) == 0:
            s += 2.0
        diff = q["difficulty"]
        if diff_counts.get(diff, 0) < diff_targets.get(diff, 0):
            s += 2.0
        s += rng.random() * 0.5
        return s
    candidates.sort(key=score, reverse=True)
    return candidates[0]


def _arrange(items: List[Dict], rng: random.Random) -> List[Dict]:
    remaining = list(items)
    ordered: List[Dict] = []
    while remaining:
        pool = [q for q in remaining if not ordered or q["clause_id"] != ordered[-1]["clause_id"]]
        if not pool:
            pool = remaining
        pick = rng.choice(pool)
        ordered.append(pick)
        remaining.remove(pick)
    return ordered


def build_exam(conn, spec: Dict, seed: str | None = None) -> Dict:
    doc_ids = [int(x) for x in spec.get("doc_ids", [])]
    counts = {k: int(v) for k, v in (spec.get("counts") or {}).items()}
    mix = spec.get("difficulty_mix") or {"easy": 0.3, "mid": 0.5, "hard": 0.2}
    total_need = sum(counts.values())
    if total_need <= 0:
        raise ExamBuildError("题量必须大于 0", code=400)
    questions = _fetch_candidates(conn, doc_ids)
    if not questions:
        raise ExamBuildError("所选文件没有 ok 状态的题目，请先生成并确认题库", code=409)

    rng = random.Random(seed or "exam")
    diff_targets = {k: int(round(total_need * float(mix.get(k, 0)))) for k in DIFF_ORDER}
    selected: List[Dict] = []
    selected_ids = set()
    clause_counts: Dict[int, int] = {}
    diff_counts = {k: 0 for k in DIFF_ORDER}

    for qtype in TYPE_ORDER:
        for _ in range(counts.get(qtype, 0)):
            q = _pick(questions, selected_ids, clause_counts, diff_counts, diff_targets, rng, qtype)
            if not q:
                break
            selected.append(q)
            selected_ids.add(q["id"])
            clause_counts[q["clause_id"]] = clause_counts.get(q["clause_id"], 0) + 1
            diff_counts[q["difficulty"]] = diff_counts.get(q["difficulty"], 0) + 1

    shortage = {}
    for qtype in TYPE_ORDER:
        got = sum(1 for q in selected if q["qtype"] == qtype)
        if got < counts.get(qtype, 0):
            shortage[qtype] = counts.get(qtype, 0) - got
    if shortage:
        parts = "、".join(f"{k} 缺 {v} 道" for k, v in shortage.items())
        raise ExamBuildError(f"题库数量不足：{parts}。请补充 ok 状态的题目或降低题量。", shortage=shortage)

    ordered = _arrange(selected, rng)
    doc_versions = {}
    for d in query(conn, f"SELECT id, version FROM docs WHERE id IN ({','.join('?' for _ in doc_ids)})", tuple(doc_ids)):
        doc_versions[str(d["id"])] = d["version"]
    stored_spec = dict(spec)
    stored_spec["doc_ids"] = doc_ids
    stored_spec["counts"] = counts
    stored_spec["difficulty_mix"] = mix
    stored_spec["pass_score"] = int(spec.get("pass_score", 80))
    stored_spec["duration_min"] = int(spec.get("duration_min", 20))
    stored_spec["doc_versions"] = doc_versions
    titles = [r["title"] for r in query(conn, f"SELECT title FROM docs WHERE id IN ({','.join('?' for _ in doc_ids)})", tuple(doc_ids))]
    title = spec.get("title") or f"{'、'.join(titles[:2])} 培训考核"
    now = datetime.now().isoformat(timespec="seconds")
    exam_id = insert(conn, "INSERT INTO exams(title, spec, created_at) VALUES(?,?,?)",
                     (title, json.dumps(stored_spec, ensure_ascii=False), now))
    score_sum = 0.0
    covered = set()
    for seq, q in enumerate(ordered, start=1):
        sc = ITEM_SCORE.get(q["qtype"], 2.0)
        score_sum += sc
        covered.add(q["clause_id"])
        insert(conn, "INSERT INTO exam_items(exam_id, question_id, seq, score) VALUES(?,?,?,?)",
               (exam_id, q["id"], seq, sc))
    conn.commit()
    return {
        "exam_id": exam_id,
        "title": title,
        "total": len(ordered),
        "score_sum": score_sum,
        "covered_clauses": len(covered),
        "by_type": {k: sum(1 for q in ordered if q["qtype"] == k) for k in TYPE_ORDER},
        "shortage": {},
    }


def exam_questions(conn, exam_id: int, include_answer: bool = False) -> List[Dict]:
    rows = query(conn, """SELECT i.seq, i.score, q.id, q.qtype, q.stem, q.options, q.answer, q.difficulty,
        q.quote, q.clause_id, c.no AS clause_no, d.title AS doc_title, d.version AS doc_version
        FROM exam_items i JOIN questions q ON q.id=i.question_id
        JOIN clauses c ON c.id=q.clause_id JOIN docs d ON d.id=q.doc_id
        WHERE i.exam_id=? ORDER BY i.seq""", (exam_id,))
    out = []
    for r in rows:
        item = dict(r)
        item["options"] = json_load(item["options"], [])
        if not include_answer:
            item.pop("answer", None)
            item.pop("quote", None)
        out.append(item)
    return out