# -*- coding: utf-8 -*-
"""页面与接口冒烟：任一失败退出码 2。"""
import sys
import time

import httpx

BASE = "http://127.0.0.1:8020"

PAGES = [
    ("/", "药培通"),
    ("/dashboard", "文件改了"),
    ("/docs", "文件与条款"),
    ("/bank", "题库"),
    ("/exam", "考核"),
    ("/records", "学情"),
    ("/qa", "知识库问答"),
    ("/docs/diagnose?doc_id=1", "切分诊断"),
    ("/quality", "质量抽检"),
    ("/search?q=偏差", "全局条款搜索"),
]
APIS = [
    ("/health", "ok"),
    ("/api/status", "docs"),
    ("/api/docs", "items"),
    ("/api/bank", "total"),
    ("/api/exams", "items"),
    ("/api/users", "items"),
    ("/api/filters", "docs"),
    ("/api/analytics/overview", "attempts"),
    ("/api/records", "total"),
    ("/api/docs/1/diagnose", "status"),
    ("/api/quality?doc_id=1&limit=5", "overview"),
    ("/api/search?q=偏差", "items"),
]


def main():
    ok = True
    try:
        client = httpx.Client(base_url=BASE, timeout=15)
        client.get("/health")
    except Exception as exc:
        print(f"无法连接 {BASE}：{exc}")
        return 2
    print(f"{'路径':<34}{'状态':<8}{'耗时':<10}{'关键文案':<10}")
    print("-" * 70)
    for path, keyword in PAGES:
        t0 = time.time()
        try:
            r = client.get(path)
            ms = (time.time() - t0) * 1000
            hit = keyword in r.text
            ok = ok and r.status_code == 200 and hit
            print(f"{path:<34}{r.status_code:<8}{ms:>7.1f}ms  {('命中' if hit else '缺失')}")
        except Exception as exc:
            ok = False
            print(f"{path:<34}ERROR   {exc}")
    for path, keyword in APIS:
        t0 = time.time()
        try:
            r = client.get(path)
            ms = (time.time() - t0) * 1000
            hit = keyword in r.text
            ok = ok and r.status_code == 200 and hit
            print(f"{path:<34}{r.status_code:<8}{ms:>7.1f}ms  {('命中' if hit else '缺失')}")
        except Exception as exc:
            ok = False
            print(f"{path:<34}ERROR   {exc}")
    client.close()
    print("-" * 70)
    print("冒烟通过" if ok else "冒烟失败")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())