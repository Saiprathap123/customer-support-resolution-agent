from fastapi.testclient import TestClient

from app.main import create_app


def test_database_failure_after_valid_authentication_is_redacted(
    auth_settings,
    jwks_server,
    signed_token,
):
    with TestClient(create_app(auth_settings)) as client:
        response = client.get("/auth/access", headers={"Authorization": "Bearer " + signed_token()})
    assert response.status_code == 503
    assert response.json() == {
        "success": False,
        "error_code": "DATABASE_UNAVAILABLE",
        "retryable": True,
        "message": "Database operation is unavailable",
    }
    assert response.headers["cache-control"] == "no-store"


def test_business_paths_require_authentication_with_no_database(auth_settings):
    with TestClient(create_app(auth_settings)) as client:
        for path in ("/auth/access", "/orders/00000000-0000-0000-0000-000000000001"):
            response = client.get(path)
            assert response.status_code == 401
            assert response.headers["www-authenticate"] == "Bearer"
