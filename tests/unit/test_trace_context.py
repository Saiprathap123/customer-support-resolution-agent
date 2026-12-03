from uuid import uuid4

from app.observability.context import workflow_trace


def test_workflow_trace_is_stable_scoped_and_contains_only_identifiers():
    run, tenant, ticket = uuid4(), uuid4(), uuid4()
    first = workflow_trace(run, tenant, ticket)
    assert first == workflow_trace(run, tenant, ticket)
    assert len(first.trace_id) == 32 and int(first.trace_id, 16) > 0
    assert workflow_trace(run, uuid4(), ticket).trace_id != first.trace_id
    assert first.metadata == {
        "run_id": str(run),
        "tenant_id": str(tenant),
        "ticket_id": str(ticket),
    }
    assert first.session_id == str(run)
