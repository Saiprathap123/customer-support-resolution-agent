"""Read-only lexical evidence retrieval. Policy prose grants no execution authority."""

from datetime import datetime
from hashlib import sha256
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth.access import resolve_access
from app.auth.tokens import Identity
from app.schemas.policies import (
    CitationSelection,
    PolicyPassage,
    PolicyReference,
    PolicySearchRequest,
    PolicySearchResult,
    RetrievalReason,
)
from app.services.refund_facts import digest
from app.services.tickets import TicketNotFound


class PolicyDataError(Exception):
    pass


class CitationMismatch(Exception):
    pass


# One statement is intentional: authorization, version selection and text must agree
# within one MVCC snapshot, even when an operator edits a policy concurrently.
SEARCH = text("""
WITH scope AS (
    SELECT t.id, t.tenant_id,
        CASE t.category WHEN 'order_status' THEN 'shipping' ELSE t.category END AS name,
        CASE WHEN t.category = 'order_status' THEN CAST(:now AS timestamptz)
             WHEN d.status = 'delivered' AND d.delivered_at = o.delivered_at
             THEN o.delivered_at END AS effective_at,
        CASE WHEN t.category = 'order_status' THEN 'request_time'
             ELSE 'confirmed_delivery' END AS date_basis
    FROM tickets t
    JOIN orders o ON o.tenant_id = t.tenant_id AND o.id = t.order_id
        AND o.customer_id = t.customer_id
    LEFT JOIN deliveries d ON d.tenant_id = o.tenant_id AND d.order_id = o.id
    JOIN access_bindings b ON b.id = :binding_id AND b.tenant_id = t.tenant_id
        AND b.enabled AND b.role = :role
        AND b.customer_id IS NOT DISTINCT FROM CAST(:customer_id AS uuid)
        AND b.issuer = :issuer AND b.subject = :subject
    WHERE t.id = :ticket_id AND t.tenant_id = :tenant_id
        AND (b.role != 'customer' OR t.customer_id = b.customer_id)
), documents AS (
    SELECT p.* FROM policy_documents p JOIN scope s
        ON p.tenant_id = s.tenant_id AND p.name = s.name
    WHERE p.effective_from <= s.effective_at
        AND (p.effective_to IS NULL OR p.effective_to > s.effective_at)
    ORDER BY p.id LIMIT 2
), query AS (
    SELECT plainto_tsquery('english'::regconfig, :query) AS terms
), matches AS (
    SELECT c.id AS chunk_id, c.section_reference,
        CASE WHEN length(c.content) <= 4000 THEN c.content END AS content,
        ts_rank_cd(to_tsvector('english'::regconfig, c.content), q.terms, 32) AS score,
        count(*) OVER () AS total_matches
    FROM policy_chunks c JOIN documents p
        ON c.tenant_id = p.tenant_id AND c.document_id = p.id CROSS JOIN query q
    WHERE (SELECT count(*) FROM documents) = 1
        AND to_tsvector('english'::regconfig, c.content) @@ q.terms
    ORDER BY score DESC, c.section_reference, c.id LIMIT :candidate_limit
)
SELECT s.*, numnode(q.terms) AS query_nodes,
    COALESCE((SELECT jsonb_agg(to_jsonb(p) ORDER BY p.id) FROM documents p), '[]') AS documents,
    COALESCE((SELECT jsonb_agg(to_jsonb(m) ORDER BY m.score DESC, m.section_reference, m.chunk_id)
              FROM matches m), '[]') AS matches
FROM scope s CROSS JOIN query q
""")


def search_policy(
    db: Session,
    identity: Identity,
    ticket_id: UUID,
    request: PolicySearchRequest,
    *,
    now: datetime,
) -> PolicySearchResult:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("A timezone-aware server time is required")
    access = resolve_access(db, identity)
    row = (
        db.execute(
            SEARCH,
            dict(
                now=now,
                binding_id=access.binding_id,
                role=access.role.value,
                customer_id=access.customer_id,
                issuer=identity.issuer,
                subject=identity.subject,
                ticket_id=ticket_id,
                tenant_id=access.tenant_id,
                query=request.query,
                candidate_limit=request.limit + 1,
            ),
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise TicketNotFound()
    documents, matches = row["documents"], row["matches"]
    passages: list[PolicyPassage] = []
    total = matches[0]["total_matches"] if matches else 0
    limited = False
    reason = RetrievalReason.NO_MATCH
    if row["effective_at"] is None:
        reason = RetrievalReason.DATE_MISSING
    elif not documents:
        reason = RetrievalReason.MISSING
    elif len(documents) != 1:
        reason = RetrievalReason.AMBIGUOUS
    elif not row["query_nodes"]:
        reason = RetrievalReason.EMPTY_QUERY
    else:
        document = documents[0]
        used = 0
        for hit in matches:
            if len(passages) >= request.limit:
                break
            content = hit["content"]
            if content is None or used + len(content) > 6000:
                limited = True
                continue
            evidence = dict(
                document_id=document["id"],
                chunk_id=hit["chunk_id"],
                policy_name=document["name"],
                version=document["version"],
                section_reference=hit["section_reference"],
                source_uri=document["source_uri"],
                effective_from=document["effective_from"],
                effective_to=document["effective_to"],
                content_sha256=sha256(content.encode("utf-8")).hexdigest(),
            )
            try:
                reference = PolicyReference(**evidence).model_dump(mode="json")
                passage = PolicyPassage(
                    **reference,
                    citation_id="pol_" + digest({"tenant_id": str(access.tenant_id), **reference}),
                    content=content,
                    score=hit["score"],
                )
            except ValidationError:
                raise PolicyDataError() from None
            passages.append(passage)
            used += len(content)
        if passages:
            reason = RetrievalReason.FOUND
        elif limited:
            reason = RetrievalReason.CONTEXT_LIMIT
    return PolicySearchResult(
        ticket_id=ticket_id,
        policy_name=row["name"],
        effective_at=row["effective_at"],
        date_basis=row["date_basis"],
        query_sha256=sha256(request.query.encode("utf-8")).hexdigest(),
        reason_code=reason,
        passages=passages,
        total_matches=total,
        has_more=total > len(passages),
        context_limited=limited,
    )


def resolve_citations(result: PolicySearchResult, citation_ids: list[str]) -> list[PolicyPassage]:
    """Only resolve citations against the evidence returned to this particular call."""
    try:
        selection = CitationSelection(citation_ids=citation_ids)
    except ValidationError:
        raise CitationMismatch() from None
    allowed = {passage.citation_id: passage for passage in result.passages}
    if len(set(selection.citation_ids)) != len(selection.citation_ids) or any(
        citation not in allowed for citation in selection.citation_ids
    ):
        raise CitationMismatch()
    return [allowed[citation] for citation in selection.citation_ids]
