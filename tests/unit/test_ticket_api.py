from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import create_app


def test_database_outage_has_redacted_error_for_all_ticket_routes(
    auth_settings,
    jwks_server,
    signed_token,
):
    with TestClient(create_app(auth_settings)) as client:
        client.headers["Authorization"] = "Bearer " + signed_token()
        responses = [
            client.get("/tickets"),
            client.get(f"/tickets/{uuid4()}"),
            client.post(
                "/tickets",
                json={
                    "order_id": str(uuid4()),
                    "category": "refund",
                    "summary": "private complaint",
                },
            ),
        ]
    for response in responses:
        assert response.status_code == 503
        assert response.json()["error_code"] == "DATABASE_UNAVAILABLE"
        assert response.headers["cache-control"] == "no-store"
        assert "private" not in response.text
    assert responses[0].json()["retryable"]
    assert responses[1].json()["retryable"]
    assert not responses[2].json()["retryable"]


def test_request_validation_and_openapi_agree(auth_settings):
    app = create_app(auth_settings)
    schema = app.openapi()
    assert schema["paths"]["/orders/{order_id}"]["get"]["responses"]["422"]["content"][
        "application/json"
    ]["schema"] == {"$ref": "#/components/schemas/ErrorResponse"}
    ticket_schema = schema["components"]["schemas"]["TicketCreate"]
    assert set(ticket_schema["properties"]) == {"order_id", "category", "summary"}
    assert ticket_schema["additionalProperties"] is False
    assert schema["paths"]["/tickets"]["post"]["security"] == [{"Auth0AccessToken": []}]
    with TestClient(app) as client:
        response = client.get("/orders/not-a-uuid", headers={"Authorization": "Bearer invalid"})
        assert response.status_code == 401
