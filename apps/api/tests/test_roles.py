def test_candidate_cannot_create_business_context_pack(client, candidate_headers):
    response = client.post(
        "/v1/business-context/packs",
        headers=candidate_headers,
        json={
            "name": "assessment",
            "role_focus": "junior_data_analyst",
            "role_context": {
                "onet_soc_code": "15-2051.00",
                "business_unit": "Analytics",
                "tools": ["sql_workspace"],
            },
            "job_description": "JD",
            "core_task_description": "Review a funnel drop and explain the highest-value checks.",
            "materials_hints": [{"name": "funnel.csv", "hint": "funnel.csv"}],
            "examples": [],
            "constraints": {},
        },
    )
    assert response.status_code == 403
