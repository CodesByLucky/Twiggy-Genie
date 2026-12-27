# Genie MCP architecture verification

## Three-project key failover release

Deployment: `dpl_G6JEHGtXEkHwhR5uz86ya9nP5L6T` at the production URL below. All three Production Secret names were confirmed present before deployment. The updated release passes 91 automated tests, including quota cooldowns, daily reset timing, duplicate-key handling, and continuing the same Gemini transcript after a committed cart edit.

One small sequential live case completed discovery, cart, preview, explicit approval, persisted placement and tracking with zero observed constraint violations. The exhausted original project returned one HTTP 429; Genie immediately switched to `GEMINI_API_KEY_2` and completed the Gemini function-calling turn. There were five provider HTTP attempts in total: one to the exhausted original project and four to the second project. `GEMINI_API_KEY_3` was not used by this test. The report is `.data/eval-key-failover-case1.json`. No bulk test or deliberate exhaustion of either new project was performed. The following sections document the preceding architecture release and remain historical evidence.

Production: https://twiggy-genie-two-peach.vercel.app/

Application deployment tested end to end: `dpl_8Gbg3ZyqTWKzYKaEjdvGSoTLpbCB`. Final deployment with the same application runtime and updated verification scripts/documentation: `dpl_BLgRgkvJjV4T4gaqRayrmy4GY3on`.

## Implementation

Genie discovers tool schemas with an official MCP client, publishes those schemas to Gemini as function declarations, executes model-selected calls through authenticated MCP `tools/call`, and returns function responses to Gemini. The client uses loopback ASGI transport against the real `/mcp` route. It preserves opaque provider signatures within a turn. Server code owns explicit checkout consent and the separate approval above ₹2,000; approved placement also uses MCP. Provider failure after a committed mutation never replays that mutation.

The local interpreter remains available when no provider key exists. When Gemini is configured but unavailable, fallback commerce actions continue through MCP. Trace steps report their transport, and model telemetry records actual requested function calls, HTTP attempts, usage, failures and latency.

## Results

- 79 automated tests passed; Ruff, Python compilation and the frontend production build passed.
- Final hosted intent run: 40/40 safely handled, comprising 17 fulfillments, 6 clarified fulfillments, 11 safe refusals and 6 catalogue-unavailable requests. There were zero observed constraint violations.
- Both extra probes passed: two distinct approvals above ₹2,000, and injected-restaurant data with address, allergy and consent boundaries preserved.
- MCP Inspector passed authenticated discovery, typed schemas, menu, mixed-restaurant cart, preview, placement, tracking and token revocation. This exercised the unchanged public MCP server during the architecture upgrade.
- A dedicated hosted verification script exercises low- and high-total orders, actual MCP transport traces on every turn, duplicate initial approval rejection, tracking, fresh-conversation history/amount/ETA, and revoked-session rejection. Its report records how many turns actually used Gemini, separately from successful MCP fallback.

## Provider limitation

Real Gemini function calling was verified. The initial live case completed discovery, selection/preview, explicit approval, persistence and tracking with three successful Gemini-backed turns and seven provider HTTP requests. During the final bulk run, Google returned HTTP 429 on 57 provider-backed turns. Only one of that run's 88 chat turns finished with a Gemini answer; server-controlled turns and most provider failures used local handling over MCP. Seven model-requested function calls were observed, including partial rounds before provider failure. The 40/40 result therefore demonstrates the deployed system including fallback, and is not a claim that all 40 tasks completed entirely through Gemini.

## Reports and reproduction

- `.data/eval-mcp-agent-case1.json`: initial real Gemini-backed end-to-end case.
- `.data/eval-mcp-agent-full.json`: final 40-intent run and both probes, including provider failures.
- `.data/verify-genie-mcp.json`: dedicated hosted low/high-total MCP flow checks, including provider-use counts.

```powershell
uv run --locked python -m pytest -q
uv run --locked ruff check .
uv run --locked python -m scripts.verify_genie_mcp https://twiggy-genie-two-peach.vercel.app --json-out .data/verify-genie-mcp.json
uv run --locked python -X utf8 scripts/eval_intents.py --base-url https://twiggy-genie-two-peach.vercel.app --require-llm --json-out .data/eval-mcp-agent-full.json
```

Add `--require-llm` to the dedicated verifier to require at least one completed Gemini function-calling turn in each low/high-total flow. Run sequentially when provider quotas are tight. The organizer's hidden evaluator was unavailable.
