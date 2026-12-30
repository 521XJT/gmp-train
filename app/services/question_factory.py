# -*- coding: utf-8 -*-
"""题库工厂：规则模板出题，不调大模型，离线可复现。

每题必须带 quote（条款原文单句）；数值题的答案数值必须能在 quote 中找到。

v2 的三条质量控制规则：
1. 判断题真/假两版题干结构完全一致，题干里不提示「有改动」，只差被改的那一处；
2. 改动只做最小可信替换（应当→可以、12 个月→18 个月、质量负责人→生产负责人），
   并保证原文与改文只差 1 个 diff 片段，改完再校验，校验不过就不出这道题；
3. 数值干扰项取同单位、量级相近的常见值，不再用 1.2/0.8 倍这类算出来的怪数。
"""
import difflib
import json
import random
import re
from typing import Dict, List, Optional, Tuple

from ..db import insert, json_load, query, query_one
from .clause_parser import count_han, normalize_text

JUMP = "："
NUM_UNIT = re.compile(r"(\d+(?:\.\d+)?)\s*(个工作日|工作日|小时|分钟|天|日|年|个月|月|周|次|人|项|学时|%|℃)")
APPROVER = re.compile(r"(?:由|经)([^，。；、：]{2,20}?)(?:批准|审核|签批|放行|关闭|签署)")
APPROVER_SENT = re.compile(r"(?:由|经)[^，。；]{2,20}?(?:批准|审核|签批|放行|关闭|签署)")
DEADLINE_VALUE = re.compile(r"保存\s*(\d+)\s*(年|月|日)|(\d+)\s*(个工作日|小时|日|天|个月|年)内|有效期\s*(\d+)\s*(年|天)")
RECORD_LEAD = re.compile(r"(?:记录|包括|包含|列明|登记)(?![:：])(.+)")
ITEM_BAD = re.compile(r"[，。；：、,.;:（）()《》\s]")

ELIGIBLE_KINDS = {"shall", "threshold", "approval", "deadline", "record"}

# 同单位常见取值：干扰项按与答案的接近程度从这里挑
PLAUSIBLE: Dict[str, List[int]] = {
    "个月": [1, 2, 3, 6, 12, 18, 24, 36],
    "月": [1, 2, 3, 6, 12, 18, 24, 36],
    "年": [1, 2, 3, 5, 10],
    "日": [1, 3, 7, 15, 30],
    "天": [1, 3, 7, 15, 30],
    "小时": [1, 2, 4, 8, 12, 24, 48, 72],
    "个工作日": [1, 2, 3, 5, 10, 15],
    "工作日": [1, 2, 3, 5, 10],
    "分钟": [5, 10, 15, 30, 60],
    "周": [1, 2, 4, 8],
    "次": [1, 2, 3, 5],
    "学时": [2, 4, 8, 12, 16],
    "人": [1, 2, 3, 5, 10],
    "项": [1, 2, 3, 5],
    "%": [1, 5, 10, 20],
}

# 判断题改动：语义可信、长度接近，替换后只应产生 1 个 diff 片段
SWAPS = [
    ("应当", "可以"), ("必须", "应当"), ("不得", "可以"),
    ("严禁", "可以"), ("禁止", "可以"), ("立即", "及时"), ("至少", "至多"),
]
ROLE_POOL = ["质量负责人", "生产负责人", "质量受权人", "QA", "部门负责人", "车间主任"]
ROLE_HINT = re.compile(r"质量|生产|QA|QC|部门|负责人|主管|经理|主任|专员|操作|复核|授权|受权|管理员|员工|班组|班长|工程师|总监|厂长")
ROLE_BAD = re.compile(r"批准|审核|签批|签署|放行|关闭|文件|记录|报告|规定|要求|程序|偏差|计划|方案")


def split_sentences(text: str) -> List[str]:
    parts = re.split(r"(?<=[。；！？\n])", text)
    out = []
    for p in parts:
        p = p.strip()
        if p and count_han(p) >= 4:
            out.append(p)
    return out


def _rng(seed: str) -> random.Random:
    return random.Random(seed)


def _shuffle_options(options: List[str], answer_value, rng: random.Random) -> Tuple[List[str], int]:
    labeled = []
    for opt in options:
        if opt == answer_value:
            labeled.append((opt, True))
        else:
            labeled.append((opt, False))
    rng.shuffle(labeled)
    seen = set()
    final = []
    for opt, is_ans in labeled:
        if opt in seen:
            continue
        seen.add(opt)
        final.append((opt, is_ans))
    return [o for o, _ in final], next(i for i, (_, a) in enumerate(final) if a)


def _quote_sentence(clause_text: str, anchor: Optional[str] = None) -> Optional[str]:
    sentences = split_sentences(clause_text)
    if not sentences:
        return None
    if anchor:
        for s in sentences:
            if anchor in s:
                return s
    return sentences[0]


def _has_num(text: str) -> bool:
    return bool(NUM_UNIT.search(text))


def _strip_no(sentence: str, no: str) -> str:
    s = (sentence or "").strip()
    if no and s.startswith(no):
        s = s[len(no):].lstrip("：: 、")
    return s


def _strip_prefix(s: str, clause: Dict) -> str:
    """去掉句首的条款号与「标题：」，避免题干出现两遍 5.5。"""
    s = _strip_no(s.strip(), clause["no"])
    head = clause.get("heading") or ""
    if head and s.startswith(head + "："):
        s = s[len(head) + 1:].strip()
    return s


def _too_close(a: str, b: str) -> bool:
    """字面太像的干扰项不要：偏差编号 vs 偏差发生时间、发生日期 vs 偏差发生时间。"""
    if difflib.SequenceMatcher(None, a, b).ratio() > 0.6:
        return True
    shared = len(set(a) & set(b))
    return shared / max(1, min(len(set(a)), len(set(b)))) >= 0.5


def _ops(a: str, b: str) -> List:
    return [o for o in difflib.SequenceMatcher(None, a, b).get_opcodes() if o[0] != "equal"]


def _neighbors(base: str, unit: str, n: int = 4) -> List[str]:
    """同单位、量级相近的候选值，优先同样位数（12→18/24，30→20/15）。"""
    try:
        value = float(base)
    except (TypeError, ValueError):
        return []
    cands = [v for v in PLAUSIBLE.get(unit, []) if float(v) != value]
    if not cands:
        return []
    cands.sort(key=lambda v: abs(float(v) - value))
    width = len(str(int(value))) if float(value).is_integer() else len(str(int(value))) + 2
    same = [v for v in cands if len(str(int(v))) == width]
    ordered = same + [v for v in cands if v not in same]
    return [str(int(v)) if float(v).is_integer() else str(v) for v in ordered[:n]]


def _mutations(sentence: str, no: str = "") -> List[str]:
    """所有可信的最小改动，按「词替换 → 岗位替换 → 数字换邻值」排列。"""
    out: List[str] = []
    for term, repl in SWAPS:
        if term in sentence:
            out.append(sentence.replace(term, repl, 1))
    for m in APPROVER.finditer(sentence):
        role = m.group(1)
        for cand in ROLE_POOL:
            if cand != role and cand not in sentence and len(cand) == len(role):
                out.append(sentence[: m.start(1)] + cand + sentence[m.end(1):])
                break
    for m in NUM_UNIT.finditer(sentence):
        if no and m.start() <= len(no) and sentence.startswith(no):
            continue
        for v in _neighbors(m.group(1), m.group(2)):
            out.append(sentence[: m.start(1)] + v + sentence[m.end(1):])
    seen: List[str] = []
    for s in out:
        if s != sentence and s not in seen:
            seen.append(s)
    return seen


def _mutate(sentence: str, rng: random.Random, no: str = "") -> str:
    """改一处，且必须只差 1 个片段；改不出合格的就返回空串（宁可不出的题）。"""
    cands = _mutations(sentence, no)
    if not cands:
        return ""
    rng.shuffle(cands)
    for c in cands:
        if len(_ops(sentence, c)) == 1 and count_han(c) >= 6:
            return c
    return ""


def _role_ok(sub: str) -> bool:
    if not (2 <= len(sub) <= 10):
        return False
    if any(x in sub for x in ("与", "和", "共同")):
        return False
    if ROLE_BAD.search(sub):
        return False
    return bool(ROLE_HINT.search(sub))


def _item_ok(item: str) -> bool:
    """多选项只收 2–12 个汉字的短语，整句、带标点、以连词开头的都不要。"""
    item = (item or "").strip("《》 ")
    if not (2 <= count_han(item) <= 12):
        return False
    if ITEM_BAD.search(item):
        return False
    return item[0] not in "或及和与由经在对将并且则"


def _is_date_like(match) -> bool:
    """「2025 年 6 月 1 日」这种生效日期不是可出的数值题。"""
    try:
        value = float(match.group(1))
    except (TypeError, ValueError):
        return False
    return value >= 1900


def _q(qtype: str, stem: str, options: List[str], answer: str, quote: str, difficulty: str,
       template: str, generated: int = 0, borrowed_from: str = "") -> Dict:
    return {
        "qtype": qtype,
        "stem": stem,
        "options": options,
        "answer": answer,
        "quote": quote,
        "difficulty": difficulty,
        "template": template,
        "generated": generated,
        "borrowed_from": borrowed_from,
    }


def _judge(clause: Dict, doc: Dict, rng: random.Random, clause_texts: List[Dict]) -> List[Dict]:
    """判断题：真/假两版题干结构一致，只有被改的那一处不同。"""
    sentence = ""
    for s in split_sentences(clause["text"]):
        if 14 <= count_han(s) <= 80 and (NUM_UNIT.search(s) or APPROVER.search(s) or any(t in s for t, _ in SWAPS)):
            sentence = s
            break
    if not sentence:
        return []
    opts_t, idx_t = _shuffle_options(["正确", "错误"], "正确", rng)
    out = [_q("judge", "对照原文判断：" + sentence, opts_t, str(idx_t), sentence, "easy", "judge_true")]
    changed = _mutate(sentence, rng, clause["no"])
    if changed:
        opts_f, idx_f = _shuffle_options(["正确", "错误"], "错误", rng)
        out.append(_q("judge", "对照原文判断：" + changed, opts_f, str(idx_f), sentence, "easy", "judge_false"))
    return out


def _same_unit_values(clauses: List[Dict], unit: str, exclude: str) -> List[str]:
    vals = []
    for c in clauses:
        for m in NUM_UNIT.finditer(c["text"]):
            if m.group(2) == unit and m.group(0).strip() != exclude:
                v = f"{m.group(1)} {unit}"
                if v not in vals:
                    vals.append(v)
    return vals


def _blank_number(sentence: str, clause: Dict, doc: Dict, match, rng: random.Random,
                  clauses: List[Dict], template: str, difficulty: str) -> List[Dict]:
    """把句中的数字挖空，同单位常见值做干扰项。"""
    unit = match.group(2)
    answer = f"{match.group(1)} {unit}"
    if match.start() <= len(clause["no"]) and sentence.startswith(clause["no"]):
        return []
    shown = _strip_prefix(sentence, clause)
    m2 = re.search(re.escape(match.group(1)) + r"\s*" + re.escape(unit), shown)
    if not m2:
        return []
    blanked = shown[: m2.start()] + "____" + shown[m2.end():]
    stem = f"根据《{doc['title']}》{clause['no']} 的规定，{blanked.strip()}"
    if not stem.endswith(("。", "？")):
        stem += "。"
    stem += "（单选）"
    pool = [f"{v} {unit}" for v in _neighbors(match.group(1), unit)]
    same = _same_unit_values([c for c in clauses if c["id"] != clause["id"]], unit, answer)
    rng.shuffle(same)
    distractors: List[str] = []
    for v in same + pool:
        if v != answer and v not in distractors:
            distractors.append(v)
        if len(distractors) >= 3:
            break
    if len(distractors) < 2:
        return []
    options, idx = _shuffle_options([answer] + distractors, answer, rng)
    return [_q("single", stem, options, str(idx), sentence, difficulty, template)]


def _single_number(clause: Dict, doc: Dict, clauses: List[Dict], rng: random.Random,
                   avoid: Optional[set] = None) -> List[Dict]:
    """数值填空：优先非时限数字（人数、次数、百分比），时限交给 deadline 模板。"""
    avoid = avoid or set()
    sentences = split_sentences(clause["text"])
    picks: List[Tuple[str, object]] = []
    for s in sentences:
        if DEADLINE_VALUE.search(s):
            continue
        for m in NUM_UNIT.finditer(s):
            if m.group(2) in PLAUSIBLE and not _is_date_like(m):
                picks.append((s, m))
                break
    for s in sentences:
        for m in NUM_UNIT.finditer(s):
            if m.group(2) not in PLAUSIBLE or _is_date_like(m):
                continue
            if (normalize_text(s), f"{m.group(1)} {m.group(2)}") in avoid:
                continue
            picks.append((s, m))
            break
    for sentence, match in picks:
        out = _blank_number(sentence, clause, doc, match, rng, clauses, "single_number", "mid")
        if out:
            return out
    return []


def _single_deadline(clause: Dict, doc: Dict, clauses: List[Dict], rng: random.Random) -> List[Dict]:
    """时限题：只问「保存多久 / 多久内完成」这类带时间单位的句子。"""
    for s in split_sentences(clause["text"]):
        m = DEADLINE_VALUE.search(s)
        if not m:
            continue
        nm = NUM_UNIT.search(s, m.start())
        if not nm or nm.group(2) not in PLAUSIBLE or _is_date_like(nm):
            continue
        out = _blank_number(s, clause, doc, nm, rng, clauses, "single_deadline", "mid")
        if out:
            return out
    return []


def _roles_in(subject: str) -> List[str]:
    """「质量负责人与质量受权人共同」→ 拆成单个岗位名。"""
    parts = [p.strip() for p in re.split(r"与|和|及", subject) if p.strip()]
    return [re.sub(r"(?:共同|一起|负责)$", "", p).strip() for p in parts]


def _single_approval(clause: Dict, doc: Dict, clauses: List[Dict], rng: random.Random) -> List[Dict]:
    """审批主体单选：问「由谁批准」，干扰项只从岗位名里挑。"""
    pool: List[str] = [r for r in ROLE_POOL if _role_ok(r)]
    for c in clauses:
        for m in APPROVER.finditer(c["text"]):
            for role in _roles_in(m.group(1)):
                if _role_ok(role) and role not in pool:
                    pool.append(role)
    out: List[Dict] = []
    seen = set()
    for sentence in split_sentences(clause["text"]):
        if len(out) >= 2:
            break
        for seg in re.split(r"[，,]", sentence):
            m = APPROVER.search(seg)
            if not m:
                continue
            raw = m.group(1)
            subject = next((r for r in _roles_in(raw) if _role_ok(r)), "")
            if not subject or subject in seen:
                continue
            distract = [x for x in pool if x != subject and subject not in x and x not in subject]
            if len(distract) < 3:
                continue
            shown = _strip_prefix(seg, clause)
            if subject not in shown:
                continue
            start = shown.find(subject)
            blanked = shown[:start] + "____" + shown[start + len(subject):]
            stem = f"根据《{doc['title']}》{clause['no']}，{blanked.strip('。； ')}（单选）"
            rng.shuffle(distract)
            options, idx = _shuffle_options([subject] + distract[:3], subject, rng)
            out.append(_q("single", stem, options, str(idx), sentence, "easy", "single_approval"))
            seen.add(subject)
            if len(out) >= 2:
                break
    return out


def _multi(clause: Dict, doc: Dict, clauses: List[Dict], rng: random.Random) -> List[Dict]:
    """多选：问「该条款要求包含哪些内容」，题干不点名任何正确项。"""
    sentence = ""
    items: List[str] = []
    for s in split_sentences(clause["text"]):
        books = re.findall(r"《([^》]+)》", s)
        if len(books) >= 3:
            sentence, items = s, books
            break
        lead = RECORD_LEAD.search(s)
        if not lead:
            continue
        body = lead.group(1).strip("。； ")
        parts = [p for p in (x.strip("《》 ") for x in re.split(r"、|与", body)) if _item_ok(p)]
        if len(parts) >= 3:
            sentence, items = s, parts
            break
    if not sentence:
        return []
    correct = items[:3]
    head = (clause["heading"] or "").replace("《", "").replace("》", "")
    stem = f"{clause['no']}「{head}」：该条款要求包含下列哪些内容？（多选）"
    borrowed_from = ""
    distractors: List[str] = []
    for c in clauses:
        if c["id"] == clause["id"] or "record" not in json_load(c["kinds"], []):
            continue
        for s in split_sentences(c["text"]):
            lead = RECORD_LEAD.search(s)
            if not lead:
                continue
            parts = [p for p in (x.strip("《》 ") for x in re.split(r"、|与", lead.group(1).strip("。； "))) if _item_ok(p)]
            for p in parts:
                if p in correct or p in distractors:
                    continue
                if any(_too_close(p, c) for c in correct):
                    continue
                distractors.append(p)
                borrowed_from = borrowed_from or c["no"]
            if len(distractors) >= 2:
                break
        if len(distractors) >= 2:
            break
    if not distractors:
        return []
    all_opts = correct + distractors[:2]
    order = list(range(len(all_opts)))
    rng.shuffle(order)
    shuffled = [all_opts[i] for i in order]
    answer = [i for i, opt in enumerate(shuffled) if opt in correct]
    return [_q("multi", stem, shuffled, json.dumps(answer), sentence, "hard", "multi_record", 0, borrowed_from)]


TEMPLATES = ["single_approval", "single_number", "single_deadline", "multi", "judge"]


def clause_candidates(clause: Dict, doc: Dict, clauses: List[Dict]) -> Tuple[List[Dict], List[str]]:
    """一个条款能出的所有题，按「单选优先、判断最后」排序；同一句只留一题。"""
    kinds = set(json_load(clause["kinds"], []))
    if not kinds & ELIGIBLE_KINDS:
        return [], ["不可考条款（无规则类型）"]
    skipped: List[str] = []
    cands: List[Dict] = []
    if "approval" in kinds:
        b = _single_approval(clause, doc, clauses, _rng(f"{doc['id']}-{clause['id']}-appr"))
        cands += b
        if not b:
            skipped.append("single_approval：条款里的审批主体不像岗位名")
    avoid = set()
    if "deadline" in kinds:
        b = _single_deadline(clause, doc, clauses, _rng(f"{doc['id']}-{clause['id']}-dl"))
        cands += b
        if not b:
            skipped.append("single_deadline：抽不出时限句")
        for q in b:
            avoid.add((normalize_text(q["quote"]), q["options"][int(q["answer"])]))
    if kinds & {"threshold", "deadline"}:
        b = _single_number(clause, doc, clauses, _rng(f"{doc['id']}-{clause['id']}-num"), avoid)
        cands += b
        if not b:
            skipped.append("single_number：抽不出带单位的数字")
    if "record" in kinds:
        b = _multi(clause, doc, clauses, _rng(f"{doc['id']}-{clause['id']}-multi"))
        cands += b
        if not b:
            skipped.append("multi：条款里没有三项以上的清单")
    if kinds & ELIGIBLE_KINDS:
        b = _judge(clause, doc, _rng(f"{doc['id']}-{clause['id']}-judge"), clauses)
        cands += b
        if not b:
            skipped.append("judge：找不到可改一处的句子")
    out: List[Dict] = []
    used = set()
    for q in cands:
        key = (normalize_text(q["quote"]), normalize_text(q["stem"]))
        if key in used:
            continue
        used.add(key)
        out.append(q)
    return out, skipped


def build_clause_questions(clause: Dict, doc: Dict, clauses: List[Dict]) -> Tuple[List[Dict], List[str]]:
    """同一条款最多 2 题：先给单选/多选，剩下的名额给判断题；判断题真假轮流在前。"""
    cands, skipped = clause_candidates(clause, doc, clauses)
    others = [q for q in cands if q["qtype"] != "judge"]
    judges = [q for q in cands if q["qtype"] == "judge"]
    if judges and clause["id"] % 2:
        judges = judges[::-1]
    out = others[:1]
    if len(out) < 2:
        out += judges[: 2 - len(out)]
    if not out:
        out = judges[:2]
    if len(cands) > len(out):
        skipped.append("同条款已达 2 题上限")
    return out, skipped


def generate_bank(conn, doc_id: int, limit: int = 60, clause_id: Optional[int] = None) -> Dict:
    doc = query_one(conn, "SELECT * FROM docs WHERE id=?", (doc_id,))
    if not doc:
        raise ValueError(f"文件不存在：doc_id={doc_id}")
    doc = dict(doc)
    clauses = [dict(r) for r in query(conn, "SELECT * FROM clauses WHERE doc_id=? ORDER BY id", (doc_id,))]
    if clause_id:
        clauses = [c for c in clauses if c["id"] == clause_id]
    if not clauses:
        raise ValueError("该文件没有可出题的条款")
    existing = {r["stem"] for r in query(conn, "SELECT stem FROM questions WHERE doc_id=?", (doc_id,))}
    created = 0
    skipped: List[Dict] = []
    from datetime import datetime
    now = datetime.now().isoformat(timespec="seconds")
    selected = clauses[:limit] if limit else clauses
    for c in selected:
        if created >= limit:
            break
        batch, reasons = build_clause_questions(c, doc, clauses)
        for reason in reasons:
            skipped.append({"clause_no": c["no"], "reason": reason})
        for q in batch:
            if q["stem"] in existing:
                continue
            insert(conn, """INSERT INTO questions
                (doc_id, clause_id, qtype, stem, options, answer, quote, difficulty, status,
                 source_version, created_at, generated, borrowed_from, review_reason, template)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                doc_id, c["id"], q["qtype"], q["stem"], json.dumps(q["options"], ensure_ascii=False),
                q["answer"], q["quote"], q["difficulty"], "draft", doc["version"], now,
                q["generated"], q["borrowed_from"], "", q["template"]))
            existing.add(q["stem"])
            created += 1
            if created >= limit:
                break
    conn.commit()
    reason_count: Dict[str, int] = {}
    for s in skipped:
        key = s["reason"].split("：")[0]
        reason_count[key] = reason_count.get(key, 0) + 1
    return {"doc_id": doc_id, "created": created, "skipped": skipped, "skipped_stat": reason_count}


def mark_generated_ok(conn, doc_id: int) -> int:
    """演示数据用：把本文件所有 draft 题置为 ok（真实流程由人工确认）。"""
    cur = conn.execute("UPDATE questions SET status='ok' WHERE doc_id=? AND status='draft'", (doc_id,))
    conn.commit()
    return cur.rowcount
