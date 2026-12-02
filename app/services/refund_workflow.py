"""Short committed database phases separated by synchronous mock-provider HTTP calls."""

from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from app.auth.tokens import Identity
from app.providers.client import MockProviderClient
from app.providers.contracts import ProviderError
from app.schemas.refunds import RefundCommand
from app.services.refunds import (
    DispatchPlan,
    prepare_refund,
    recovery_request,
    settle_refund,
)


def _dispatch(db: Session, provider: MockProviderClient, plan: DispatchPlan) -> DispatchPlan:
    if plan.request is None:
        return plan
    if plan.operation is None or plan.actor is None:
        raise RuntimeError("Dispatch requires a persisted operation and actor")
    if db.in_transaction():
        raise RuntimeError("Provider dispatch requires a committed reservation")
    receipt, failure = None, None
    try:
        receipt = provider.refund(plan.request)
    except ProviderError as exc:
        failure = exc
    with db.begin():
        operation = settle_refund(
            db, plan.operation.id, plan.request, plan.actor, receipt=receipt, failure=failure
        )
    return DispatchPlan(operation, created=plan.created)


def execute_refund(
    db: Session,
    identity: Identity,
    proposal_id: UUID,
    command: RefundCommand,
    provider: MockProviderClient,
    *,
    now: datetime | None = None,
) -> DispatchPlan:
    with db.begin():
        plan = prepare_refund(db, identity, proposal_id, command, now=now)
    return _dispatch(db, provider, plan)


def _reconcile(
    db: Session,
    identity: Identity,
    operation_id: UUID,
    provider: MockProviderClient,
    command: RefundCommand | None = None,
) -> tuple[DispatchPlan, bool]:
    with db.begin():
        plan = recovery_request(db, identity, operation_id, command)
    if plan.request is None:
        return plan, False
    if plan.operation is None or plan.actor is None or db.in_transaction():
        raise RuntimeError("Reconciliation requires committed operation context")
    receipt, failure = None, None
    try:
        receipt = provider.lookup_refund(plan.request)
    except ProviderError as exc:
        failure = exc
    with db.begin():
        operation = settle_refund(
            db,
            operation_id,
            plan.request,
            plan.actor,
            receipt=receipt,
            failure=failure,
            lookup=True,
        )
    return DispatchPlan(operation), receipt is None and failure is None


def reconcile_refund(
    db: Session,
    identity: Identity,
    operation_id: UUID,
    provider: MockProviderClient,
) -> DispatchPlan:
    """Read provider truth for an existing key, including after approval expiry/revocation."""
    return _reconcile(db, identity, operation_id, provider)[0]


def retry_refund(
    db: Session,
    identity: Identity,
    operation_id: UUID,
    command: RefundCommand,
    provider: MockProviderClient,
    *,
    now: datetime | None = None,
) -> DispatchPlan:
    observed, missing = _reconcile(db, identity, operation_id, provider, command)
    if not missing:
        return observed
    if observed.operation is None:
        raise RuntimeError("Retry requires an existing operation")
    with db.begin():
        plan = prepare_refund(
            db,
            identity,
            observed.operation.proposal_id,
            command,
            now=now,
            retry_operation_id=operation_id,
        )
    return _dispatch(db, provider, plan)
