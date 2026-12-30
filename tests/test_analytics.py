# -*- coding: utf-8 -*-
from openpyxl import load_workbook

from app.services import analytics
from app.services.seed_demo import reset_demo
from tests.conftest import doc_id_by_version


def test_overview_should_match_seed(demo):
    ov = analytics.overview(demo)
    assert ov["attempts"] == 60
    assert ov["pending_retake"] == 30
    assert 0 < ov["pass_rate"] < 100


def test_weak_clauses_should_require_at_least_three_attempts(demo):
    doc_id = doc_id_by_version(demo, "3.2")
    items = analytics.weak_clauses(demo, doc_id)
    assert items
    assert all(x["attempts"] >= 3 for x in items)
    assert any(x["clause_no"] in {"5.3", "5.3（一）", "5.3（二）", "5.4"} for x in items)


def test_heatmap_should_have_matching_rows_and_cells(demo):
    doc_id = doc_id_by_version(demo, "3.2")
    hm = analytics.heatmap(demo, doc_id, top=15)
    assert len(hm["posts"]) == 5
    assert hm["clauses"]
    for clause in hm["clauses"]:
        assert len(clause["cells"]) == len(hm["posts"])


def test_heatmap_should_fallback_to_old_version_when_new_has_no_attempts(demo):
    new_id = doc_id_by_version(demo, "3.3")
    hm = analytics.heatmap(demo, new_id)
    assert hm["requested_doc_id"] == new_id
    assert hm["doc_id"] != new_id
    assert hm["clauses"]


def test_version_stats_should_distinguish_versions(demo):
    items = analytics.version_stats(demo, "SOP-QA-012")
    by = {x["version"]: x for x in items}
    assert by["3.2"]["attempts"] == 60
    assert by["3.3"]["attempts"] == 0
    assert by["3.2"]["pass_rate"] > 0


def test_records_filter_by_post_should_work(demo):
    res = analytics.query_records(demo, post="偏差处理", page=1, size=50)
    assert res["total"] > 0
    assert all(x["post"] == "偏差处理" for x in res["items"])


def test_export_xlsx_should_have_two_sheets_and_same_rows(demo):
    path = analytics.export_records(demo, {})
    wb = load_workbook(path)
    assert wb.sheetnames == ["台账", "薄弱项"]
    ws = wb["台账"]
    assert [c.value for c in ws[1]] == ["姓名", "岗位", "班组", "文件", "版本", "分数", "是否通过", "错题条款", "签字时间"]
    records_total = demo.execute("SELECT COUNT(*) c FROM records").fetchone()["c"]
    assert ws.max_row - 1 == records_total
    ws2 = wb["薄弱项"]
    assert [c.value for c in ws2[1]][:3] == ["条款号", "条款摘要", "参考人次"]


def test_learner_profile_should_have_five_dimensions_and_attribution(demo):
    from app.db import query_one
    doc_id = doc_id_by_version(demo, "3.2")
    user = query_one(demo, """SELECT u.id FROM users u JOIN attempts a ON a.user_id=u.id
        WHERE a.submitted_at IS NOT NULL LIMIT 1""")
    p = analytics.learner_profile(demo, doc_id, user["id"])
    assert p["found"] and p["has_data"]
    assert [d["key"] for d in p["radar"]] == ["coverage", "accuracy", "pass_rate", "currency", "weakest_type"]
    assert all(0 <= d["score"] <= 100 for d in p["radar"])
    assert p["summary"]
    for item in p["attribution"]["group"]:
        assert item["global_rate"] >= 50


def test_learner_profile_without_attempt_should_return_zero_radar(demo):
    from app.db import query_one
    doc_id = doc_id_by_version(demo, "3.3")
    user = query_one(demo, "SELECT id FROM users ORDER BY id DESC LIMIT 1")
    p = analytics.learner_profile(demo, doc_id, user["id"])
    assert p["found"] is True
    assert p["has_data"] is False
    assert all(d["score"] == 0 for d in p["radar"])


def test_seed_twice_should_be_identical(demo):
    a = reset_demo(demo)
    b = reset_demo(demo)
    assert a == b