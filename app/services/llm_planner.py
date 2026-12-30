# -*- coding: utf-8 -*-
"""可选 LLM 规划器：只做意图/参数规划，执行仍走本地工具和权限确认。

设计约束：
- 默认关闭；没有 Key 或网络失败时，自动回退到 intent_router 的本地语义路由；
- 模型输出必须过白名单：intent 只能是工具路由允许的值，limit 1–100，doc_version 形如 3.2；
- 模型永远不直接写库；写操作仍由 agent.execute_proposal 二次确认。
"""
import json
import os
import re

from typing import Dict, Optional

from .intent_router import route
from . import model_gateway

INTENTS = {
    "qa", "help", "overview", "docs", "quality", "diagnose", "diff", "pending",
    "records", "generate_bank", "create_exam", "apply_review", "reset_demo", "clarify",
}
ACTION_INTENTS = {"generate_bank", "create_exam", "apply_review", "reset_demo"}


def enabled() -> bool:
    env_on = os.environ.get("GMP_AGENT_LLM", "off").lower() in ("on", "1", "true", "yes")
    return env_on or model_gateway.active_ready()


def mode() -> str:
    return os.environ.get("GMP_AGENT_LLM_MODE", "auto").lower()


PROMPT = """你是药培通 GMP 培训系统的意图规划器。只输出 JSON，不要解释。
可选 intent：
qa（问条款/知识）、help（能力介绍）、overview（系统状态）、docs（文件列表）、
quality（题库质量/抽检）、diagnose（切分诊断/回读）、diff（版本差异）、
pending（重考/受影响名单）、records（台账/通过率/薄弱项）、
generate_bank（生成题库）、create_exam（组卷/建考试）、apply_review（标记失效题）、
reset_demo（重置演示数据）、clarify（无法判断，需要澄清）。

规则：
- 只做规划，不执行任何业务动作；
- 不要编造文件、条款、数字；
- 用户说了数量就提取 limit（1–100）；说了版本就提取 doc_version（如 3.2）；
- 置信度低于 0.5 时返回 clarify；
- 输出格式：{"intent":"quality","confidence":0.93,"limit":20,"doc_version":"","reason":"..."}

用户原话："""


def _call_llm(message: str) -> Optional[str]:
    res = model_gateway.chat(
        [{"role": "user", "content": PROMPT + message}],
        temperature=0, max_tokens=300, timeout=15,
    )
    return res.get("text") if res.get("ok") else None


def parse_plan(content: Optional[str]) -> Optional[Dict]:
    if not content:
        return None
    text = content.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except (ValueError, TypeError):
        return None
    intent = str(obj.get("intent", "")).strip()
    if intent not in INTENTS:
        return None
    try:
        confidence = float(obj.get("confidence", 0))
    except (TypeError, ValueError):
        confidence = 0
    confidence = max(0.0, min(1.0, confidence))
    limit = obj.get("limit")
    try:
        limit = int(limit) if limit is not None else None
    except (TypeError, ValueError):
        limit = None
    if limit is not None:
        limit = max(1, min(100, limit))
    version = str(obj.get("doc_version", "") or "").strip()
    if version and not re.fullmatch(r"\d+(?:\.\d+){1,2}", version):
        version = ""
    return {"intent": intent, "confidence": confidence, "limit": limit,
            "doc_version": version, "reason": str(obj.get("reason", ""))[:120]}


def plan_intent(message: str, local: Optional[Dict] = None) -> Dict:
    local = local or route(message)
    base = dict(local)
    base["source"] = "rules"
    if not enabled():
        return base
    # 高置信度的已知意图不浪费模型调用；只处理“说不清/动作类低置信”
    low_action = local.get("intent") in ACTION_INTENTS and local.get("confidence", 0) < 0.55
    if mode() != "always" and not (local.get("ambiguous") or local.get("intent") == "clarify" or low_action):
        return base
    raw = _call_llm(message)
    parsed = parse_plan(raw)
    if not parsed:
        base["planner_error"] = "LLM 不可用或输出非法，已回退本地路由"
        return base
    if parsed["intent"] == "clarify":
        base.update(parsed)
        base["source"] = "llm"
        base["ambiguous"] = True
        return base
    if parsed["confidence"] < 0.5:
        base.update(parsed)
        base["source"] = "llm"
        base["ambiguous"] = True
        base["intent"] = "clarify"
        return base
    base.update(parsed)
    base["source"] = "llm"
    base["ambiguous"] = False
    return base