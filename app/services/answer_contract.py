# -*- coding: utf-8 -*-
"""回答合同：让「有没有依据」成为显式字段，而不是靠一段流畅文字。

合同字段：
- supported: 是否真的有可回答依据；
- paragraphs[].kind: course / general / notice；
- course 段落必须带 citations（1..N，指向 sources）；
- general 段落不允许带引用；notice 仅在 supported=false 时出现。
"""
from typing import Dict, List


def _clean_sources(sources) -> List[Dict]:
    out = []
    for s in sources or []:
        if isinstance(s, dict):
            out.append(s)
    return out


def validate(resp: Dict) -> Dict:
    sources = _clean_sources(resp.get("sources"))
    n = len(sources)
    paragraphs = resp.get("paragraphs")
    if not paragraphs:
        text = resp.get("reply", "")
        paragraphs = [{"kind": "notice" if resp.get("notice") else "general", "text": text, "citations": []}]
    clean = []
    errors = []
    for p in paragraphs:
        kind = p.get("kind", "general")
        if kind not in ("course", "general", "notice"):
            errors.append(f"非法段落类型 {kind}")
            kind = "notice"
        text = str(p.get("text", "")).strip()
        if not text:
            continue
        citations = p.get("citations") or []
        if kind == "course":
            valid = []
            for c in citations:
                try:
                    idx = int(c)
                except (TypeError, ValueError):
                    continue
                if 1 <= idx <= n:
                    valid.append(idx)
            if not valid:
                errors.append("course 段落没有有效引用")
            citations = sorted(set(valid))
        else:
            if citations:
                errors.append(f"{kind} 段落不应带引用")
            citations = []
        clean.append({"kind": kind, "text": text, "citations": citations})
    if not clean:
        clean = [{"kind": "notice", "text": "这次没有可返回的内容。", "citations": []}]
    supported = bool(clean) and not any(p["kind"] == "notice" for p in clean) and not errors
    resp["sources"] = sources
    resp["paragraphs"] = clean
    resp["supported"] = supported
    resp["contract_errors"] = errors
    return resp


def qa_response(result: Dict) -> Dict:
    """把 qa_engine 的单句结果包装成 course/notice 合同。"""
    sources = result.get("sources") or []
    if result.get("refused") or not result.get("quote"):
        paragraphs = [{"kind": "notice", "text": result.get("answer", ""), "citations": []}]
    else:
        paragraphs = [{"kind": "course", "text": result.get("quote", ""), "citations": [1]}]
    out = dict(result)
    out["paragraphs"] = paragraphs
    return validate(out)


def general(reply: str, **extra) -> Dict:
    out = {"reply": reply, "paragraphs": [{"kind": "general", "text": reply, "citations": []}]}
    out.update(extra)
    return validate(out)


def notice(reply: str, **extra) -> Dict:
    out = {"reply": reply, "notice": True, "paragraphs": [{"kind": "notice", "text": reply, "citations": []}]}
    out.update(extra)
    return validate(out)