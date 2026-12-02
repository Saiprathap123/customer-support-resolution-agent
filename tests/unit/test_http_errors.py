from fastapi.testclient import TestClient

from app.main import create_app


def test_malformed_body_error_is_typed_and_not_cacheable(auth_settings):
    with TestClient(create_app(auth_settings)) as client:
        response = client.post(
            "/tickets", content=b"\xff", headers={"Content-Type": "application/json"}
        )
    assert response.status_code == 400
    assert response.json()["error_code"] == "INVALID_REQUEST"
    assert response.headers["cache-control"] == "no-store"


def test_routing_errors_keep_required_headers(settings):
    with TestClient(create_app(settings)) as client:
        response = client.post("/health")
        missing = client.get("/undefined-route")
    assert response.status_code == 405
    assert "GET" in response.headers["allow"]
    assert response.headers["cache-control"] == "no-store"
    assert missing.status_code == 404
    assert missing.json()["error_code"] == "HTTP_ERROR"
