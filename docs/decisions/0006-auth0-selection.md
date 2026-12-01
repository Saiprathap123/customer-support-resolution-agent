# ADR 0006: Select Auth0 for the upcoming authentication feature

Status: accepted by the user, 2026-12-01; integration not implemented.

## Context and decision

Use Auth0 for hosted identity/login rather than implement password storage, account
recovery and identity-provider integration inside our FastAPI application. The user
selected Auth0 after comparison with Supabase Auth and Clerk. Recheck plan capabilities
and costs before a real merchant pilot; a free prototype plan is not a deployment guarantee.

FastAPI remains the Python business backend. It will validate access-token signatures,
issuer, audience and expiry, then enforce identity mapping, tenant membership, roles,
ownership and financial controls server-side. Auth0 login alone cannot authorize an
order lookup or refund. Do not trust client-submitted tenant/customer/reviewer identities.

## Implementation work still to discuss

- Customer, operator and reviewer permissions, and reviewer self-approval policy.
- Explicit linking of Auth0 subjects to customer/staff records; seeded placeholder
  subjects are not real Auth0 accounts. No automatic ownership grants by email matching.
- Browser login/session design and token storage, API/Swagger login for the backend
  milestone, configuration, test isolation and key rotation/failure behavior.

Tests should validate tokens and authorization without requiring live Auth0 calls on
every CI run. Manual hosted-login verification is a separate integration check.

## Frontend remains deferred

The proposed interface is a support-team console and small customer form. React or
Next.js will be decided when UI work begins. Next.js adds routing/rendering features;
it does not make reusable UI components exclusive to that framework. Component libraries
such as shadcn/ui can support multiple React setups. Business/financial APIs stay in
FastAPI whichever frontend is chosen.

References:
- https://auth0.com/docs/quickstart/backend/fastapi
- https://auth0.com/pricing
- https://nextjs.org/docs
- https://ui.shadcn.com/docs/installation
