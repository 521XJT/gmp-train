# -*- coding: utf-8 -*-
"""题库打分 CLI：低于 85 退出码 2。"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import BANK_PASS_SCORE  # noqa: E402
from app.db import connect  # noqa: E402
from app.services.bank_score import BankScoreError, score_bank  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="题库打分器")
    parser.add_argument("--doc-id", type=int, required=True)
    parser.add_argument("--fix-suggest", action="store_true", help="只打印修改建议")
    args = parser.parse_args()
    conn = connect()
    try:
        result = score_bank(conn, args.doc_id)
    except BankScoreError as exc:
        print(str(exc), file=sys.stderr)
        return 4
    print(f"文件 doc_id={args.doc_id}  题目 {result['question_count']} 道")
    print(f"总分：{result['score']}  （及格线 {BANK_PASS_SCORE}）")
    for k, v in result["detail"].items():
        print(f"  {k:<20} {v}")
    print(f"覆盖：{result['coverage']}")
    print("最差 5 题：")
    for item in result["worst5"]:
        print(f"  题 {item['question_id'] or '-'}  扣 {item['deduct']} 分：{item['reason']}")
    if args.fix_suggest:
        print("修改建议：")
        for item in result["items"]:
            print(f"  - [{item['scope']}] {item['reason']}")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["score"] >= BANK_PASS_SCORE else 2


if __name__ == "__main__":
    raise SystemExit(main())