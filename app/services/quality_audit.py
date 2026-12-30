# -*- coding: utf-8 -*-
"""质量抽检：把「题库好不好、问答靠不靠谱、切分稳不稳」做成可导出的一页证据。

定位：不是再做一套打分器，而是把已有结果摊开给人看：
- 题库抽检：按题型/模板分层抽样，逐题检查 quote、数字、选项、判断题改动处；
- 问答回归：跑固定的 20 条问题，记录答/拒答/相关度/引用条款；
- 切分诊断：复用 doc_diagnostics 的 37/37 回读结果；
- 报告：Markdown + xlsx + JSON，可直接放进提交材料。
"""
import difflib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from ..config import BASE_DIR, EXPORT_DIR, REPORT_DIR
from ..db import json_load, query, query_one
from .bank_score import score_bank
from .clause_parser import normalize_text
from .doc_diagnostics import diagnose_doc
from .qa_engine import answer_question

QA_CASES_PATH = BASE_DIR / "app" / "data" / "qa_cases.json"
ELIGIBLE = {"shall", "threshold", "approval", "deadline", "record"}

CHECK_LABEL = {
    "quote_substring": "quote 是原文子串",
    "options_unique": "选项不重复",
    "no_above_all": "无「以上都」",
    "answer_in_options": "答案在选项内",
    "numeric_traceable": "数字可在 quote 找到",
    "multi_in_quote": "多选正确项在 quote 中",
    "judge_mutation": "判断题只改一处",
    "offset_reverse": "offset 可回读原文",
}
HARD_CHECKS = list(CHECK_LABEL.keys())


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _opts(q: Dict) -> List[str]:
    val = q.get("options")
    if isinstance(val, list):
        return val
    return json_load(val, [])


def _answer_index(q: Dict, opts: List[str]):
    if q["qtype"] == "multi":
        try:
            vals = json.loads(q["answer"]) if isinstance(q["answer"], str) else q["answer"]
            return [int(v) for v in vals] if isinstance(vals, list) else None
        except (TypeError, ValueError):
            return None
    try:
        return int(q["answer"])
    except (TypeError, ValueError):
        return opts.index(q["answer"]) if q["answer"] in opts else None


def _answer_text(q: Dict, idx) -> str:
    opts = _opts(q)
    if isinstance(idx, list):
        return "、".join(opts[i] for i in idx if isinstance(i, int) and 0 <= i < len(opts))
    if isinstance(idx, int) and 0 <= idx < len(opts):
        return opts[idx]
    return "—"


def _check_question(q: Dict, clause_reverse: bool) -> Dict:
    opts = _opts(q)
    idx = _answer_index(q, opts)
    checks = {
        "quote_substring": bool(q.get("quote")) and normalize_text(q["quote"]) in (q.get("clause_text_norm") or ""),
        "options_unique": len(opts) == len(set(opts)),
        "no_above_all": not any("以上都" in str(o) for o in opts),
        "answer_in_options": idx is not None and (not isinstance(idx, list) or all(0 <= i < len(opts) for i in idx))
                              and (not isinstance(idx, int) or 0 <= idx < len(opts)),
        "numeric_traceable": True,
        "multi_in_quote": True,
        "judge_mutation": True,
        "offset_reverse": bool(clause_reverse),
    }
    if q["qtype"] == "single" and isinstance(idx, int) and 0 <= idx < len(opts):
        nums = re.findall(r"\d+(?:\.\d+)?", opts[idx])
        checks["numeric_traceable"] = all(n in q.get("quote", "") for n in nums)
    if q["qtype"] == "multi" and isinstance(idx, list):
        qn = normalize_text(q.get("quote", ""))
        checks["multi_in_quote"] = all(normalize_text(opts[i]) in qn for i in idx if 0 <= i < len(opts))
    if q.get("template") == "judge_false":
        if q["stem"].startswith("对照原文判断："):
            changed = q["stem"][len("对照原文判断："):]
        else:
            changed = q["stem"].rsplit("：", 1)[-1]
        ops = [o for o in difflib.SequenceMatcher(None, q.get("quote", ""), changed).get_opcodes() if o[0] != "equal"]
        checks["judge_mutation"] = len(ops) == 1
    elif q.get("template") == "judge_true":
        checks["judge_mutation"] = normalize_text(q.get("quote", "")) in normalize_text(q.get("stem", ""))

    failed = [k for k in HARD_CHECKS if not checks[k]]
    flags = [CHECK_LABEL[k] for k in failed]
    if q["status"] != "ok":
        flags.append(f"状态：{ {'draft': '草稿', 'needs_review': '待复核', 'retired': '已退役'}.get(q['status'], q['status']) }")
    return {
        "checks": checks,
        "failed_checks": failed,
        "flags": flags,
        "verdict": "通过" if not failed else "需复核",
    }


def _all_questions(conn, doc_id: int) -> List[Dict]:
    clauses = [dict(r) for r in query(conn, "SELECT * FROM clauses WHERE doc_id=? ORDER BY id", (doc_id,))]
    clause_map = {c["id"]: c for c in clauses}
    doc_norm = "".join(c["text_norm"] for c in clauses)
    reverse_by_clause = {c["id"]: doc_norm[c["start_off"]:c["end_off"]] == c["text_norm"] for c in clauses}
    rows = query(conn, """SELECT q.*, c.no AS clause_no, c.heading AS clause_heading,
        c.text AS clause_text, c.text_norm AS clause_text_norm, c.kinds AS clause_kinds,
        d.title AS doc_title, d.version AS doc_version
        FROM questions q JOIN clauses c ON c.id=q.clause_id JOIN docs d ON d.id=q.doc_id
        WHERE q.doc_id=? ORDER BY q.id""", (doc_id,))
    out = []
    for r in rows:
        q = dict(r)
        q["options"] = _opts(q)
        q["answer_text"] = _answer_text(q, _answer_index(q, q["options"]))
        q.update(_check_question(q, reverse_by_clause.get(q["clause_id"], False)))
        q["clause_kinds"] = json_load(q["clause_kinds"], [])
        out.append(q)
    return out


def _sample(rows: List[Dict], doc_id: int, limit: int) -> List[Dict]:
    if limit <= 0 or limit >= len(rows):
        return rows
    buckets = defaultdict(list)
    for r in rows:
        buckets[(r["qtype"], r["template"])].append(r)
    import random
    rng = random.Random(f"quality-{doc_id}-{limit}")
    for key in buckets:
        rng.shuffle(buckets[key])
    keys = sorted(buckets)
    selected = []
    cursors = {k: 0 for k in keys}
    while len(selected) < limit:
        progressed = False
        for k in keys:
            if len(selected) >= limit:
                break
            if cursors[k] < len(buckets[k]):
                selected.append(buckets[k][cursors[k]])
                cursors[k] += 1
                progressed = True
        if not progressed:
            break
    return sorted(selected, key=lambda x: x["id"])


def _distribution(rows: List[Dict]) -> Dict:
    def count(field):
        return dict(Counter(str(r.get(field, "")) for r in rows))
    return {
        "qtype": count("qtype"),
        "template": count("template"),
        "difficulty": count("difficulty"),
        "status": count("status"),
    }


def _uncovered(conn, doc_id: int, rows: List[Dict]) -> List[Dict]:
    clauses = [dict(r) for r in query(conn, "SELECT * FROM clauses WHERE doc_id=? ORDER BY id", (doc_id,))]
    covered = {r["clause_id"] for r in rows}
    out = []
    for c in clauses:
        if set(json_load(c["kinds"], [])) & ELIGIBLE and c["id"] not in covered:
            out.append({"no": c["no"], "heading": c["heading"], "kinds": json_load(c["kinds"], [])})
    return out


def qa_regression(conn, limit: int = 0) -> Dict:
    cases = json.loads(QA_CASES_PATH.read_text(encoding="utf-8"))
    if limit and limit > 0:
        cases = cases[:limit]
    rows = []
    for case in cases:
        r = answer_question(conn, case["q"], log=False)
        top = r["sources"][0] if r.get("sources") else {}
        expect_refused = bool(case.get("expect_refused"))
        if expect_refused:
            passed = bool(r["refused"])
        else:
            passed = (not r["refused"]) and any(s.get("no") == case.get("expect_clause_no") for s in r.get("sources", [])[:1])
        rows.append({
            "category": case.get("category", "其他"),
            "q": case["q"],
            "expected": "拒答" if expect_refused else f"第 {case.get('expect_clause_no')} 条",
            "actual": "拒答" if r["refused"] else f"第 {top.get('no', '—')} 条",
            "score": r.get("score", 0),
            "refused": bool(r["refused"]),
            "clause_no": top.get("no", ""),
            "answer": r.get("answer", ""),
            "passed": passed,
        })
    total = len(rows)
    passed = sum(1 for x in rows if x["passed"])
    refused = sum(1 for x in rows if x["refused"])
    expect_refused = sum(1 for c in cases if c.get("expect_refused"))
    return {
        "summary": {"total": total, "passed": passed, "failed": total - passed,
                    "refused": refused, "expect_refused": expect_refused,
                    "pass_rate": round(passed / total, 3) if total else 0},
        "rows": rows,
    }


def build_quality(conn, doc_id: int, limit: int = 20) -> Dict:
    doc = query_one(conn, "SELECT * FROM docs WHERE id=?", (doc_id,))
    if not doc:
        raise ValueError("文件不存在")
    rows = _all_questions(conn, doc_id)
    bank = score_bank(conn, doc_id)
    try:
        diag = diagnose_doc(conn, doc_id)
    except Exception as exc:  # 诊断失败不应让质量页整体 500
        diag = {"status": "failed", "stats": {"reverse_failed": 0, "clauses_reparsed": 0, "excluded": 0},
                "issues": [{"severity": "error", "message": f"诊断失败：{exc}"}]}
    qa = qa_regression(conn)
    sample = _sample(rows, doc_id, limit)
    defects = [r for r in rows if r["verdict"] != "通过"]
    coverage = bank.get("coverage", {})
    reverse_failed = diag.get("stats", {}).get("reverse_failed", 0)
    failed = bank.get("score", 0) < 85 or qa["summary"]["passed"] < 18 or reverse_failed > 0
    attention = bool(defects) or diag.get("status") in ("attention", "failed")
    status = "failed" if failed else ("attention" if attention else "ok")
    overview = {
        "status": status,
        "bank_score": bank.get("score", 0),
        "bank_passed": bank.get("passed", False),
        "coverage": coverage,
        "traceability": bank.get("detail", {}).get("traceability", 0),
        "answer_consistency": bank.get("detail", {}).get("answer_consistency", 0),
        "distractor": bank.get("detail", {}).get("distractor", 0),
        "repetition": bank.get("detail", {}).get("repetition", 0),
        "qa_passed": qa["summary"]["passed"],
        "qa_total": qa["summary"]["total"],
        "qa_refused": qa["summary"]["refused"],
        "reverse_failed": reverse_failed,
        "defect_count": len(defects),
        "question_count": len(rows),
        "clause_count": diag.get("stats", {}).get("clauses_reparsed", 0),
        "excluded_lines": diag.get("stats", {}).get("excluded", 0),
    }
    return {
        "generated_at": _now(),
        "doc": {k: doc[k] for k in ("id", "code", "title", "version", "effective_date", "clause_count")},
        "overview": overview,
        "distribution": _distribution(rows),
        "uncovered": _uncovered(conn, doc_id, rows),
        "sample": sample,
        "defects": defects,
        "qa": qa,
        "diagnostics": {
            "status": diag.get("status"),
            "stats": diag.get("stats", {}),
            "issues": diag.get("issues", []),
        },
    }


def _md_escape(v) -> str:
    return str(v if v is not None else "").replace("|", "\\|").replace("\n", " ")


def report_markdown(payload: Dict) -> str:
    o = payload["overview"]
    d = payload["doc"]
    qa = payload["qa"]
    lines = [
        "# 药培通质量抽检报告",
        "",
        f"- 生成时间：{payload['generated_at']}",
        f"- 文件：{d.get('title')} · V{d.get('version')} · {d.get('code')}（doc_id={d.get('id')}）",
        f"- 结论：**{ {'ok': '通过', 'attention': '需人工看一眼', 'failed': '不通过'}.get(o['status'], o['status']) }**",
        "",
        "## 一、结论摘要",
        "",
        "| 指标 | 结果 | 门槛/说明 |",
        "| --- | --- | --- |",
        f"| 题库分 | {o['bank_score']} | ≥85 才允许发布 |",
        f"| 可考条款覆盖 | {o['coverage'].get('covered', 0)}/{o['coverage'].get('eligible', 0)} | ≥60% 满分 30 分 |",
        f"| 溯源分 | {o['traceability']} | quote 必须是原文子串 |",
        f"| 问答回归 | {o['qa_passed']}/{o['qa_total']} | 门槛 ≥18/20 |",
        f"| 回读失败 | {o['reverse_failed']} | 必须为 0 |",
        f"| 抽检缺陷 | {o['defect_count']} | 结构性问题必须为 0 |",
        "",
        "## 二、题库分布",
        "",
        "| 维度 | 分布 |",
        "| --- | --- |",
    ]
    for k, v in payload["distribution"].items():
        lines.append(f"| {k} | {_md_escape(v)} |")
    lines += ["", "## 三、题库抽检明细", "",
              "| ID | 题型 | 模板 | 条款 | 题干 | 检查项 | 结论 |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for r in payload["sample"]:
        bad = r["failed_checks"]
        checks = "全部通过" if not bad else "、".join(CHECK_LABEL.get(x, x) for x in bad)
        lines.append(f"| {r['id']} | {r['qtype']} | {r['template']} | {_md_escape(r['clause_no'])} | {_md_escape(r['stem'][:60])} | {checks} | {r['verdict']} |")
    lines += ["", "## 四、缺陷清单", ""]
    if not payload["defects"]:
        lines.append("没有结构性缺陷。")
    else:
        lines += ["| ID | 条款 | 结论 | 说明 |", "| --- | --- | --- | --- |"]
        for r in payload["defects"]:
            lines.append(f"| {r['id']} | {_md_escape(r['clause_no'])} | {r['verdict']} | {_md_escape('、'.join(r['flags']))} |")
    lines += ["", "## 五、问答回归", "",
              "| 分类 | 问题 | 期望 | 实际 | 相关度 | 结论 |",
              "| --- | --- | --- | --- | --- | --- |"]
    for r in qa["rows"]:
        lines.append(f"| {r['category']} | {_md_escape(r['q'])} | {r['expected']} | {r['actual']} | {r['score']} | {'通过' if r['passed'] else '未通过'} |")
    lines += ["", "## 六、切分诊断", "",
              f"- 诊断状态：{payload['diagnostics']['status']}",
              f"- 重切条款：{payload['diagnostics']['stats'].get('clauses_reparsed', 0)} 条",
              f"- 回读失败：{payload['diagnostics']['stats'].get('reverse_failed', 0)} 条",
              f"- 未归入行：{payload['diagnostics']['stats'].get('excluded', 0)} 行", "",
              "问题清单："]
    for i in payload["diagnostics"]["issues"]:
        lines.append(f"- [{i.get('severity')}] {i.get('message')}")
    lines += ["", "## 七、复现", "",
              "```bash",
              "cd gmp-train",
              "py tools/quality_report.py --doc-id " + str(d.get("id")) + " --limit 20",
              "```"]
    return "\n".join(lines) + "\n"


def export_xlsx(payload: Dict) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "总览"
    rows = [
        ("生成时间", payload["generated_at"]),
        ("文件", f"{payload['doc'].get('title')} V{payload['doc'].get('version')}"),
        ("题库分", payload["overview"]["bank_score"]),
        ("覆盖", f"{payload['overview']['coverage'].get('covered')}/{payload['overview']['coverage'].get('eligible')}"),
        ("问答回归", f"{payload['overview']['qa_passed']}/{payload['overview']['qa_total']}"),
        ("回读失败", payload["overview"]["reverse_failed"]),
        ("缺陷数", payload["overview"]["defect_count"]),
        ("结论", payload["overview"]["status"]),
    ]
    ws.append(["指标", "结果"])
    for row in rows:
        ws.append(row)
    ws2 = wb.create_sheet("题库抽检")
    ws2.append(["ID", "题型", "模板", "难度", "状态", "条款号", "题干", "答案", "检查", "结论"])
    for r in payload["sample"]:
        checks = "全部通过" if not r["failed_checks"] else "、".join(CHECK_LABEL.get(x, x) for x in r["failed_checks"])
        ws2.append([r["id"], r["qtype"], r["template"], r["difficulty"], r["status"],
                    r["clause_no"], r["stem"], r["answer_text"], checks, r["verdict"]])
    ws3 = wb.create_sheet("问答回归")
    ws3.append(["分类", "问题", "期望", "实际", "相关度", "结论", "回答"])
    for r in payload["qa"]["rows"]:
        ws3.append([r["category"], r["q"], r["expected"], r["actual"], r["score"],
                    "通过" if r["passed"] else "未通过", r["answer"]])
    ws4 = wb.create_sheet("缺陷清单")
    ws4.append(["ID", "条款", "结论", "说明", "题干"])
    for r in payload["defects"]:
        ws4.append([r["id"], r["clause_no"], r["verdict"], "、".join(r["flags"]), r["stem"]])
    for sheet, widths in [(ws, [18, 70]), (ws2, [8, 10, 16, 8, 10, 10, 55, 18, 38, 10]),
                          (ws3, [10, 42, 20, 20, 8, 8, 80]), (ws4, [8, 10, 10, 40, 60])]:
        for i, w in enumerate(widths, start=1):
            sheet.column_dimensions[get_column_letter(i)].width = w
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="2F6F62")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = EXPORT_DIR / f"质量抽检_{stamp}.xlsx"
    wb.save(path)
    return path


def build_quality_report(conn, doc_id: int, limit: int = 20) -> Dict:
    payload = build_quality(conn, doc_id, limit)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    md = REPORT_DIR / f"质量抽检报告_{stamp}.md"
    js = REPORT_DIR / f"质量抽检报告_{stamp}.json"
    md.write_text(report_markdown(payload), encoding="utf-8")
    js.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    xlsx = export_xlsx(payload)
    return {"payload": payload, "markdown": str(md), "json": str(js), "xlsx": str(xlsx),
            "summary": payload["overview"], "qa": payload["qa"]["summary"]}