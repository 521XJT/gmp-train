# -*- coding: utf-8 -*-
"""药培通智能体：会话入口 + 本地工具调用 + 写操作确认。

参考 EduEthos 的「教学助手」：
- 查询类指令直接给结构化结果（cards / table / sources）；
- 写操作先返回 proposal，由用户二次确认才执行；
- 没有外部大模型也能工作：意图路由 + 既有服务（问答、诊断、质量、版本、台账）。
"""
import json
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from ..config import UPLOAD_DIR
from ..db import insert, json_load, query, query_one
from .analytics import overview as analytics_overview
from .analytics import weak_clauses
from .clause_parser import ClauseParseError, parse_clauses
from .doc_diagnostics import diagnose_doc
from .doc_parser import DocParseError, parse_bytes
from .quality_audit import build_quality
from .question_factory import generate_bank
from .exam_builder import ExamBuildError, build_exam
from .qa_engine import answer_question
from .seed_demo import reset_demo
from .version_diff import align_docs, apply_review, impacted_for_code
from .intent_router import extract_limit, route
from .llm_planner import plan_intent
from .answer_contract import notice as contract_notice, qa_response, validate as contract_validate
from .guardrails import boundary_reply, is_off_topic

PROPOSALS: Dict[str, Dict] = {}
PROPOSAL_TTL = 300
PROPOSAL_ROLES = {
    "generate_bank": ("trainer", "admin"),
    "create_exam": ("trainer", "admin"),
    "apply_review": ("trainer", "admin"),
    "reset_demo": ("admin",),
}
RISK = {
    "generate_bank": ("medium", "中风险 · 写题库", "会在题库中新增草稿题，不自动发布为 ok，需要培训师逐题确认。"),
    "create_exam": ("medium", "中风险 · 组卷", "会生成一份试卷，使用已确认题目，不改动已有试卷。"),
    "apply_review": ("medium", "中风险 · 标记失效题", "会把变更/删除条款上的题标为待复核，并更新编号平移题的来源版本。"),
    "reset_demo": ("high", "高风险 · 重置演示", "会清空业务表并重灌固定演示数据；只应在演示前执行。"),
}


def _norm(msg: str) -> str:
    return re.sub(r"\s+", "", msg or "")


def _latest_doc(conn, require_questions=False):
    if require_questions:
        row = query_one(conn, """SELECT d.* FROM docs d
            WHERE (SELECT COUNT(*) FROM questions q WHERE q.doc_id=d.id AND q.status<>'retired')>0
            ORDER BY d.id DESC LIMIT 1""")
    else:
        row = query_one(conn, "SELECT * FROM docs ORDER BY is_current DESC, id DESC LIMIT 1")
    return dict(row) if row else None


def _question_doc(conn):
    row = query_one(conn, "SELECT * FROM docs WHERE code='SOP-QA-012' AND version='3.2'")
    return dict(row) if row else _latest_doc(conn, True)


def _doc_by_id(conn, doc_id):
    if not doc_id:
        return _latest_doc(conn)
    row = query_one(conn, "SELECT * FROM docs WHERE id=?", (doc_id,))
    return dict(row) if row else None


def _add_msg_card(cards, label, value, note=""):
    cards.append({"label": label, "value": str(value), "note": note})


def _proposal(intent, user, summary, action):
    risk, label, impact = RISK[intent]
    pid = uuid.uuid4().hex[:12]
    PROPOSALS[pid] = {
        "id": pid, "type": intent, "user_id": user.get("id", 0), "user_role": user.get("role", ""),
        "summary": summary, "action": action, "expires": time.time() + PROPOSAL_TTL,
    }
    return {"id": pid, "type": intent, "summary": summary, "risk": risk, "riskLabel": label, "impact": impact}


def _clean_proposals():
    now = time.time()
    for pid in [k for k, v in PROPOSALS.items() if v["expires"] < now]:
        PROPOSALS.pop(pid, None)


def classify(message: str) -> str:
    return route(message)["intent"]


def _clarify(r: Dict) -> Dict:
    return {
        "intent": "clarify", "mode": "clarify",
        "reply": "我还不能确定你要办哪件事。你是想查条款、看质量、看版本，还是要我做写操作？",
        "suggestions": ["查条款", "看题库质量", "看版本差异", "帮我生成题库"],
        "clarify_options": ["查条款", "看题库质量", "看版本差异", "帮我生成题库"],
        "trace": [{"tool": "intent.route", "status": "clarify", "note": f"confidence={r.get('confidence')} source={r.get('source', 'rules')}"}],
    }


def _help_reply():
    return {
        "intent": "help",
        "mode": "answer",
        "reply": "我是药培通智能体，可以在当前文件和题库范围内帮你做四类事：查条款、看质量、看台账、执行写操作。",
        "cards": [
            {"label": "查询", "value": "问条款 / 查状态 / 看薄弱项", "note": "直接回答，带条款号与版本"},
            {"label": "质量", "value": "题库抽检 / 问答回归", "note": "quote、数字、选项逐项检查"},
            {"label": "版本", "value": "改了什么 / 哪些题失效", "note": "4 改 / 1 增 / 1 删 / 5 平移"},
            {"label": "写操作", "value": "生成题库 / 组卷 / 标记失效", "note": "先给方案，二次确认后执行"},
        ],
        "suggestions": ["偏差记录保存多久？", "当前题库质量怎么样？", "帮我生成 20 道偏差处理题", "v3.2 到 v3.3 改了什么？"],
        "trace": [{"tool": "agent.help", "status": "ok", "note": "演示用工具路由"}],
    }


def _status(conn):
    counts = {t: query_one(conn, f"SELECT COUNT(*) c FROM {t}")["c"]
              for t in ("docs", "clauses", "questions", "attempts", "records")}
    counts["needs_review"] = query_one(conn, "SELECT COUNT(*) c FROM questions WHERE status='needs_review'")["c"]
    ov = analytics_overview(conn)
    cards = [
        {"label": "文件 / 条款", "value": f"{counts['docs']} / {counts['clauses']}", "note": "已入库"},
        {"label": "题库", "value": f"{counts['questions']} 道", "note": f"待复核 {counts['needs_review']}"},
        {"label": "考核", "value": f"{counts['attempts']} 人次", "note": f"通过率 {ov['pass_rate']}%"},
        {"label": "待重考", "value": f"{ov['pending_retake']} 人", "note": "旧版通过、新版未考"},
    ]
    return {
        "intent": "overview", "mode": "answer",
        "reply": "当前系统状态如下；我可以继续帮你查条款、看质量或执行写操作。",
        "cards": cards,
        "suggestions": ["当前题库质量怎么样？", "还有谁需要重考？", "v3.2 到 v3.3 改了什么？"],
        "trace": [{"tool": "analytics.overview", "status": "ok", "note": "SQLite 聚合"}],
    }


def _docs(conn):
    rows = [dict(r) for r in query(conn, """SELECT d.*, (SELECT COUNT(*) FROM questions q WHERE q.doc_id=d.id) AS question_count
        FROM docs d ORDER BY d.id DESC""")]
    return {
        "intent": "docs", "mode": "answer",
        "reply": f"当前有 {len(rows)} 份文件。点下方文件名或直接问「偏差记录保存多久」都可以。",
        "table": {"columns": ["文件", "版本", "条款", "题目", "当前"], "rows": [
            [r["title"], r["version"] or "—", r["clause_count"], r["question_count"], "是" if r["is_current"] else "否"]
            for r in rows]},
        "suggestions": ["帮我看 v3.2 的切分诊断", "当前题库质量怎么样？"],
        "trace": [{"tool": "docs.list", "status": "ok", "note": f"{len(rows)} 份"}],
    }


def _qa(conn, message):
    r = answer_question(conn, message, log=True)
    out = qa_response(r)
    out["reply"] = r.get("answer", "")
    sources = r.get("sources", [])
    out["cards"] = [] if r.get("refused") else [
        {"label": "依据", "value": sources[0]["no"] if sources else "—",
         "note": f"{sources[0]['doc_title']} V{sources[0]['version']}" if sources else ""}
    ]
    out["suggestions"] = ["那清场规程里谁复核？", "当前题库质量怎么样？", "还有谁需要重考？"]
    out["trace"] = [{"tool": "qa.answer", "status": "ok", "note": f"相关度 {r.get('score', 0)}"}]
    return out


def _quality(conn, doc_id):
    doc = _question_doc(conn) if not doc_id else (_doc_by_id(conn, doc_id) or _question_doc(conn))
    if not doc:
        return _no_doc()
    p = build_quality(conn, doc["id"], 5)
    o = p["overview"]
    return {
        "intent": "quality", "mode": "answer",
        "reply": f"《{doc['title']}》V{doc['version']} 的质量抽检：题库 {o['bank_score']} 分，问答 {o['qa_passed']}/{o['qa_total']}，回读失败 {o['reverse_failed']}，结构缺陷 {o['defect_count']}。",
        "cards": [
            {"label": "题库分", "value": o["bank_score"], "note": "≥85 才发布"},
            {"label": "可考覆盖", "value": f"{o['coverage'].get('covered', 0)}/{o['coverage'].get('eligible', 0)}", "note": "≥60% 满分"},
            {"label": "问答回归", "value": f"{o['qa_passed']}/{o['qa_total']}", "note": "固定 20 条"},
            {"label": "抽检缺陷", "value": o["defect_count"], "note": "结构问题必须 0"},
        ],
        "list": [f"[{i['severity']}] {i['message']}" for i in p["diagnostics"].get("issues", [])],
        "suggestions": ["把质量报告导出来", "看题库抽检的 5 道题", "v3.2 到 v3.3 改了什么？"],
        "trace": [{"tool": "quality.build", "status": "ok", "note": "题库 + 问答 + 诊断"}],
    }


def _diagnose(conn, doc_id):
    doc = _doc_by_id(conn, doc_id) or _latest_doc(conn)
    if not doc:
        return _no_doc()
    d = diagnose_doc(conn, doc["id"])
    return {
        "intent": "diagnose", "mode": "answer",
        "reply": f"《{doc['title']}》V{doc['version']} 切分诊断：{d['stats'].get('clauses_reparsed', 0)} 条，回读失败 {d['stats'].get('reverse_failed', 0)}，未归入 {d['stats'].get('excluded', 0)} 行，结论 {d['status']}。",
        "cards": [
            {"label": "重切条款", "value": d["stats"].get("clauses_reparsed", 0), "note": "当前解析器"},
            {"label": "回读失败", "value": d["stats"].get("reverse_failed", 0), "note": "必须为 0"},
            {"label": "未归入行", "value": d["stats"].get("excluded", 0), "note": "标题/元数据/目录"},
            {"label": "诊断状态", "value": d["status"], "note": "ok / attention"},
        ],
        "list": [f"[{i['severity']}] {i['message']}" for i in d.get("issues", [])],
        "suggestions": ["看质量抽检", "v3.2 到 v3.3 改了什么？"],
        "trace": [{"tool": "clause.diagnose", "status": "ok", "note": "offset 回读"}],
    }


def _diff(conn):
    docs = [dict(r) for r in query(conn, "SELECT * FROM docs WHERE code='SOP-QA-012' ORDER BY version, id")]
    if len(docs) < 2:
        return {"intent": "diff", "mode": "answer", "reply": "同一文件编号只有一个版本，暂无可对比的版本。", "trace": []}
    base, new = docs[-2], docs[-1]
    a = align_docs(conn, base["id"], new["id"])
    s = a["stat"]
    rows = [[c["type"], c["old_no"] or "—", c["new_no"] or "—", c["summary"][:60]]
            for c in a["changes"] if c["type"] != "unchanged"]
    return {
        "intent": "diff", "mode": "answer",
        "reply": f"V{base['version']} → V{new['version']}：修改 {s['changed']}、新增 {s['added']}、删除 {s['removed']}、编号平移 {s['moved']}、未变 {s['unchanged']}。",
        "cards": [
            {"label": "修改", "value": s["changed"], "note": "内容变更"},
            {"label": "新增", "value": s["added"], "note": "新条款"},
            {"label": "删除", "value": s["removed"], "note": "旧条款"},
            {"label": "编号平移", "value": s["moved"], "note": "内容未变"},
        ],
        "table": {"columns": ["类型", "旧条款", "新条款", "摘要"], "rows": rows[:12]},
        "suggestions": ["把变更条款上的题标为待复核", "还有谁需要重考？"],
        "trace": [{"tool": "version.diff", "status": "ok", "note": "三级对齐"}],
    }


def _pending(conn):
    users = impacted_for_code(conn, "SOP-QA-012")
    rows = [[u["user"], u["post"], u["team"], u["last_version"], u["last_score"]] for u in users]
    return {
        "intent": "pending", "mode": "answer",
        "reply": f"当前有 {len(users)} 人需要重考：旧版已通过、新版尚未通过。",
        "cards": [{"label": "待重考", "value": len(users), "note": "按旧版记录统计"}],
        "table": {"columns": ["姓名", "岗位", "班组", "旧版", "分数"], "rows": rows},
        "suggestions": ["用新版生成一份重考卷", "看薄弱条款"],
        "trace": [{"tool": "version.impacted", "status": "ok", "note": "records + docs"}],
    }


def _records(conn):
    ov = analytics_overview(conn)
    doc = _question_doc(conn)
    weak = weak_clauses(conn, doc["id"]) if doc else []
    rows = [[w["clause_no"], w["summary"][:30], w["attempts"], w["wrong"], f"{round(w['rate'] * 100)}%"] for w in weak[:6]]
    return {
        "intent": "records", "mode": "answer",
        "reply": f"当前累计 {ov['attempts']} 人次，通过率 {ov['pass_rate']}%，平均 {ov['avg_score']} 分，待重考 {ov['pending_retake']} 人。",
        "cards": [
            {"label": "参考人次", "value": ov["attempts"], "note": "已交卷"},
            {"label": "通过率", "value": f"{ov['pass_rate']}%", "note": "全部文件"},
            {"label": "平均分", "value": ov["avg_score"], "note": "100 分制"},
            {"label": "待重考", "value": ov["pending_retake"], "note": "旧版通过"},
        ],
        "table": {"columns": ["条款", "摘要", "参考", "错", "错误率"], "rows": rows},
        "suggestions": ["这些薄弱条款怎么补题？", "还有谁需要重考？"],
        "trace": [{"tool": "analytics.weak", "status": "ok", "note": "参考≥3"}],
    }


def _no_doc():
    return contract_notice("知识库里还没有文件，先在「工作台 → 文件与条款」上传一份 SOP。",
                           intent="no_doc", mode="notice", cards=[], suggestions=["去上传文件"])


def _proposal_for(intent, user, conn, doc_id=None, message="", plan_limit=None, doc_version=""):
    role = user.get("role", "trainee")
    allowed = PROPOSAL_ROLES[intent]
    if role not in allowed:
        from ..security import ROLE_LABEL
        return {
            "intent": intent, "mode": "answer",
            "reply": f"当前演示角色是{ROLE_LABEL.get(role, role)}，不能执行「{intent}」。切换为培训师或管理员后再试。",
            "cards": [], "trace": [{"tool": "rbac.check", "status": "denied", "note": "403 would be returned"}],
        }
    doc = (_doc_by_id(conn, doc_id) if doc_id else _question_doc(conn)) if intent != "diff" else None
    if doc_version and intent != "diff":
        row = query_one(conn, "SELECT * FROM docs WHERE code='SOP-QA-012' AND version=? ORDER BY id DESC LIMIT 1", (doc_version,))
        if row:
            doc = dict(row)
    if intent == "generate_bank":
        if not doc:
            return _no_doc()
        limit = int(plan_limit) if plan_limit else extract_limit(message or "", 20)
        action = {"type": intent, "doc_id": doc["id"], "limit": limit}
        summary = f"为《{doc['title']}》V{doc['version']} 生成最多 {limit} 道草稿题"
    elif intent == "create_exam":
        if not doc:
            return _no_doc()
        action = {"type": intent, "doc_id": doc["id"], "counts": {"judge": 6, "single": 3, "multi": 2},
                  "pass_score": 80, "duration_min": 20}
        summary = f"用《{doc['title']}》V{doc['version']} 的已确认题生成 11 题试卷"
    elif intent == "apply_review":
        docs = [dict(r) for r in query(conn, "SELECT * FROM docs WHERE code='SOP-QA-012' ORDER BY version, id")]
        if len(docs) < 2:
            return {"intent": intent, "mode": "answer", "reply": "没有两个版本，无法标记失效题。", "cards": []}
        action = {"type": intent, "base_id": docs[-2]["id"], "new_id": docs[-1]["id"]}
        summary = f"把 V{docs[-2]['version']} → V{docs[-1]['version']} 变更/删除条款上的题标为待复核"
    else:
        action = {"type": "reset_demo"}
        summary = "清空业务表并重灌固定演示数据"
    return {
        "intent": intent, "mode": "proposal",
        "reply": f"我准备执行：{summary}。这会写入数据，先请你确认。",
        "proposal": _proposal(intent, user, summary, action),
        "suggestions": ["先取消", "确认执行"],
        "trace": [{"tool": "rbac.check", "status": "ok", "note": f"role={role}"}],
    }


def _number_check(resp: Dict) -> Dict:
    """回答里出现的数字，是否都能在引用原文中找到；不看数字的回答不标。"""
    sources = resp.get("sources") or []
    src_text = " ".join(str(s.get("text", "")) + " " + str(s.get("answer", "")) for s in sources)
    nums = set()
    for p in resp.get("paragraphs") or []:
        if p.get("kind") == "course":
            nums |= set(re.findall(r"\d+(?:\.\d+)?", str(p.get("text", ""))))
    if not nums:
        return {"checked": False}
    missing = sorted(n for n in nums if n not in src_text)
    return {"checked": True, "numbers": sorted(nums), "unmatched": missing, "ok": not missing}


def _finalize(resp: Dict, t0: float) -> Dict:
    resp["elapsed_ms"] = int((time.monotonic() - t0) * 1000)
    resp["number_check"] = _number_check(resp)
    resp.setdefault("trace", []).append(
        {"tool": "response.total", "status": "ok", "note": f"{resp['elapsed_ms']} ms"})
    return resp


def handle_message(conn, user: Dict, message: str, doc_id: Optional[int] = None) -> Dict:
    t0 = time.monotonic()
    msg = (message or "").strip()
    if not msg:
        return _finalize(_help_reply(), t0)
    if is_off_topic(msg):
        resp = contract_notice(boundary_reply(), intent="out_of_scope", mode="notice",
                               suggestions=["问条款", "看题库质量", "看版本差异"],
                               trace=[{"tool": "guardrail.off_topic", "status": "blocked", "note": "未进入检索"}])
        resp["confidence"] = 1.0
        resp["ambiguous"] = False
        resp["planner"] = {"source": "rules", "reason": "off-topic guard", "model": False}
        return _finalize(resp, t0)
    local = route(msg)
    r = plan_intent(msg, local)
    intent = r["intent"]
    confidence = r.get("confidence", 0)
    if intent == "clarify":
        resp = _clarify(r)
    elif intent == "help":
        resp = _help_reply()
    elif intent == "overview":
        resp = _status(conn)
    elif intent == "docs":
        resp = _docs(conn)
    elif intent == "quality":
        resp = _quality(conn, doc_id)
    elif intent == "diagnose":
        resp = _diagnose(conn, doc_id)
    elif intent == "diff":
        resp = _diff(conn)
    elif intent == "pending":
        resp = _pending(conn)
    elif intent == "records":
        resp = _records(conn)
    elif intent in PROPOSAL_ROLES:
        resp = _proposal_for(intent, user, conn, doc_id, msg, r.get("limit"), r.get("doc_version", ""))
    else:
        resp = _qa(conn, msg)
    resp = contract_validate(resp)
    resp["intent"] = intent
    resp["confidence"] = confidence
    resp["ambiguous"] = bool(r.get("ambiguous"))
    resp["planner"] = {"source": r.get("source", "rules"), "reason": r.get("reason", ""),
                       "model": bool(r.get("source") == "llm")}
    resp.setdefault("trace", []).append({"tool": "intent.plan", "status": "ok",
                                         "note": f"{r.get('source', 'rules')} / confidence={confidence}"})
    return _finalize(resp, t0)


def _revalidate_action(conn, p: Dict) -> str:
    action = p.get("action") or {}
    t = p.get("type")
    if t in ("generate_bank", "create_exam"):
        doc = query_one(conn, "SELECT * FROM docs WHERE id=?", (action.get("doc_id"),))
        if not doc:
            return "文件已不存在，请重新选择文件。"
        if t == "generate_bank":
            try:
                limit = int(action.get("limit", 20))
            except (TypeError, ValueError):
                return "题量参数不合法。"
            if not 1 <= limit <= 100:
                return "题量必须在 1–100 之间。"
    if t == "apply_review":
        base = query_one(conn, "SELECT * FROM docs WHERE id=?", (action.get("base_id"),))
        new = query_one(conn, "SELECT * FROM docs WHERE id=?", (action.get("new_id"),))
        if not base or not new:
            return "版本文件已不存在，请重新发起。"
        if base["id"] == new["id"]:
            return "新旧版本不能相同。"
        if base["code"] and new["code"] and base["code"] != new["code"]:
            return "只能对同一文件编号的版本执行复核。"
    return ""


def execute_proposal(conn, user: Dict, proposal_id: str) -> Dict:
    _clean_proposals()
    p = PROPOSALS.get(proposal_id)
    if not p:
        return {"ok": False, "reply": "这个操作已过期或不存在，请重新说一遍。", "cards": [], "trace": []}
    if p["user_id"] != user.get("id", 0):
        return {"ok": False, "reply": "这个操作不属于当前演示用户，已拒绝。", "cards": [], "trace": []}
    role = user.get("role", "trainee")
    if role not in PROPOSAL_ROLES.get(p["type"], ()):
        return {"ok": False, "reply": "当前角色无权执行这个操作。", "cards": [], "trace": []}
    action = p["action"]
    t = p["type"]
    invalid = _revalidate_action(conn, p)
    if invalid:
        return {"ok": False, "reply": f"执行前复核未通过：{invalid}", "cards": [],
                "trace": [{"tool": "proposal.revalidate", "status": "error", "note": invalid}]}
    try:
        if t == "generate_bank":
            r = generate_bank(conn, action["doc_id"], action.get("limit", 20))
            return {"ok": True, "reply": f"已生成 {r['created']} 道草稿题（跳过 {len(r['skipped'])} 处抽不出合格单句的条款）。请到题库逐题确认。",
                    "cards": [{"label": "新增", "value": r["created"], "note": "草稿状态"}, {"label": "跳过", "value": len(r["skipped"]), "note": "不硬凑"}],
                    "links": [{"label": "去题库确认", "href": "/bank"}],
                    "trace": [{"tool": "bank.generate", "status": "ok", "note": f"doc_id={action['doc_id']}"}]}
        if t == "create_exam":
            spec = {"doc_ids": [action["doc_id"]], "counts": action["counts"], "pass_score": action["pass_score"],
                    "duration_min": action["duration_min"], "difficulty_mix": {"easy": 0.3, "mid": 0.5, "hard": 0.2}}
            r = build_exam(conn, spec)
            return {"ok": True, "reply": f"已生成试卷「{r['title']}」，共 {r['total']} 题，覆盖 {r['covered_clauses']} 条。",
                    "cards": [{"label": "题量", "value": r["total"], "note": "已打乱"}, {"label": "覆盖条款", "value": r["covered_clauses"], "note": "不重复"}],
                    "links": [{"label": "去考核", "href": "/exam"}],
                    "trace": [{"tool": "exam.build", "status": "ok", "note": f"exam_id={r['exam_id']}"}]}
        if t == "apply_review":
            r = apply_review(conn, action["base_id"], action["new_id"])
            return {"ok": True, "reply": f"已标记 {len(r['marked_questions'])} 道待复核，受影响员工 {len(r['impacted'])} 人。",
                    "cards": [{"label": "待复核", "value": len(r["marked_questions"]), "note": "幂等"}, {"label": "受影响", "value": len(r["impacted"]), "note": "旧版通过"}],
                    "links": [{"label": "看版本对比", "href": "/docs/diff"}],
                    "trace": [{"tool": "version.review", "status": "ok", "note": "changed/removed"}]}
        if t == "reset_demo":
            r = reset_demo(conn)
            return {"ok": True, "reply": "演示数据已重置。",
                    "cards": [{"label": "文件", "value": r["docs"], "note": "4 份"}, {"label": "待复核", "value": r["review_needed"], "note": "10 道"}],
                    "trace": [{"tool": "demo.reset", "status": "ok", "note": "admin"}]}
    except (ExamBuildError, ValueError, Exception) as exc:
        return {"ok": False, "reply": f"执行失败：{exc}", "cards": [], "trace": [{"tool": t, "status": "error", "note": str(exc)[:80]}]}
    return {"ok": False, "reply": "未知操作。"}


def ingest_upload(conn, filename: str, data: bytes) -> Dict:
    parsed = parse_bytes(data, filename)
    dup = query_one(conn, "SELECT * FROM docs WHERE sha256=?", (parsed.sha256,))
    if dup:
        return {"duplicated": True, "doc_id": dup["id"], "clause_count": dup["clause_count"],
                "message": "这份文件已上传过（sha256 相同），未重复建档。"}
    drafts = parse_clauses(parsed.blocks)
    if not drafts:
        raise ValueError("未能切出任何条款")
    safe = re.sub(r"[^\w\u4e00-\u9fff\.\-]+", "_", Path(filename).name)
    path = UPLOAD_DIR / f"{parsed.sha256[:8]}_{safe}"
    path.write_bytes(data)
    now = datetime.now().isoformat(timespec="seconds")
    doc_id = insert(conn, """INSERT INTO docs(code,title,version,effective_date,source_path,sha256,clause_count,created_at,is_current)
        VALUES(?,?,?,?,?,?,?,?,1)""", (parsed.code, parsed.title, parsed.version, parsed.effective_date,
                                            str(path), parsed.sha256, len(drafts), now))
    if parsed.code:
        conn.execute("UPDATE docs SET is_current=0, replaced_by=? WHERE code=? AND id<>?",
                     (doc_id, parsed.code, doc_id))
    for c in drafts:
        insert(conn, """INSERT INTO clauses(doc_id,no,heading,text,text_norm,start_off,end_off,kinds,unparsed,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)""", (doc_id, c.no, c.heading, c.text, c.text_norm, c.start_off, c.end_off,
                                            json.dumps(c.kinds, ensure_ascii=False), c.unparsed, now))
    conn.commit()
    return {"duplicated": False, "doc_id": doc_id, "clause_count": len(drafts),
            "message": f"已切出 {len(drafts)} 条条款，可继续问「诊断这份文件」或「生成题库」。"}