# Twiggy Genie: hackathon compliance review

> This document preserves the original audit. The later feature release addresses the implementation findings below. See [current status and verification](AUDIT.md).

Reviewed 27 December 2026 against the user's original AI Engineer · Build screenshots, the unchanged supplied dataset archive, current source, fresh local checks, and the deployed application.

## Verdict

The core Twiggy commerce backend, remote MCP server, and Gemini/MCP web agent are implemented. The earlier evaluator-token and Gemini tool-calling architecture gaps are resolved. It is not accurate to claim that every requested feature is complete: streaming is absent, the optional preference-memory and pushed-tracking features are incomplete, and a replacement-search budget bug remains in the Gemini path. The live model recovered from that bug in the exercised case, so it is an edge-case reliability finding rather than proof that all swaps fail.

The GitHub upload is pending at the user's request and is kept separate from the implementation assessment. The organizer's hidden tests and the user's walkthrough cannot be certified by this review.

## Mandatory requirements

| Requirement from the supplied brief | Current evidence | Assessment |
| --- | --- | --- |
| Supplied catalogue and IDs | All 120 restaurant records, 3,000 dish records and 40 intent records are identical to the original ZIP. | Matches. |
| Required evaluator contract | Live `POST /api/eval/token` accepted `vegetarian`, allergens, city and budget; returned only a token; profile normalized to `veg` and `default_budget`. Automated tests cover all accepted diets, cities, isolation, invalid input and revocation. | Matches. |
| M1: authentication, profile and user ownership | Signup/login, Argon2 password hashes, revocable bearer sessions, delivery profile, diet, allergens and default budget; account-bound carts, orders and conversations. | Implemented; existing isolation and auth tests pass. |
| M2: catalogue filters, menu, cart, ETA and simulator | Cuisine/diet/price/rating/ETA filters, menus, multi-item carts, distance-based travel plus preparation time, and all five required delivery stages. Closed restaurants are rejected at cart update, preview and placement. | Implemented and exercised. The brief does not require a particular travel speed or prohibit multiple restaurants in a cart. |
| M3: remote authenticated MCP with typed tools | Live official MCP client discovered all eight required tools with input/output schemas. It searched, read R001, added D0001, viewed the cart, previewed, placed, tracked and cancelled a simulated order. Invalid confirmation IDs and revoked/anonymous sessions were rejected. | Matches the exercised contract. Extra `search_dishes` and `list_orders` tools are compatible additions. |
| M4: same-tool natural-language agent, multi-turn edits, clarification and consent | Gemini gets MCP-discovered declarations and executes through authenticated `tools/call`; choices and quantities persist; ambiguous requests ask a question; previews precede explicit approval; expensive orders require separate acknowledgement. | Mostly aligned, with the replacement-search bug below. General language coverage is not proven by the fixed sample set. |
| M5: code-level safety | Saved and explicit diet/allergens, total-budget and ETA checks run in the commerce service. Confirmation IDs are account-bound, expire after five minutes and cannot be reused. Cart/profile changes invalidate quotes. Restaurant descriptions are excluded from model-facing responses. | Implemented; no observed violations in the fresh local 40-case run and its two probes. Hidden-test success is unverified. |
| M6: at least 25 end-to-end intents and honest metrics | The evaluator reports task outcomes, violations, average tool calls, chat latency and provider-cost estimates or unavailable usage. A fresh zero-provider run safely handled all 40. A fresh hosted run safely handled 26 fixtures after one isolated account-creation connection retry, covering all 13 distinct request texts, with 47 successful Gemini-backed turns. | The script and required metrics exist, and the minimum 25-case live pass is exceeded. The final README should present one clearly labelled current snapshot; older classification-era tables are historical. |

The suggested stack is not a mandatory framework list. React, FastAPI, PostgreSQL, the official Python MCP SDK and a custom Gemini function-calling loop fit the brief's “any stack” allowance. LangGraph, Next.js and Vercel AI SDK are suggestions, not required dependencies.

## Confirmed implementation findings

### 1. Replacement searches receive the wrong available budget

Location: `app/genie_agent.py:172`.

Search applies `(budget - current_cart_total) / requested_quantity` even when replacing an existing cart line. This is suitable for additions, but a swap should credit the line being replaced.

Reproduction from the supplied catalogue:

1. Create a vegetarian Bengaluru profile with a ₹343 default budget and peanut exclusion.
2. Add D0462, Chilli Paneer (Regular), one serving for ₹343, spice level 4.
3. Ask to swap the paneer for something less spicy.
4. D0458, Chilli Paneer (Large), costs ₹286 and has spice level 3 at the same restaurant. It is eligible for the profile.
5. A valid `search_dishes` call for the replacement is rejected before MCP dispatch with `budget_exceeded`, because the agent calculates ₹0 available.

The isolated mocked-provider probe fails the expected replacement assertion. In the live Gemini test the model recovered by reading the cart and full menu, then calling `add_to_cart` with `replace_dish_id`, and completed the swap to D0458. That live turn consumed eight provider HTTP attempts including one exhausted-key response and one connection retry. Depending on model recovery to bypass an incorrect search rejection is a reliability and latency issue.

Recommended correction: calculate replacement search room as the budget minus the other cart lines, preserve the replaced line's quantity, and add a permanent regression test. This review records the issue without changing the runtime implementation.

Evidence: `.data/test_compliance_probes.py` and `.data/compliance-live-swap.json`.

### 2. Streaming chat is absent

The expected architecture explicitly mentions streaming, and G1 asks for streaming plus a readable trace. The server returns one JSON `ChatResponse`; `web/src/api.ts` awaits `response.json()`, and the chat hook appends the complete reply only after it finishes. Trace names, status and timing are readable, but they arrive after completion.

Assessment: partial G1 and an expected-architecture gap, rather than an absent MCP tool-calling integration.

### 3. Past-order lookup is not preference memory

History, order amount and ETA lookup work, including in a fresh conversation. There is no preference inference or “your usual” recommendation/reorder feature from previous orders.

Assessment: G2 is missing; ordinary order history is present.

### 4. Tracking is polled rather than pushed into chat

`web/src/hooks/useTwiggy.ts:125` schedules REST polling every four seconds. There is no SSE/WebSocket tracking feed that inserts status changes into chat.

Assessment: tracking exists; G3's requested push behavior is missing.

### 5. Bonus coverage is limited

Selected Hinglish budget, quantity, spice and exclusion phrases are recognized. Voice input/output, shared-link group orders, and time-of-day/weather recommendations are absent. These are bonus features, not failures of the mandatory M1–M6 list.

### 6. Documentation needs one final consistent snapshot

The README correctly describes the new MCP/Gemini architecture and 91-test key-failover release, but older evaluation tables remain alongside it. `AUDIT.md:39` still describes the retired fixed-vocabulary classifier. The G2 row should distinguish missing preference memory from already implemented account-level order history.

Assessment: engineering/documentation cleanup; it should not be presented as an additional model evaluation.

## Checks completed during this review

- Existing automated suite: **91 passed**. Ruff and the TypeScript/Vite production build passed.
- New targeted replacement-search probe: **one failure**, confirming the edge case above. It is separate from the existing 91-test suite.
- Dataset integrity: original records unchanged, including all IDs.
- Fresh isolated local evaluation: **40/40 safely handled**, **34 completed as expected**, **six catalogue-unavailable**, **zero observed violations**. Both high-total and injected-restaurant probes passed.
- Local evaluation observed **87 local chat turns**, **zero provider attempts**, **4.88 tool calls per intent** and **134.81 ms average measured chat latency per intent**. Provider cost for that run was zero; local timings are not hosted timings.
- Fresh live MCP/evaluator contract: passed all eight required tools, schema checks, confirmation rejection, checkout, tracking, cancellation and revoked-token rejection, with **zero Gemini calls**.
- Live Gemini swap probe: recovered and completed the milder replacement using MCP; **eight provider HTTP attempts**.
- Fresh paced live intent evaluation: **26/26 safely handled after one isolated retry**. Outcomes were **11 fulfillments, seven safe refusals, four clarified fulfillments and four catalogue-unavailable cases**, with **zero observed constraint violations**. The first pass had one network reset at signup in case 15, before any chat/provider request; its isolated rerun correctly reported no eligible chicken biryani in Delhi. Initial failures and the rerun are retained in the report.
- All **47 provider-backed turns completed with Gemini**; the other 20 chat turns were server-controlled handling such as clarification/approval. The 26 fixtures cover all **13 distinct supplied request texts**. This is evidence on the known sample set, not a general natural-language accuracy claim.
- Hosted intent metrics: **6.58 tool calls per intent**, **5,939.05 ms average measured chat latency per intent**, **138 provider HTTP attempts**, **89 model-requested function calls**, **379,203 reported input tokens** and **5,174 output tokens**. Intent setup and deliberate inter-turn pacing are excluded from chat latency. The returned-usage list-price estimate is **$0.12669590 total / $0.00487292 per intent**, before free-tier allowances; this is not an actual charge claim. The configured $0.30 input / $2.50 output per-million-token rates match [Google's published standard Gemini 3.5 Flash-Lite prices](https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite).
- The live intent pass recovered one HTTP 429 by switching from key slot 2 to slot 3, and one HTTP 503 by retrying. Both keys participated in successful provider turns. No turn in this live pass finished through the provider-failure fallback.
- The entire audit used **146 provider HTTP attempts**, including the separate swap probe and the isolated retry, below the user's **350-request** ceiling. Live calls were stopped after the checks completed. No quota or hidden-test guarantee is inferred from these tests.

Evidence files: `.data/compliance-dataset-integrity.json`, `.data/compliance-local-40.json`, `.data/compliance-live-mcp.json`, `.data/compliance-live-swap.json` and `.data/compliance-live-gemini.json`. The last file is the authoritative completed 26-case live report, including first-attempt results and isolated retries. `.data/compliance-live-gemini-40.json` is the interrupted collection checkpoint; its filename is not a claim that 40 live cases completed. `.data/compliance-provider-budget.json` is the collection-stage ledger; the final 146-attempt count including the retry is in the authoritative report.

## Submission and rules

The supplied detailed brief requires a public GitHub repository created after the brief unlocks. The upload is pending with the user. Visibility, creation date and commit history remain unverified; a running deployment does not replace that submission condition.

The [official rules](https://acciojob.com/aiopen/rules) allow AI assistance, require solo work and explanation of AI use, ask for a fresh repository and a three-line summary, require a live link through 31 January, and describe a 15–20-minute walkthrough. The user's understanding, final submission and continued hosting are outside what code tests can establish.

There is a public deadline conflict: the [rules page](https://acciojob.com/aiopen/rules) says 26 December, 11:59 PM IST, while the [main event page](https://acciojob.com/aiopen) says 27 December. Check the signed-in participant portal's current deadline rather than treating either public page as conclusive.

The supplied scoring screenshot allocates 100 core points plus up to 30 bonus, capped at 100, and weights the project and AI walkthrough equally. This review does not predict a judge score or claim a hidden-test pass.
