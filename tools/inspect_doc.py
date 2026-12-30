# -*- coding: utf-8 -*-
"""解析自检：打印块数、条款数、类型分布、未归类数、前 5 条，并写 JSON 报告。"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import REPORT_DIR  # noqa: E402
from app.services.clause_parser import parse_clauses  # noqa: E402
from app.services.doc_parser import DocParseError, parse_file  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="条款切分自检")
    parser.add_argument("file")
    args = parser.parse_args()
    try:
        parsed = parse_file(args.file, Path(args.file).name)
    except DocParseError as exc:
        print(f"解析失败：{exc.message}", file=sys.stderr)
        return 3
    clauses = parse_clauses(parsed.blocks)
    kinds = Counter()
    unparsed = 0
    for c in clauses:
        kinds.update(c.kinds)
        unparsed += c.unparsed
    print(f"文件：{args.file}")
    print(f"块数：{len(parsed.blocks)}  条款数：{len(clauses)}  未归类：{kinds.get('general', 0)}  兜底段落：{unparsed}")
    print("类型分布：" + "，".join(f"{k}={v}" for k, v in kinds.most_common()))
    print("前 5 条：")
    for c in clauses[:5]:
        print(f"  {c.no:<10} {c.text[:30].replace(chr(10), ' ')}  {','.join(c.kinds)}")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report = {
        "file": args.file,
        "code": parsed.code,
        "title": parsed.title,
        "version": parsed.version,
        "blocks": len(parsed.blocks),
        "clauses": len(clauses),
        "kinds_stat": dict(kinds),
        "unparsed": unparsed,
        "top5": [{"no": c.no, "heading": c.heading, "preview": c.text[:60], "kinds": c.kinds} for c in clauses[:5]],
    }
    out = REPORT_DIR / f"{Path(args.file).stem}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"报告：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())