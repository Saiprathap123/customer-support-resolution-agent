import json
from statistics import mean

import pytest

from app.agents.contracts import policy_queries
from app.auth.tokens import Identity
from app.db.demo_data import demo_id
from app.schemas.policies import PolicySearchRequest
from app.services.policy_retrieval import search_policy
from app.services.tickets import get_ticket
from evals.run_retrieval import ISSUER, load_dataset, seed_evaluation

pytestmark = pytest.mark.postgres


def test_category_hints_cover_frozen_questions_without_claiming_perfect_precision(db):
    from app.db.demo_data import DEMO_TIME

    seed_evaluation(db)
    rows = []
    for case in load_dataset().cases:
        if case.style == "guardrail":
            continue
        identity = Identity(issuer=ISSUER, subject=case.customer)
        ticket_id = demo_id("tickets", case.scenario)
        ticket = get_ticket(db, identity, ticket_id)
        found = set()
        for query in policy_queries(ticket.category):
            result = search_policy(
                db, identity, ticket_id, PolicySearchRequest(query=query, limit=1), now=DEMO_TIME
            )
            found.update(
                f"{p.policy_name}/{p.version}/{p.section_reference}" for p in result.passages
            )
        required = set(case.required_sections)
        rows.append(
            {
                "case": case.id,
                "recall": len(required & found) / len(required),
                "precision": len(set(case.relevant_sections) & found) / len(found),
            }
        )
    report = {
        "method": "category-query-hints-v1",
        "cases": len(rows),
        "macro_required_recall": mean(r["recall"] for r in rows),
        "macro_relevant_precision": mean(r["precision"] for r in rows),
    }
    print(json.dumps(report))
    assert len(rows) == 20 and report["macro_required_recall"] == 1
    assert report["macro_relevant_precision"] < 1
