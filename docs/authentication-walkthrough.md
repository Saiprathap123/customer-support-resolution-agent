# Authentication: from browser login to verified API identity

Auth0 runs the login page and signs access tokens. FastAPI uses PyJWT to verify those
tokens against Auth0's public signing keys. We do not handle passwords or store tokens.
The current endpoint, `GET /auth/me`, returns only a verified subject and issuer.

Authentication answers **who is calling?** Authorization answers **which records and
actions can this person access?** The [ownership slice](ownership-walkthrough.md) binds
verified identities to tenant/customer or staff records. A token alone grants no business access.

## Your dashboard task

Your existing custom API is `https://support-resolution.example/api`. This is the token
audience: an identifier, not a website we need to deploy. The separate Auth0 Management
API manages Auth0 itself; its tokens are rejected by our API.

1. In Auth0, open Applications > Applications > Create Application.
2. Name it **Support Resolution Dev Login** and choose **Single Page Web Application**.
3. In Settings, set Allowed Callback URLs to
   `http://127.0.0.1:8000/docs/oauth2-redirect` and Allowed Web Origins to
   `http://127.0.0.1:8000`. Save the changes.
4. Confirm the application allows Authorization Code grants, uses token endpoint
   authentication method **None**, and has an enabled login connection. Confirm the
   custom API signing algorithm is **RS256**. Keep the default interactive user consent
   behavior; do not grant Management API access to this client.
5. Copy the public **Client ID** into your ignored `.env`:

```dotenv
AUTH0_DOMAIN=dev-agjckleyhel206h2.us.auth0.com
AUTH0_AUDIENCE=https://support-resolution.example/api
AUTH0_CLIENT_ID=your-public-spa-client-id
```

The Client ID, domain and audience are public configuration. No client secret, payment
key or LLM key is needed. Keep passwords, access tokens and any dashboard secrets private.
Creating this development SPA client does not choose our final frontend framework.

## Run the manual login check

```powershell
uv sync --locked
uv run --locked uvicorn app.main:create_app --factory --reload --host 127.0.0.1 --no-access-log
```

Open `http://127.0.0.1:8000/docs`, select **Authorize**, confirm the public Client ID
and `openid` scope, then authorize through Auth0. Swagger uses Authorization Code with
PKCE: it proves the same browser that started login is exchanging the authorization
code. An SPA must not submit a client secret. Swagger supplies our custom audience.

Try `GET /auth/me`. Expect a 200 response with your `subject` and our Auth0 `issuer`.
Use **Logout** in Swagger to clear its authorization. Refreshing the page also clears
Swagger's token because persistent authorization is disabled. The Auth0 login session
can still exist; Swagger logout does not terminate that separate session.

This hosted login check must be performed manually. Automated tests use in-memory RSA
keys and simulated key-server responses, so they verify our code without your account.

## What the files do

| File | Responsibility |
| --- | --- |
| `app/config.py` | Validate domain/audience together; restrict this prototype to Auth0-hosted domains. |
| `app/auth/tokens.py` | Verify signature, issuer, audience, expiry and required claims; return a small identity. |
| `app/api/auth.py` | Extract one Bearer credential, declare Swagger security, expose `/auth/me`. |
| `app/schemas/common.py` | Share the typed error response between health and authentication endpoints. |
| `tests/unit/test_auth_tokens.py` | Exercise real cryptographic verification, failures, cache and key rotation. |
| `tests/unit/test_auth_api.py` | Check HTTP status, redaction, duplicate headers and OpenAPI login configuration. |

We pin verification to RS256 and to the configured HTTPS key server; token headers
cannot supply a different key URL. The SDK caches key sets for five minutes and applies
a 30-second refresh cooldown to unknown key IDs. Provider requests have a three-second
socket timeout. This is not a deployment-wide request rate limit or end-to-end deadline.
JWTs permit 30 seconds of clock skew; synchronize the deployment clock. Approval expiry
will be checked independently when that workflow is built.

## Responses and limits

- **401 / INVALID_ACCESS_TOKEN:** missing, malformed, expired or otherwise invalid token.
  A frontend ID token or a Management API token has the wrong audience.
- **503 / AUTH_UNAVAILABLE:** authentication is unconfigured, or the key provider cannot
  supply usable keys. Existing unexpired cached keys remain usable during network/HTTP
  failures. Malformed provider key data clears the cache and fails closed.
- `/health` and `/ready` stay public. Readiness currently checks PostgreSQL, not Auth0.
- Token verification itself grants no role, ownership or financial permissions. Business
  endpoints resolve current database bindings. Raw claims never become access parameters.
- Custom Auth0 domains, production browser session design, rate limits and hosted
  deployment remain later work. Swagger is a local developer tool.

Application request logs omit URLs, bodies and credentials. Uvicorn access logging is
disabled by the application because OAuth callback URLs contain authorization codes.
Future reverse-proxy logs must also avoid recording callback query strings.

References: [Auth0 access-token validation](https://auth0.com/docs/secure/tokens/access-tokens/validate-access-tokens),
[PyJWT verification and JWKS client](https://pyjwt.readthedocs.io/en/stable/api.html).
