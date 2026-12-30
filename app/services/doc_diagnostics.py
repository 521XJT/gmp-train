# -*- coding: utf-8 -*-
"""条款切分诊断：把「切得对不对」变成可看的证据。

诊断不改变任何数据，只回答四个问题：
1. 重新解析还能切出同样的条款数吗？
2. 每条的 text_norm 能否用 start_off/end_off 从全文回读出来？
3. 哪些原始行没有进入任何条款（标题/元数据/目录）？
4. 哪些条款像「漏切」或「切得太碎」？
"""
import json
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional

from ..db import json_load, query, query_one
from .clause_parser import (
    HEAD_CHAPTER, SECTION_HEADING, TOC_LINE, ClauseParseError, count_han,
    detect_start, normalize_text, parse_clauses, _split_blocks,
)
from .doc_parser import DocParseError, parse_file

META_MARKERS = ("文件编号", "版本", "生效日期", "示例文本", "非真实企业文件", "起草", "审核", "批准")


def _reason_for_excluded(entry: Dict) -> str:
    text = entry["text"].strip()
    if entry["kind"] == "heading":
        if HEAD_CHAPTER.match(text):
            return "章标题"
        if SECTION_HEADING.match(text):
            return "章节标题"
        if TOC_LINE.match(text):
            return "目录行"
        return "标题样式"
    if any(m in text for m in META_MARKERS):
        return "文档元数据"
    if len(text) <= 2:
        return "短行/分隔符"
    return "未归入条款"


def _empty_report(doc: Dict, message: str, severity: str = "error") -> Dict:
    return {
        "doc": {k: doc.get(k) for k in ("id", "code", "title", "version", "effective_date", "clause_count")},
        "status": "failed",
        "source": {"path": doc.get("source_path", ""), "exists": False, "sha_match": False},
        "stats": {"blocks": 0, "clauses_reparsed": 0, "clauses_db": 0, "excluded": 0,
                  "short": 0, "duplicate_no": 0, "missed_split": 0, "unparsed": 0,
                  "general": 0, "general_ratio": 0.0, "reverse_ok": 0, "reverse_failed": 0},
        "kinds_stat": {},
        "issues": [{"severity": severity, "message": message}],
        "clauses": [],
        "excluded": [],
        "reparsed": False,
    }


def diagnose_doc(conn, doc_id: int) -> Dict:
    row = query_one(conn, "SELECT * FROM docs WHERE id=?", (doc_id,))
    if not row:
        raise ValueError("文件不存在")
    doc = dict(row)
    db_clauses = [dict(r) for r in query(conn, "SELECT * FROM clauses WHERE doc_id=? ORDER BY id", (doc_id,))]
    source = Path(doc["source_path"]) if doc.get("source_path") else None
    if not source or not source.exists():
        report = _empty_report(doc, f"源文件不存在：{doc.get('source_path') or '（空路径）'}。诊断只能使用已入库条款，无法重新切分。")
        report["source"]["exists"] = False
        report["stats"]["clauses_db"] = len(db_clauses)
        db_norm = "".join(c["text_norm"] for c in db_clauses)
        for c in db_clauses:
            c["kinds"] = json_load(c["kinds"], [])
            c["reverse_ok"] = db_norm[c["start_off"]:c["end_off"]] == c["text_norm"]
        report["clauses"] = _clause_rows(db_clauses, db_clauses)
        report["stats"]["reverse_ok"] = sum(1 for c in report["clauses"] if c["reverse_ok"])
        report["stats"]["reverse_failed"] = len(report["clauses"]) - report["stats"]["reverse_ok"]
        report["status"] = "failed"
        return report

    try:
        parsed = parse_file(str(source), source.name)
    except DocParseError as exc:
        report = _empty_report(doc, f"重新解析失败：{exc.message}")
        report["source"]["path"] = str(source)
        return report
    try:
        drafts = parse_clauses(parsed.blocks)
    except ClauseParseError as exc:
        report = _empty_report(doc, f"重新切分失败：{exc}")
        report["source"]["path"] = str(source)
        report["source"]["exists"] = True
        return report

    doc_norm = "".join(d.text_norm for d in drafts)
    reverse_ok = [doc_norm[d.start_off:d.end_off] == d.text_norm for d in drafts]
    db_norm = "".join(c["text_norm"] for c in db_clauses)
    db_reverse_ok = [db_norm[c["start_off"]:c["end_off"]] == c["text_norm"] for c in db_clauses]

    issues: List[Dict] = []
    if parsed.sha256 != doc.get("sha256"):
        issues.append({"severity": "warning", "message": "源文件 sha256 与入库时不一致，可能文件被替换过"})
    if len(drafts) != int(doc.get("clause_count") or 0):
        issues.append({"severity": "error",
                       "message": f"重新切分得到 {len(drafts)} 条，docs.clause_count 记录 {doc.get('clause_count')} 条"})
    if len(drafts) != len(db_clauses):
        issues.append({"severity": "warning",
                       "message": f"重新切分得到 {len(drafts)} 条，入库条款 {len(db_clauses)} 条；入库结果可能不是当前解析器生成"})
    failed = sum(1 for x in reverse_ok if not x)
    if failed:
        issues.append({"severity": "error", "message": f"偏移回读失败 {failed} 条：text_norm 与 start_off/end_off 对不上"})

    nos = [d.no for d in drafts]
    duplicates = {no: n for no, n in Counter(nos).items() if n > 1}
    if duplicates:
        text = "、".join(f"{no}（{n} 次）" for no, n in list(duplicates.items())[:8])
        issues.append({"severity": "warning", "message": f"重复条款号：{text}"})

    short = [d for d in drafts if count_han(d.text) < 8]
    if short:
        issues.append({"severity": "warning", "message": f"短条款（正文 <8 个汉字）{len(short)} 条，检查是否标题残片"})

    unparsed = [d for d in drafts if d.unparsed]
    if unparsed:
        issues.append({"severity": "warning", "message": f"兜底段落 {len(unparsed)} 条（无编号，已标 unparsed=1）"})

    kinds_stat: Counter = Counter()
    for d in drafts:
        kinds_stat.update(d.kinds)
    general = kinds_stat.get("general", 0)
    ratio = round(general / len(drafts), 3) if drafts else 0.0
    if ratio > 0.2:
        issues.append({"severity": "warning", "message": f"未归类条款占比 {ratio:.1%}，建议检查 kinds 规则是否覆盖该文件"})

    missed = []
    for d in drafts:
        lines = [ln.strip() for ln in d.text.splitlines() if ln.strip()]
        for ln in lines[1:]:
            if detect_start(ln):
                missed.append({"no": d.no, "line": ln[:80]})
                break
    if missed:
        issues.append({"severity": "warning",
                       "message": f"条款正文中又出现编号起始 {len(missed)} 条，可能漏切（示例：{missed[0]['no']} 中的「{missed[0]['line']}」）"})

    db_by_index = {i: c for i, c in enumerate(db_clauses)}
    mismatch = 0
    for i, d in enumerate(drafts):
        c = db_by_index.get(i)
        if c and (c["text_norm"] != d.text_norm or c["no"] != d.no):
            mismatch += 1
    if mismatch:
        issues.append({"severity": "warning", "message": f"入库文本与重新切分结果有 {mismatch} 条不一致，建议按新解析器重新入库"})

    entries = _split_blocks(parsed.blocks)
    used = set()
    for d in drafts:
        for ln in d.text.splitlines():
            if ln.strip():
                used.add(ln.strip())
    excluded = []
    for e in entries:
        if e["text"].strip() in used:
            continue
        excluded.append({"page": e.get("page", 0), "kind": e.get("kind", "para"),
                         "text": e["text"][:160], "reason": _reason_for_excluded(e)})
    if excluded:
        issues.append({"severity": "info", "message": f"未归入任何条款的行 {len(excluded)} 行（标题/元数据/目录，属于正常排除）"})

    if not any(i["severity"] == "error" for i in issues):
        errors = 0
    else:
        errors = 1
    warnings = sum(1 for i in issues if i["severity"] == "warning")
    status = "failed" if errors else ("attention" if warnings else "ok")

    clause_rows = []
    for i, d in enumerate(drafts):
        c = db_by_index.get(i)
        flags = []
        if count_han(d.text) < 8:
            flags.append("短条款")
        if "general" in d.kinds:
            flags.append("未归类")
        if duplicates.get(d.no):
            flags.append("重复号")
        if any(m["no"] == d.no for m in missed):
            flags.append("疑似漏切")
        if c and c["text_norm"] != d.text_norm:
            flags.append("与入库不一致")
        if d.unparsed:
            flags.append("兜底")
        clause_rows.append({
            "index": i + 1, "no": d.no, "heading": d.heading, "kinds": d.kinds,
            "han": count_han(d.text), "chars": len(d.text), "unparsed": d.unparsed,
            "reverse_ok": bool(reverse_ok[i]), "flags": flags, "text": d.text,
            "db_no": c["no"] if c else None,
        })

    return {
        "doc": {k: doc.get(k) for k in ("id", "code", "title", "version", "effective_date", "clause_count")},
        "status": status,
        "source": {"path": str(source), "filename": source.name, "exists": True,
                   "sha_match": parsed.sha256 == doc.get("sha256"), "file_type": parsed.file_type},
        "stats": {
            "blocks": len(parsed.blocks), "clauses_reparsed": len(drafts), "clauses_db": len(db_clauses),
            "excluded": len(excluded), "short": len(short), "duplicate_no": len(duplicates),
            "missed_split": len(missed), "unparsed": len(unparsed), "general": general,
            "general_ratio": ratio, "reverse_ok": sum(1 for x in reverse_ok if x),
            "reverse_failed": failed, "db_reverse_ok": sum(1 for x in db_reverse_ok if x),
        },
        "kinds_stat": dict(kinds_stat),
        "issues": issues,
        "clauses": clause_rows,
        "excluded": excluded[:80],
        "reparsed": True,
    }


def _clause_rows(db_clauses: List[Dict], all_clauses: List[Dict]) -> List[Dict]:
    out = []
    for i, c in enumerate(db_clauses, start=1):
        flags = []
        if "general" in c.get("kinds", []):
            flags.append("未归类")
        if count_han(c["text"]) < 8:
            flags.append("短条款")
        if c.get("unparsed"):
            flags.append("兜底")
        out.append({"index": i, "no": c["no"], "heading": c["heading"], "kinds": c.get("kinds", []),
                    "han": count_han(c["text"]), "chars": len(c["text"]), "unparsed": c.get("unparsed", 0),
                    "reverse_ok": bool(c.get("reverse_ok")), "flags": flags, "text": c["text"],
                    "db_no": c["no"]})
    return out