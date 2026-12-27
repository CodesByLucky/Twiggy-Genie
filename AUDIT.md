# Verification record

The repository currently contains 102 backend tests and 14 browser tests. Backend regressions cover commerce constraints, approvals, MCP dispatch, Gemini tool calling, guest capabilities, idempotency, quota limits and tracking. Browser regressions use isolated API/SSE fixtures and automated axe checks for the interface.

The GitHub preparation pass consolidated the shared-cart writer used by guest buttons and chat. It removed the unused Shift Card source and retired hero styles, applied consistent formatting and added CI. Tests verify that these changes preserve guest additions, host-only checkout, duplicate-request protection and catalogue restrictions.

Separate live checks before this cleanup verified real Gemini/MCP guest additions, host refresh, Done, blocked guest checkout and group revocation. The final addition check used two provider requests. The repository cleanup itself does not require model calls.

## Benchmark scope

The [recorded 40-intent benchmark](evaluation/README.md) predates the latest group-chat changes. It completed 34 tasks, identified six unavailable catalogue requests and observed zero constraint violations, using the authorized 200-request provider ceiling. It is historical evidence, not a certification of every future commit. Organizer hidden tasks were unavailable.

## Limits

- Orders, delivery tracking and payment are simulated.
- Browser tests mock API replies. Real-device dictation depends on the browser and device.
- Automated accessibility checks supplement manual review and do not establish complete accessibility conformance.
- Rate-limit cooldowns are local to a worker and do not implement distributed quota accounting.
- The intentionally public evaluator-token endpoint and deployment account policies require review before real-service use.

The [original compliance review](HACKATHON_COMPLIANCE_REVIEW.md) and [MCP verification log](MCP_VERIFICATION.md) preserve dated historical findings. Their deployment IDs and test counts describe those earlier checks. The README and architecture document describe current behavior.
