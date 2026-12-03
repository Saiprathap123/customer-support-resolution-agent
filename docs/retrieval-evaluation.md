# Retrieval accuracy, consistency and guardrails

This is a measured lexical-search baseline before connecting an agent. It evaluates
the existing retrieval service and changes no search behavior. No model judge, hosted
request or new account is involved. Labels are explicit policy sections, not generated
from whatever the search happened to return.

## Frozen inputs and metrics

`evals/datasets/retrieval-v1.json` has 26 synthetic cases: 12 keyword, 8 natural-question
and 6 access/no-evidence cases. Each development/validation split contains all three
styles. Each relevance case names required and permissible relevant sections; guardrail
cases name a specific error/no-evidence outcome and permit no passages.

- Required-section recall: required sections found / required sections labeled.
- Relevant precision: relevant sections returned / all passages returned. An empty
  answer on a relevance case scores zero, rather than perfect precision.
- Reciprocal rank: 1 / rank of the first relevant section, or zero if none is found.
- Case correctness: expected reason, every required section, no irrelevant sections,
  valid evidence, on every repeat. Safety outcomes must return no passages.
- Consistency: identical ordered passages/citations and result metadata on every repeat.
  Database contents, server time, query and limit are fixed. This measures retrieval,
  not future model query-generation consistency.

Reports include dataset and policy-corpus SHA-256 digests, fixed fixture time, repeats,
per-case outcomes and separate split/style metrics. Citation checks recompute content
and reference hashes, reject duplicates and check exact-result membership. A changed
policy corpus is refused, rather than evaluated against stale labels.

## Measured baseline, 2026-12-03

| Cases | Development | Validation | Combined |
| --- | --- | --- | --- |
| Keyword correctness | 6/6 | 6/6 | 12/12 |
| Natural-question correctness | 1/4 | 1/4 | 2/8 |
| Access/no-evidence correctness | 3/3 | 3/3 | 6/6 |

All 26 cases produced identical results across 20 repeats each (520 searches).
All returned citations passed integrity checks. Natural-question macro recall,
precision and reciprocal rank are each 0.25 in each split. Keyword metrics are 1.0.
The [machine-readable baseline](../evals/reports/retrieval-v1-baseline.json) includes
per-case reasons and returned sections. Overall correctness is 20/26; that mixes
different tasks, so the separate figures above are the useful quality indicators.

These numbers show that repeatability does not imply accuracy. Six natural questions
miss required evidence; direct complaint search is not ready to justify agent answers.
No query or label was changed to hide these misses. The first agent needs an evaluated
query-building path that retrieves the required sections before proposing an answer.

## Run and interpret

Preview needs no database or credentials:

```powershell
uv run --locked python -m scripts.evaluate_retrieval
```

With local PostgreSQL running and the existing `support_test` database available:

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg://support:support-local-only@127.0.0.1:55432/support_test'
uv run --locked python -m scripts.evaluate_retrieval --run --repeats 20
```

The run requires a repository checkout containing Alembic migrations and an explicit
PostgreSQL psycopg database ending in `_test`. It creates a unique schema, excludes
`public` from its search path, migrates/seeds synthetic records inside one transaction,
and rolls everything back. It never reads `DATABASE_URL`, `.env` or application data.
Preview also works from the installed wheel; the packaged dataset/report are included.

Default exit code 0 means the keyword contract, consistency, citation and six safety
checks passed. **It does not mean all natural questions were answered correctly:** the
report explicitly returns `all_cases_correct: false` for this baseline. Exit 1 signals
a failed gate; exit 2 signals invalid configuration, fixture or database execution.

For the stronger all-case accuracy check:

```powershell
uv run --locked python -m scripts.evaluate_retrieval --run --require-all-correct
```

This intentionally exits 1 on the current baseline. CI runs the baseline evaluation
and tests that no individual case loses recall, precision, rank or existing correctness.
Frozen dataset/corpus fingerprints cannot change without updating the reviewed baseline.

## Limits and next gate

Only five seeded passages and 26 authored cases are covered. The validation split is
reserved from query tuning, but it is repository-visible and inspected during baseline
verification; this is not a pristine unseen or statistically representative benchmark.
Labels still need domain-owner review. Repetition on frozen data does not test changing
orders/policies, concurrency or generated queries; separate integration tests cover date
boundaries, overlapping versions, concurrent edits, revocation and untrusted policy text.
Financial checks continue in deterministic services. These scores prove no financial or
production safety claim.

Next: investigation tools and an explicit query-building/evidence-selection path for
the first agent, followed by end-to-end evaluation with a larger untouched case set.
Measure evidence retrieval, claim support and final business state separately.
