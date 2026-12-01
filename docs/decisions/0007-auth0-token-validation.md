# ADR 0007: Verify API tokens before granting business access

Status: implementation contract for the approved Auth0 milestone, 2026-12-01.

## First slice

Add token verification and GET /auth/me, returning only the verified subject and issuer.
This endpoint proves authentication; it grants no customer, tenant, staff or financial
permissions. Database identity binding and resource authorization follow in a separate
slice, before exposing customer/order business data.

Configured provider: dev-agjckleyhel206h2.us.auth0.com. Custom API audience:
https://support-resolution.example/api. These are public configuration, not secrets.
The Management API audience must not be accepted in place of our custom audience.

## Contract and threat boundaries

- Accept only Bearer access tokens verified with RS256, the configured issuer/audience,
  a nonempty bounded subject and required expiration/issued-at claims.
- Verify signature and time restrictions; permit 30 seconds of JWT clock skew. This
  does not change the separate future approval-expiry rule.
- Bound token size and header fields. Token headers/claims cannot select a key-server URL,
  tenant, role, reviewer, customer or database record.
- Use PyJWT's RSA/JWKS support, built-in thread-safe cache and refresh cooldown. No custom
  cryptography or home-grown key cache. Fetch only the configured HTTPS Auth0 endpoint.
- Bound provider requests; fail closed on invalid tokens or provider/key-set errors.
- Return stable redacted 401/503 errors; never echo tokens, raw claims or provider errors.
- With provider configuration absent, health/readiness remain usable but authentication
  is unavailable. Partial/invalid auth configuration fails validation.
- /auth/me never reads or writes business records. Return no roles or customer data.
- Swagger's development browser login uses Authorization Code with PKCE and a public
  Auth0 SPA client. This does not select the final frontend framework or production
  browser session architecture. Do not persist login tokens in Swagger local storage.

## Delivery and checks

Order: configuration/verifier with real RSA-signed unit fixtures; API dependency/error
contract and OpenAPI tests; docs/environment examples; regression, build and PR checks.
Tests must not call live Auth0. They cover valid tokens, missing/expired/wrong audience
and issuer, wrong keys/algorithms, malicious headers, unknown key IDs, cached keys and
provider failures. Existing public health/readiness behavior remains covered.

Manual hosted login is separate from offline tests: the user creates the development
client and performs the Swagger login. Domain, audience and public Client ID can be shared;
passwords, access tokens, client secrets and Management API credentials stay private.

The seed feature PR remains independent; this branch starts at main. There are no schema
changes, staff grants, financial execution, new frontend or model calls in this slice.

References:
- https://pyjwt.readthedocs.io/en/stable/api.html
- https://auth0.com/docs/secure/tokens/json-web-tokens/json-web-key-sets
- https://auth0.com/docs/quickstart/spa/react
