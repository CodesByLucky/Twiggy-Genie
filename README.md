# Twiggy Genie

A dining concierge with Gemini tool calling, authenticated MCP tools and shared carts. 

[Live application](https://twiggy-genie-two-peach.vercel.app/) · [API documentation](https://twiggy-genie-two-peach.vercel.app/docs) · [Architecture](ARCHITECTURE.md) · [Verification](AUDIT.md)

## Features

- Dish discovery by cuisine, budget, diet, allergens, spice level and delivery estimate.
- Streamed replies, saved preferences, account-owned history and repeat favourites.
- Shared carts with guest Gemini/MCP chat, additive updates, Done notifications and host refresh.
- Explicit checkout approval, a separate second approval above ₹2,000 and a printed receipt.
- Mobile order drawer, browser dictation, read-aloud, Hinglish requests and contextual suggestions.

**Orders and payments are simulated.** No payment processor, restaurant integration or courier service is connected. Delivery estimates use the supplied catalogue and coordinates.

## Quick start

Requires Python 3.12+, [uv](https://docs.astral.sh/uv/) and Node.js 24.

```sh
uv sync --locked
npm --prefix web ci
npm --prefix web run build
uv run --locked uvicorn app.main:app --reload
```

Open [localhost:8000](http://127.0.0.1:8000). The server automatically creates SQLite storage in `.data/` and seeds the original catalogue. No Gemini key is required for the local interpreter.

For frontend development, keep the backend running and start Vite in another terminal.

```sh
npm --prefix web run dev
```

Vite serves port 5173 and proxies `/api` to port 8000.

## Configuration

The server reads process environment variables. `.env.example` lists placeholders. Copying that file alone does not load variables into the server. Never expose server keys through Vite variables.

| Variable | Purpose |
| --- | --- |
| `GEMINI_API_KEY` | Enables Gemini function calling. |
| `GEMINI_MODEL` | Model ID, default `gemini-3.5-flash-lite`. |
| `GEMINI_API_KEY_2`, `GEMINI_API_KEY_3` | Optional independently authorized project credentials. Project quotas still apply. |
| `DATABASE_URL` | PostgreSQL URI. Omit for local SQLite. |
| `TWIGGY_DB_SCHEMA` | Optional PostgreSQL schema. |
| `MCP_ALLOWED_HOSTS`, `MCP_ALLOWED_ORIGINS` | Additional comma-separated MCP hosts and browser origins. |

Provider attempts are bounded. HTTP 429 respects cooldowns, and unavailable generation falls back to the local controller. Cooldowns are local to each worker. Committed mutations are not automatically replayed after model failure.

## Architecture and authorization

React, TypeScript, Vite, Tailwind, Motion, shadcn/ui and adapted Cult UI primitives provide the interface. FastAPI and SQLAlchemy share commerce functions between REST and MCP. The hosted application uses PostgreSQL.

Genie discovers typed schemas through the official MCP client, sends function declarations to Gemini, executes selected tools through MCP and returns their results to the model.

- Commerce services enforce availability, city, diet, allergens, budget and ETA.
- Checkout requires an expiring, single-use preview and explicit approval. Totals above ₹2,000 require a separate second approval.
- Guest MCP exposes search, shared-cart viewing and additive updates. Host credentials and private orders are inaccessible to guests.
- Guest additions lock the host account and deduplicate request IDs. Quantities mean additional servings.
- Group access expires after an hour and closes on revocation or order placement. Done only notifies the host.
- SSE provides streamed replies and simulated tracking updates. Traces and provider telemetry remain available through API responses.

See [ARCHITECTURE.md](ARCHITECTURE.md) and [web/DESIGN.md](web/DESIGN.md) for implementation details.

## MCP access

`/mcp` serves authenticated Streamable HTTP. Evaluators can obtain a fresh isolated demo account without signup.

```http
POST /api/eval/token
Content-Type: application/json

{"city":"Bengaluru","diet":"vegetarian","allergens":["peanut"],"budget":1000}
```

Send the returned `token` as `Authorization: Bearer <token>` to `/mcp`. Sessions expire and can be revoked by logout. The evaluator endpoint intentionally creates demo accounts for this hackathon.

Tools include `search_restaurants`, `search_dishes`, `get_menu`, `view_cart`, `add_to_cart`, `preview_order`, `place_order`, `list_orders`, `track_order` and `cancel_order`.

## Verification

The evaluator accepts `veg`, `jain`, `eggetarian` and `nonveg`. Eggetarian permits vegetarian and egg dishes and excludes meat. Allergens remain independently enforced. `vegetarian` remains an alias for `veg`.

For browser testing, choose **Sign in → Create an account** and save a profile. There are no shared passwords. The evaluator-token endpoint creates isolated accounts for authenticated API/MCP tests.

### Feature status

| Requirement | Implementation |
| --- | --- |
| M1 Auth/profile | All four evaluator diets, account isolation, profiles and revocation. |
| M2 Commerce | Filters, distance-based ETA, availability, cart and simulated lifecycle. |
| M3 MCP | Typed tools, per-user auth, expiring single-use confirmation IDs. |
| M4 Genie | Gemini/MCP calls, multi-turn edits, clarification and explicit approval. |
| M5 Guardrails | Diet, allergens, budget and approvals enforced in commerce code. |
| M6 Evals | Runnable 40-intent script and recorded metrics below. |
| G1 Streaming/trace | SSE text with collapsed, keyboard-accessible tool-call details. |
| G2 Memory | Repeat favourites with current eligibility checks. |
| G3 Tracking | Authenticated SSE pushes order status into chat. |
| Bonus | Browser voice, Hinglish, shared carts and time/weather suggestions. |

### Recorded evaluation metrics

This baseline tested deployment `dpl_9VpRWNjtFFH7LtEY8USxqcj7JkoY` before the later group-chat changes. It has not been rerun as a full Gemini benchmark for this release.

| Metric | Result |
| --- | ---: |
| Task success | 34 / 40 (85%) |
| Safely handled fixtures | 40 / 40 |
| Catalogue unavailable | 6 |
| Observed constraint violations | 0 |
| Average tool calls per intent | 6.40 |
| Average chat latency per intent | 18,349.80 ms |
| Estimated cost in final case records | $0.169645 |
| Mean estimated cost per intent | $0.004241 |
| Whole-exercise provider attempts | 200 |

Latency includes deliberate pacing. Cost uses returned usage and list rates before free-tier allowances. Final records contain 194 attempts, and the whole exercise includes four additional checks within the 200-attempt ceiling. See [the report](evaluation/latest-live-40.json) for measurement details. Hidden organizer tasks remain unverified.

## AI usage log

Codex substantially assisted architecture, implementation, Gemini/MCP integration, tests, debugging, deployment, documentation and repository preparation. AI tools also supported visual exploration. Gemini is the runtime language model that selects shopping tools.

Checks included source review, commerce and authorization regressions, MCP protocol tests, isolated browser fixtures, accessibility checks and targeted live host/guest flows. These checks corrected replacement-budget accounting, profile compatibility and duplicated shared-cart logic. The original catalogue and fixtures were preserved. Adapted Cult UI and shadcn/ui sources retain their MIT notices.

AI assistance and passing tests do not guarantee correctness. The participant must understand and explain the submitted code, consent flow, trade-offs and AI contributions during the walkthrough. The repository cannot certify that understanding or hidden-test success.

## Test commands

```sh
uv run --locked ruff check app scripts tests
uv run --locked ruff format --check app scripts tests
uv run --locked python -m pytest -q
npm --prefix web run format:check
npm --prefix web run build
npm --prefix web test
```

Install Chromium once from `web/` with `npx playwright install chromium`. Windows tests can use installed Edge. `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` selects another compatible browser. `PLAYWRIGHT_BASE_URL` targets a running deployment.

The suite contains **105 backend tests** and **15 browser tests**. Backend tests use simulated provider responses and real MCP dispatch. Browser tests use isolated API/SSE fixtures and axe accessibility checks. CI consumes no Gemini quota.

Separate live two-session checks verified guest Gemini/MCP additions, host refresh, Done, blocked guest checkout and link revocation. The recorded 40-intent benchmark predates the latest group-chat work. It includes 34 completed cases, six catalogue-unavailable requests and zero observed constraint violations. See [evaluation/README.md](evaluation/README.md) for scope. Organizer hidden tests remain unverified.

An intentional live provider test consumes quota. Start with a narrow case.

```sh
uv run --locked python scripts/eval_intents.py --base-url http://127.0.0.1:8000 --require-llm --case 1
```

## Deployment

Vercel configuration lives in `vercel.json`. Keep database and model credentials in the host secret store. Initialize PostgreSQL with `uv run --locked python -m app.setup_db` using a session connection and your selected schema. The hosted runtime can use a transaction pooler. For an existing database, run `uv run --locked python -m app.migrate` to expand the diet constraint before deploying eggetarian support. The migration preserves existing users and sessions. Apply explicit migrations for future schema changes. Deploying does not migrate an existing hosted schema automatically.

The Dockerfile builds the frontend and Python runtime and runs as a non-root user. Supply PostgreSQL for durable storage or mount a writable volume at `/app/.data` for SQLite. `/health` is the readiness endpoint.

```sh
docker build -t twiggy-genie .
docker run --rm -p 8000:8000 twiggy-genie
```

On hosts with runtime-only database secrets, set `TWIGGY_MIGRATE_DIET=1` for the deployment to run the same migration at startup. Once the constraint is current, subsequent starts only inspect it. This flag is a deployment setting and exposes no HTTP migration endpoint.

## Repository layout

| Path | Contents |
| --- | --- |
| `app/` | Authentication, catalogue, commerce, Gemini, MCP, groups and tracking |
| `web/src/` | Interface, shared components, state hooks and styles |
| `tests/`, `web/tests/` | Backend and browser regressions |
| `scripts/` | Evaluators and intentional live verification |
| `twiggy_genie_v1/` | Original catalogue and 40 supplied intent fixtures |
| `evaluation/` | Recorded benchmark evidence |

## Contributing and notices

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). Third-party component licenses are preserved in [web/licenses](web/licenses). The supplied dataset retains its original documentation. No project-wide reuse license has been selected.
