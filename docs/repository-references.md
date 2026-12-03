# External repository references

User-supplied references, reviewed 2026-12-03 at README/documentation level.
These are research candidates, not installed dependencies or tested integrations.
Recheck current source, license, compatibility and operational behavior before adoption.

| Repository | Potential use | Current assessment |
| --- | --- | --- |
| [dsh-our-free-model](https://github.com/Ebony-Vinyl/dsh-our-free-model) | Experimental model access; provider adapter and local gateway patterns | Research only. A DeepSeek Harness provider plugin with a documented standalone mode/local gateway. The README advertises keyless model access, but also says upstream free availability can change and some upstreams may retain prompts. Availability, strict output compatibility, usage reporting, data handling and terms remain unverified for this product. Keep the existing Groq baseline; do not introduce automatic routing/fallback. |
| [Cloudflare security-audit-skill](https://github.com/cloudflare/security-audit-skill) | Development-time security review of agents, tools, authentication, tenant isolation and dependencies | High relevance as a review methodology. Documentation describes trust-boundary mapping, coverage-led investigation, independent finding validation and structured reports, including AI/LLM and data-isolation attack classes. Consider during the first agent/harness security review and deployment readiness. No skill installed or audit executed. |
| [Sherlock](https://github.com/sherlock-project/sherlock) | Reference for a Python network-oriented CLI and configurable username checks | Low direct relevance. Its documented purpose is finding social accounts by username. Social-account discovery is outside the support-resolution scope and does not establish customer identity or order ownership. No customer investigation, authentication integration or network scanning is planned. |

## Revisit points

- Model experiments: compare a candidate against the current gateway's schema, usage,
  deadline, error and privacy requirements using synthetic inputs and explicit selection.
- First agent review: revisit Cloudflare's AI/tool and data-isolation audit methodology;
  validate any findings with reproducible cases and our own tests.
- Sherlock stays in the reference catalog unless a concrete in-scope use emerges.

