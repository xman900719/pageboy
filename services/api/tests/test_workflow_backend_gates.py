from __future__ import annotations


def test_be01_school_item_analysis_requires_confirmed_item(client, auth):
    ex = client.post(
        "/api/school-exams",
        json={
            "subject": "math",
            "title": "虚构测试数据 · BE-01 门禁测试",
            "exam_date": "2026-11-20",
            "max_points": 100,
            "earned_points": 70,
        },
        headers=auth,
    )
    assert ex.status_code == 201, ex.text
    exam_id = ex.json()["id"]

    draft_resp = client.post(
        f"/api/school-exams/{exam_id}/items",
        json={
            "items": [
                {
                    "question_label": "25",
                    "knowledge_id": "math.func.quadratic",
                    "max_points": 10,
                    "earned_points": 4,
                    "scoring_origin": "ocr_draft",
                    "confirmed_by_user": False,
                }
            ]
        },
        headers=auth,
    )
    assert draft_resp.status_code == 201, draft_resp.text
    item_id = draft_resp.json()["items"][0]["id"]

    # 反例：未确认草稿直调 analysis 必须返回 409 SCHOOL_ITEM_NOT_CONFIRMED
    blocked = client.post(
        f"/api/school-exams/{exam_id}/items/{item_id}/analysis",
        json={"error_category": "concept", "error_note": "跳步写入"},
        headers=auth,
    )
    assert blocked.status_code == 409
    assert blocked.json()["detail"] == "SCHOOL_ITEM_NOT_CONFIRMED"

    # 正例：人工确认逐题后允许写入失分分析
    confirmed = client.post(
        f"/api/school-exams/{exam_id}/items/{item_id}/confirm",
        json={"knowledge_id": "math.func.quadratic", "earned_points": 4, "confirmed_by_human": True},
        headers=auth,
    )
    assert confirmed.status_code == 200, confirmed.text
    ok = client.post(
        f"/api/school-exams/{exam_id}/items/{item_id}/analysis",
        json={"error_category": "concept", "error_note": "已确认后写入"},
        headers=auth,
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["error_category"] == "concept"


def test_be03_single_node_review_rejects_whitespace_only(client, auth):
    seeded = client.post("/api/admin/knowledge/candidates/seed?subject=math", headers=auth)
    assert seeded.status_code in (200, 201), seeded.text
    cands = client.get("/api/admin/knowledge/candidates?subject=math", headers=auth)
    assert cands.status_code == 200
    node_id = cands.json()[0]["id"]

    # 反例：纯空格 reviewer_id 或 review_opinion 必须被拒绝
    bad_reviewer = client.post(
        f"/api/admin/knowledge/nodes/{node_id}/review",
        json={"review_status": "approved", "reviewer_id": "   ", "review_opinion": "同意"},
        headers=auth,
    )
    assert bad_reviewer.status_code == 422

    bad_opinion = client.post(
        f"/api/admin/knowledge/nodes/{node_id}/review",
        json={"review_status": "approved", "reviewer_id": "expert_1", "review_opinion": " \t\n "},
        headers=auth,
    )
    assert bad_opinion.status_code == 422

    # 正例：非空审核人及意见允许通过
    ok = client.post(
        f"/api/admin/knowledge/nodes/{node_id}/review",
        json={"review_status": "approved", "reviewer_id": "expert_1", "review_opinion": "符合课标要求"},
        headers=auth,
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["review_status"] == "approved"


def test_be05_admin_p2_questions_readonly_list(client, auth):
    resp = client.get("/api/admin/p2/questions", headers=auth)
    assert resp.status_code == 200, resp.text
    assert "items" in resp.json() and isinstance(resp.json()["items"], list)

    filtered = client.get("/api/admin/p2/questions?specialty=math_function&status=draft", headers=auth)
    assert filtered.status_code == 200, filtered.text
    assert isinstance(filtered.json()["items"], list)


def test_be06_admin_textbook_index_readonly(client, auth):
    resp = client.get("/api/admin/textbook-index", headers=auth)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert len(data["books"]) == 6
    assert len(data["entries"]) == 192
    # 未审正式映射保持空缺
    assert all(e["knowledge_codes"] == [] for e in data["entries"])
