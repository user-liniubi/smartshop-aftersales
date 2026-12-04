from sample_data.seed import DEMO_PASSWORD


def _login_headers(
    client,
    username: str,
    password: str = DEMO_PASSWORD,
) -> dict[str, str]:
    response = client.post(
        "/auth/login",
        json={"username": username, "password": password},
    )
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_agent_skill_catalog_exposes_read_and_backend_only_capabilities(seeded_client):
    headers = _login_headers(seeded_client, "agent_demo", "Agent123!")

    response = seeded_client.get("/agent/skills", headers=headers)

    assert response.status_code == 200
    skills = {skill["name"]: skill for skill in response.json()}
    assert skills["order_lookup"]["risk_level"] == "read_only"
    assert skills["order_lookup"]["exposed_to_model"] is True
    assert skills["after_sales_eligibility"]["risk_level"] == "backend_only"
    assert skills["after_sales_eligibility"]["exposed_to_model"] is False


def test_consumer_cannot_read_agent_skill_catalog(seeded_client):
    headers = _login_headers(seeded_client, "consumer_demo")

    response = seeded_client.get("/agent/skills", headers=headers)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "agent_role_required"
