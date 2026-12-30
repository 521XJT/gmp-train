# -*- coding: utf-8 -*-
"""条款级问答：2-gram 倒排 + BM25 排序 + 覆盖率阈值拒答 + 可选改写。"""
import json
import math
import os
import re
import urllib.request
from collections import Counter
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from ..config import QA_MIN_SCORE
from ..db import insert, json_load, query
from . import model_gateway

STOPWORDS = set("""
的 了 是 在 和 与 应 按 及 或 对 为 于 中 上 下 不 有 无 由 从 到 就 都 也 又 很 更 最 这 那 哪 什么 怎么
如何 是否 可以 需要 要求 规定 办理 处理 进行 一个 一种 以及 关于 根据 按照 本 该 其 之 者 被 把 让 向 等
请 问 一下 吗 呢 啊 吧 里 后 前 时 候 内 外 期间 有效 文件 条款 GMP 公司 企业
""".split())

K1, B = 1.5, 0.75

# 同义改写：让「留多久 / 存几年 / 谁批」这类说法也能落到条款检索
QUERY_SYNONYMS = [
    ("清场后多久能生产", "清场有效期多久"),
    ("清场后多久可以生产", "清场有效期多久"),
    ("多久能生产", "有效期多久"),
    ("能留多久", "保存多久"),
    ("能存多久", "保存多久"),
    ("保管多久", "保存多久"),
    ("保留多久", "保存多久"),
    ("放多久", "保存多久"),
    ("留多久", "保存多久"),
    ("存多久", "保存多久"),
    ("存几年", "保存几年"),
    ("保留几年", "保存几年"),
    ("谁批准", "由谁批准"),
    ("谁批", "由谁批准"),
    ("谁负责", "由谁负责"),
    ("哪个部门负责", "由哪个部门负责"),
]


def expand_question(question: str) -> str:
    text = question or ""
    for old, new in QUERY_SYNONYMS:
        text = text.replace(old, new)
    return text
ALNUM = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-\.]*")
CJK_SEQ = re.compile(r"[\u4e00-\u9fff]+")


def tokenize(text: str) -> List[str]:
    tokens: List[str] = []
    for m in ALNUM.finditer(text or ""):
        tokens.append(m.group(0).lower())
    for m in CJK_SEQ.finditer(text or ""):
        seq = m.group(0)
        if len(seq) == 1:
            tokens.append(seq)
            continue
        for i in range(len(seq) - 1):
            tokens.append(seq[i:i + 2])
    return [t for t in tokens if t not in STOPWORDS and len(t) > 1 or t.isdigit()]


def _field_tokens(clause: Dict) -> Counter:
    tf = Counter()
    for token in tokenize(clause["no"]):
        tf[token] += 3
    for token in tokenize(clause["heading"]):
        tf[token] += 2
    for token in tokenize(clause["text"]):
        tf[token] += 1
    return tf


def _load_clauses(conn, doc_ids: Optional[List[int]]) -> List[Dict]:
    if doc_ids:
        marks = ",".join("?" for _ in doc_ids)
        rows = query(conn, f"""SELECT c.*, d.title AS doc_title, d.version AS doc_version, d.code AS doc_code
            FROM clauses c JOIN docs d ON d.id=c.doc_id
            WHERE c.doc_id IN ({marks}) AND c.unparsed=0 ORDER BY c.doc_id, c.id""", tuple(doc_ids))
    else:
        rows = query(conn, """SELECT c.*, d.title AS doc_title, d.version AS doc_version, d.code AS doc_code
            FROM clauses c JOIN docs d ON d.id=c.doc_id
            WHERE d.is_current=1 AND c.unparsed=0 ORDER BY c.doc_id, c.id""")
    return [dict(r) for r in rows]


def _candidate_sentence(text: str, q_tokens: List[str]) -> str:
    sentences = [s.strip() for s in re.split(r"(?<=[。；！？])", text) if s.strip()]
    if not sentences:
        return text[:120]
    best, best_overlap = sentences[0], -1
    for s in sentences:
        st = set(tokenize(s))
        overlap = sum(1 for t in q_tokens if t in st)
        if overlap > best_overlap:
            best, best_overlap = s, overlap
    return best if len(best) <= 120 else best[:120]


def _llm_rewrite(sentence: str) -> Tuple[str, int]:
    """可选增强：仅改写给定原句，数字不一致就回退。默认关闭。"""
    if os.environ.get("GMP_LLM") != "on" and not model_gateway.active_ready():
        return sentence, 0
    prompt = ("只能改写给定句子，不得新增任何事实、数字、职位，必须保留条款号；不确定就原样返回。\n句子：" + sentence)
    res = model_gateway.chat([{"role": "user", "content": prompt}], temperature=0, max_tokens=200, timeout=10)
    if not res.get("ok"):
        return sentence, 1
    text = (res.get("text") or "").strip()
    old_nums = set(re.findall(r"\d+(?:\.\d+)?", sentence))
    new_nums = set(re.findall(r"\d+(?:\.\d+)?", text))
    if not old_nums.issubset(new_nums) or len(text) > 300:
        return sentence, 1
    return text, 0


def answer_question(conn, question: str, doc_ids: Optional[List[int]] = None, log: bool = True) -> Dict:
    q_original = (question or "").strip()
    if not q_original:
        return {"answer": "请输入问题。", "sources": [], "refused": 1, "score": 0.0, "fallback": 0}
    q = expand_question(q_original)
    clauses = _load_clauses(conn, doc_ids)
    if not clauses:
        return {"answer": "知识库里还没有可检索的条款。", "sources": [], "refused": 1, "score": 0.0, "fallback": 0}
    q_tokens = tokenize(q)
    if not q_tokens:
        q_tokens = [q]
    index = []
    df = Counter()
    total_len = 0
    for c in clauses:
        tf = _field_tokens(c)
        dl = sum(tf.values())
        total_len += dl
        index.append((c, tf, dl))
        for t in tf:
            df[t] += 1
    avgdl = total_len / len(index) if index else 1
    n = len(index)
    qset = list(dict.fromkeys(q_tokens))
    scored = []
    for c, tf, dl in index:
        bm25 = 0.0
        for t in qset:
            f = tf.get(t, 0)
            if not f:
                continue
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            bm25 += idf * f * (K1 + 1) / (f + K1 * (1 - B + B * dl / avgdl))
        matched = sum(1 for t in qset if tf.get(t, 0) > 0)
        coverage = matched / len(qset)
        scored.append({"clause": c, "bm25": bm25, "coverage": coverage, "matched": matched})
    scored.sort(key=lambda x: (-x["coverage"], -x["bm25"]))
    top = scored[:5]
    best = top[0] if top else None
    score = round(best["coverage"], 3) if best else 0.0
    sources = []
    for item in top:
        c = item["clause"]
        sources.append({
            "doc_id": c["doc_id"],
            "doc_title": c["doc_title"],
            "version": c["doc_version"],
            "no": c["no"],
            "text": c["text"],
            "score": round(item["coverage"], 3),
            "bm25": round(item["bm25"], 2),
        })
    fallback = 0
    quote = ""
    if best and score >= QA_MIN_SCORE:
        quote = _candidate_sentence(best["clause"]["text"], q_tokens)
        quote, fallback = _llm_rewrite(quote)
        answer = f"根据《{best['clause']['doc_title']}》{best['clause']['doc_version']} {best['clause']['no']}：{quote}"
        extra = [s for s in sources if s["score"] >= QA_MIN_SCORE and s["no"] != best["clause"]["no"]]
        if len(extra) > 2:
            answer += f"（另有 {len(extra)} 条相关条款）"
        elif extra:
            answer += "；另见 " + "、".join(s["no"] for s in extra)
        refused = 0
    else:
        nearest = best["clause"] if best else None
        if nearest:
            answer = (f"这份文件里没有写这一条。最接近的是 {nearest['no']}（相关度 {score:.2f}，"
                      f"低于阈值 {QA_MIN_SCORE}），建议向 QA 确认。")
        else:
            answer = "这份文件里没有写这一条，建议向 QA 确认。"
        refused = 1
    clause_ids = [s["doc_id"] for s in sources[:3]]
    if log:
        insert(conn, "INSERT INTO qa_logs(question,answer,clause_ids,refused,created_at) VALUES(?,?,?,?,?)",
               (q_original, answer, json.dumps(clause_ids), refused, datetime.now().isoformat(timespec="seconds")))
        conn.commit()
    return {"answer": answer, "sources": sources, "refused": refused, "score": score,
            "fallback": fallback, "quote": quote if not refused else "", "supported": 0 if refused else 1}


def qa_cases_path():
    from ..config import BASE_DIR
    return BASE_DIR / "tests" / "qa_cases.json"