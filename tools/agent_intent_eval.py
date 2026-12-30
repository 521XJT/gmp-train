# -*- coding: utf-8 -*-
"""意图路由评估 CLI：打印每个意图的命中率和未命中样例。"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import BASE_DIR  # noqa: E402
from app.services.intent_router import route  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="智能体语义意图回归")
    parser.add_argument("--cases", default=str(BASE_DIR / "app" / "data" / "agent_intent_cases.json"))
    parser.add_argument("--threshold", type=float, default=0.9)
    args = parser.parse_args()
    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    total = Counter(); hit = Counter(); bad = []
    for c in cases:
        total[c["intent"]] += 1
        got = route(c["message"])["intent"]
        if got == c["intent"]:
            hit[c["intent"]] += 1
        else:
            bad.append((c["message"], c["intent"], got, route(c["message"])["confidence"]))
    accuracy = (len(cases) - len(bad)) / len(cases)
    print(f"总准确率：{len(cases) - len(bad)}/{len(cases)} = {accuracy:.1%}")
    for k in sorted(total):
        print(f"  {k:<14} {hit[k]}/{total[k]}")
    if bad:
        print("未命中：")
        for row in bad:
            print("  ", row)
    return 0 if accuracy >= args.threshold else 2


if __name__ == "__main__":
    raise SystemExit(main())