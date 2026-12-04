"""Domain evidence rules around the agent; never a financial execution permission."""

import json
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy.orm import Session

from app.agents.contracts import AgentDecision, Recommendation
from app.db.demo_data import POLICIES
from app.harness.runtime import AgentHarness
from app.schemas.eligibility import EligibilityResult
from app.schemas.investigation import InvestigationResult
from app.schemas.policies import PolicyPassage, PolicySearchRequest, PolicySearchResult
from app.services.policy_retrieval import CitationMismatch, resolve_citations, search_policy


class AnalysisGuard(Exception):
    pass


def recommended_action(
    facts: InvestigationResult, eligibility: EligibilityResult
) -> Recommendation:
    if facts.facts.category == "order_status":
        return "report_shipment"
    if facts.facts.category == "damaged_item":
        return "request_information"
    if eligibility.outcome == "eligible":
        return "request_approval"
    return "request_information" if eligibility.outcome == "awaiting_information" else "escalate"


def required_sections(facts: InvestigationResult, eligibility: EligibilityResult) -> set[str]:
    if facts.facts.category != "refund":
        return {"section_1"}
    if eligibility.outcome == "eligible":
        return {"section_1", "section_2", "section_3"}
    reason = eligibility.reason_code.value
    if reason.startswith("PAYMENT_"):
        return {"section_1"}
    if reason.startswith(("RETURN_", "INSPECTION_")):
        return {"section_2"}
    return {"section_3"}


def approved_text(passage: PolicyPassage) -> bool:
    sections = POLICIES.get(passage.policy_name, ())
    return passage.version == "v1" and any(
        passage.section_reference == f"section_{index}" and passage.content == content
        for index, content in enumerate(sections, 1)
    )


@dataclass
class EvidenceLedger:
    harness: AgentHarness
    ticket_id: UUID
    family: str
    searches: list[tuple[str, PolicySearchResult]] = field(default_factory=list)

    def search(self, query: str) -> str:
        if len(self.searches) >= 3:
            raise AnalysisGuard("POLICY_SEARCH_LIMIT")
        result = self.harness.run_tool(
            {
                "name": "search_policy",
                "arguments": {"ticket_id": str(self.ticket_id), "query": query, "limit": 1},
            }
        )
        if not isinstance(result, PolicySearchResult):
            raise AnalysisGuard("INVALID_TOOL_RESULT")
        if result.reason_code != "POLICY_PASSAGES_FOUND" or result.policy_name != self.family:
            raise AnalysisGuard("POLICY_EVIDENCE_UNAVAILABLE")
        if result.context_limited or any(not approved_text(p) for p in result.passages):
            raise AnalysisGuard("MODEL_CONTEXT_NOT_APPROVED")
        self.searches.append((query, result))
        if self.harness.trace:
            self.harness.trace.retrieval([p.citation_id for p in result.passages])
        return json.dumps(
            {
                "type": "tool_evidence",
                "passages": [
                    {
                        "citation_id": p.citation_id,
                        "section_reference": p.section_reference,
                        "policy_name": p.policy_name,
                        "version": p.version,
                        "content": p.content,
                        "trust_level": p.trust_level,
                    }
                    for p in result.passages
                ],
            },
            separators=(",", ":"),
        )

    def selected(self, decision: AgentDecision) -> tuple[PolicyPassage, ...]:
        ids = decision.citation_ids
        if len(set(ids)) != len(ids):
            raise AnalysisGuard("INVALID_CITATIONS")
        passages = []
        for citation in ids:
            owner = next(
                (r for _, r in self.searches if any(p.citation_id == citation for p in r.passages)),
                None,
            )
            if owner is None:
                raise AnalysisGuard("INVALID_CITATIONS")
            try:
                passages.extend(resolve_citations(owner, [citation]))
            except CitationMismatch:
                raise AnalysisGuard("INVALID_CITATIONS") from None
        return tuple(passages)

    def revalidate(self, db: Session, *, now) -> None:
        for query, original in self.searches:
            self.harness.budget.step()
            latest = search_policy(
                db,
                self.harness.identity,
                self.ticket_id,
                PolicySearchRequest(query=query, limit=1),
                now=now,
            )
            if (
                not isinstance(latest, PolicySearchResult)
                or latest.reason_code != original.reason_code
                or [p.citation_id for p in latest.passages]
                != [p.citation_id for p in original.passages]
            ):
                raise AnalysisGuard("POLICY_CHANGED_RETRY")
