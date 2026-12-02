from fastapi.testclient import TestClient

from app.main import create_app


def test_identity_endpoint_requires_bearer_token(auth_settings):
    with TestClient(create_app(auth_settings)) as client:
        for headers in ({}, {"Authorization": "Basic private"}, {"Authorization": "Bearer"}):
            response = client.get("/auth/me", headers=headers)
            assert response.status_code == 401
            assert response.headers["www-authenticate"] == "Bearer"
            assert response.headers["cache-control"] == "no-store"
            assert response.json()["error_code"] == "INVALID_ACCESS_TOKEN"


def test_valid_identity_does_not_expose_claims_or_need_database(
    auth_settings,
    jwks_server,
    signed_token,
):
    with TestClient(create_app(auth_settings)) as client:
        response = client.get(
            "/auth/me",
            headers={
                "Authorization": "Bearer "
                + signed_token(
                    {
                        "email": "private@example.test",
                        "permissions": ["approve:refunds"],
                    }
                )
            },
        )
    assert response.status_code == 200
    assert response.json() == {
        "subject": "auth0|test-user",
        "issuer": "https://test-tenant.us.auth0.com/",
    }
    assert response.headers["cache-control"] == "no-store"


def test_invalid_access_token_is_redacted(auth_settings, jwks_server, signed_token):
    token = signed_token({"aud": "other-api"})
    with TestClient(create_app(auth_settings)) as client:
        response = client.get("/auth/me", headers={"Authorization": "Bearer " + token})
    assert response.status_code == 401
    assert not response.json()["retryable"]
    assert token not in response.text


def test_provider_failure_is_redacted(auth_settings, jwks_server, signed_token):
    jwks_server.error = TimeoutError("private")
    with TestClient(create_app(auth_settings)) as client:
        response = client.get("/auth/me", headers={"Authorization": "Bearer " + signed_token()})
    assert response.status_code == 503
    assert response.json()["retryable"]
    assert "private" not in response.text


def test_duplicate_authorization_headers_are_rejected(auth_settings, signed_token):
    with TestClient(create_app(auth_settings)) as client:
        response = client.get(
            "/auth/me",
            headers=[
                ("Authorization", "Bearer " + signed_token()),
                ("Authorization", "Bearer other"),
            ],
        )
    assert response.status_code == 401


def test_authentication_unavailable_without_configuration(settings):
    with TestClient(create_app(settings)) as client:
        assert client.get("/health").status_code == 200
        response = client.get("/auth/me", headers={"Authorization": "Bearer opaque"})
    assert response.status_code == 503
    assert response.json()["error_code"] == "AUTH_UNAVAILABLE"


def test_swagger_login_uses_configured_issuer_and_pkce(auth_settings):
    app = create_app(auth_settings)
    scheme = app.openapi()["components"]["securitySchemes"]["Auth0AccessToken"]
    flow = scheme["flows"]["authorizationCode"]
    assert flow["authorizationUrl"] == "https://test-tenant.us.auth0.com/authorize"
    assert flow["tokenUrl"] == "https://test-tenant.us.auth0.com/oauth/token"
    assert app.swagger_ui_init_oauth["usePkceWithAuthorizationCodeGrant"]
    assert app.swagger_ui_init_oauth["additionalQueryStringParams"] == {
        "audience": auth_settings.auth0_audience,
    }
    assert app.swagger_ui_parameters["persistAuthorization"] is False
    assert "security" not in app.openapi()["paths"]["/health"]["get"]
