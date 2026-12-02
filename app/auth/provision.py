"""Local operator provisioning; callers own the database transaction."""

from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.tokens import Identity
from app.db.models import AccessBinding, AccessRole, AuditEvent, Customer


class ProvisioningError(Exception):
    pass


class GrantRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: UUID
    role: AccessRole
    customer_id: UUID | None = None

    @model_validator(mode="after")
    def customer_matches_role(self) -> Self:
        if (self.role == AccessRole.CUSTOMER) != (self.customer_id is not None):
            raise ValueError("Only customer grants require customer_id")
        return self


def provision(
    db: Session,
    identity: Identity,
    request: GrantRequest,
    *,
    disable: bool = False,
) -> AccessBinding:
    binding = db.scalar(
        select(AccessBinding)
        .where(
            AccessBinding.issuer == identity.issuer,
            AccessBinding.subject == identity.subject,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if binding is not None and (
        binding.tenant_id != request.tenant_id
        or binding.role != request.role
        or binding.customer_id != request.customer_id
    ):
        raise ProvisioningError("Identity already has a different binding; no changes made")
    if disable and binding is None:
        raise ProvisioningError("No matching binding to disable")
    if binding is not None:
        if not disable:
            if not binding.enabled:
                raise ProvisioningError("Disabled binding cannot be re-enabled by this command")
            return binding
        if not binding.enabled:
            return binding
        binding.enabled = False
        event_type = "access_disabled"
    else:
        if (
            request.customer_id is not None
            and db.scalar(
                select(Customer.id).where(
                    Customer.id == request.customer_id,
                    Customer.tenant_id == request.tenant_id,
                )
            )
            is None
        ):
            raise ProvisioningError("Customer does not exist in the specified tenant")
        binding = AccessBinding(
            issuer=identity.issuer,
            subject=identity.subject,
            tenant_id=request.tenant_id,
            role=request.role,
            customer_id=request.customer_id,
        )
        db.add(binding)
        db.flush()
        event_type = "access_granted"
    db.add(
        AuditEvent(
            tenant_id=binding.tenant_id,
            run_id=None,
            actor="operator_cli",
            event_type=event_type,
            redacted_payload={
                "binding_id": str(binding.id),
                "role": binding.role.value,
            },
        )
    )
    db.flush()
    return binding
