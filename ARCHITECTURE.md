# Twiggy Genie architecture

## Runtime

The submission deployment runs React and FastAPI on Vercel, using the private `twiggy` schema in Supabase PostgreSQL. With Gemini configured, Genie initializes an official MCP ClientSession, discovers tool schemas through tools/list, and supplies those schemas as Gemini function declarations. Gemini returns functionCall parts; Genie executes them through authenticated MCP tools/call and sends functionResponse parts back until Gemini answers. Opaque thought signatures remain intact within each turn. Account authorization, commerce restrictions and order consent are enforced by application code.

The MCP client uses HTTPX's loopback ASGI transport against the application's actual `/mcp` route. This runs the MCP protocol and bearer authentication without an external self-request, a configurable remote destination, or a public serverless callback. It uses the user's existing bearer token, never a privileged service credential. Every MCP call authenticates again. The UI trace identifies `transport: mcp`, and model telemetry counts function calls and sums usage across all provider requests in a turn.

The provider transport supports `GEMINI_API_KEY`, `GEMINI_API_KEY_2`, and `GEMINI_API_KEY_3` for independently authorized projects. It deduplicates identical credentials and attaches the chosen credential only as a server-side request header. HTTP 429 pauses the affected project using provider retry hints or the next Pacific midnight for an identified daily quota, then tries another available project. A project switch resubmits only the current Gemini request, preserving signatures and completed tool results; it never restarts the agent turn. If all projects are cooling down, the existing MCP fallback runs immediately. Cooldown state is protected by a thread lock within a worker and is not a distributed quota counter across Vercel instances. Google enforces the actual project quotas. Non-rate-limit auth, billing and invalid-request errors do not rotate credentials.

The agent is bounded to six model rounds and twelve function calls. Gemini receives the current message and shopping context, with email/URL tokens redacted. Saved address, coordinates, bearer credentials and confirmation IDs are excluded from tool results sent to Gemini. Conversation state persists suggestions, filters, restrictions, approval stage and latest order ID; opaque provider content is retained only during the current turn. A provider failure before a mutation can use the local controller through the same MCP client. After a committed mutation, Genie returns the saved result without replaying the action. Without an API key the original local interpreter remains available.

```mermaid
flowchart TD
    W["React chat"] --> A["Accounts and profile"]
    W --> G["Genie controller and conversation state"]
    M["MCP Inspector or assistant"] --> P["Authenticated /mcp"]
    G --> L["Gemini function calling loop"]
    L --> C["Official MCP client: initialize, tools/list, tools/call"]
    C --> P
    P --> T["Shared typed commerce tools"]
    P --> T
    T --> S["Catalogue search and menus"]
    T --> K["Cart, checkout and order status"]
    G --> D
    A --> D[("PostgreSQL or local SQLite")]
    S --> D
    K --> D
    J["Supplied restaurants and dishes JSON"] --> I["Database setup and seed"]
    I --> D
```

FastAPI routes and typed request models define the API boundary. SQLAlchemy manages transactions. Account sessions carry a random bearer credential, stored as a hash and revocable at logout. Each cart and order belongs to one account. Successful authentication determines the owner on every operation.

Catalogue search considers only open restaurants and applies saved diet and allergens in addition to explicit search filters. Direct menu lookup returns the full menu for an ID, including the restaurant's availability. The order service checks eligibility again on every cart addition, preview and placement. Restaurant descriptions are stored from the seed and excluded from API responses. A cart can contain multiple restaurants in the user's city. Each restaurant's delivery estimate adds straight-line travel at 20 km/h to its longest dish preparation time. Restaurants deliver in parallel, and the complete order ETA is the maximum of those estimates. Checkout persists each restaurant estimate and each line's restaurant identity. The local flow uses explicitly supplied coordinates.

## Checkout

```mermaid
sequenceDiagram
    participant C as Authenticated client
    participant A as Commerce API
    participant D as Database
    C->>A: Set cart quantity
    A->>D: Lock owner and validate cart
    A-->>C: Updated cart
    C->>A: Preview order
    A->>D: Lock owner and store expiring preview
    A-->>C: Cart, address, ETA, confirmation ID
    C->>A: Place order using confirmation ID
    A->>D: Lock owner and recheck cart, profile and eligibility
    alt Valid current approval
        A->>D: Consume confirmation, save order and clear cart atomically
        A-->>C: Order ID and PLACED status
    else Expired, stale or rejected
        A-->>C: Checkout error
    end
```

Cart mutations, profile writes and checkout share a per-user database locking convention. PostgreSQL uses a row lock and SQLite serializes writes. A preview expires after five minutes and binds the accepted cart and profile to its owner. Repricing and eligibility are rechecked before order creation. The placement request requires an additional acknowledgement for totals above ₹2,000.

The simulator derives status from the persisted placement time. Status advances to ACCEPTED after 5 seconds, PREPARING after 10, OUT_FOR_DELIVERY after 25, and DELIVERED after 45. Cancellation is persisted and permitted until dispatch. The estimated delivery time shown to the customer is independent of this accelerated demonstration clock.

Genie uses Gemini function calling when configured. Clarification and explicit approval remain server-controlled. `place_order` is excluded from Gemini's declarations and rejected if fabricated. After a valid approval, the controller calls `place_order` through MCP using its saved preview. Above ₹2,000, the first approval only changes the approval stage; a separate `yes again` is required. The browser and Gemini receive public previews without confirmation IDs. External MCP assistants receive confirmation IDs from `preview_order` and collect consent themselves. The backend verifies ownership, freshness, single use, and the higher-total acknowledgement independently.

## Chat, tracking and shared carts

The web app consumes authenticated SSE from POST /api/chat/stream. It displays model text deltas, tool starts and outcomes, and the final committed reply. The JSON POST /api/chat endpoint remains available for evaluators. The SSE agent reads Gemini's streamGenerateContent response, preserving signed model parts and sending only public text to the browser. If the stream retries, the browser clears partial text. The existing approval and mutation controls still govern the final state.

GET /api/orders/{order_id}/events pushes changes observed from the simulated order clock and checks ownership and session validity. Short connections resume by reading the persisted order status. The React app inserts status changes into chat and applies them to the order panel.

The usual-order feature ranks repeat dishes from recent non-cancelled orders and rechecks candidates through search. Time suggestions use India Standard Time, and weather suggestions query Open-Meteo for the saved city's centre. Weather requests never use the saved delivery coordinates.

Guest Genie uses the same Gemini tool loop as the main assistant with a separate internal MCP server. Only `search_dishes`, `view_cart` and an add-only `add_to_cart` are exposed and executable. The guest quantity means additional servings. The shared cart writer locks the host account, enforces all commerce constraints and deduplicates each chat request. Discovery cannot mutate the cart. The server checks the active group grant for each call and the chat endpoint checks it again before returning results. Guests can request additions in chat or use the Add button. Checkout and cart removals stay with the host. The model never receives the group token or the host bearer credential. Guest turns allow up to four provider attempts, with local fallback for unavailable generation. The reply includes mode, attempt count, function call count and MCP trace for verification.

An add-only group link is a one-hour capability. A hash-derived key in a reserved namespace of the existing session-state table identifies it, so this feature requires no new production schema. The link lives in the page fragment and the browser sends it in a request header. Guests receive catalogue options and cart lines. The host alone can close the link or place an order. Guest additions take the existing account lock, deduplicate request IDs, check current restrictions and invalidate stale previews. Checkout closes outstanding links in the same transaction.
