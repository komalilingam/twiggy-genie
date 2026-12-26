# Architecture

## Current component map

```mermaid
flowchart LR
  Browser[HTML chat client] -->|REST + SSE| API[FastAPI app]
  Agent[Genie agent] -->|OpenAI-compatible tool calls| Groq[Groq API]
  Agent -->|JSON-RPC over Streamable HTTP| MCP[MCP endpoint /mcp]
  Browser -->|Bearer token| API
  MCP --> Rules[Commerce rules]
  API --> Rules
  Rules --> Data[Dataset JSON: restaurants + dishes]
  Rules --> DB[(SQLite: users, carts, previews, orders)]
```

The current agent calls the same MCP protocol through an in-process ASGI transport. External MCP clients connect to the public `/mcp` path on the API server. REST and MCP both reach the shared commerce functions in `app/core.py` so the agent does not get a separate, less-protected order path.

## Frontend

`app/static/index.html` is a responsive same-origin browser client. It has separate signup/login modes, labeled dietary and address fields, dataset-backed dish cards, filters, streamed chat, MCP tool traces, recommendation cards, editable cart quantities, a confirmation modal, profile editing and order timelines. Food artwork uses local emoji placeholders instead of external image dependencies.

## Commerce API and data

`app/main.py` defines HTTP endpoints and the eight MCP tools. `app/core.py` loads the supplied restaurant and dish JSON without changing IDs. SQLite stores users, signed JWTs, profiles, cart rows, preview snapshots and orders. Restaurant/dish records stay in the canonical dataset files and are treated as read-only.

Dataset price is integer rupees, avoiding floating-point arithmetic. A cart belongs to a user and may contain items from one restaurant. Each operation looks up server-side prices and re-checks current city, diet, allergen, Jain and open-state restrictions. Diet sets are `veg={veg}`, `jain={veg plus Jain flag}`, `eggetarian={veg,egg}`, `nonveg={veg,egg,nonveg}`.

ETA is preparation minutes plus Haversine distance divided by `DELIVERY_SPEED_KMPH`. If the user did not supply a coordinate pair, the API uses the dataset restaurant-coordinate centroid for their city. That result is an estimate, not an address-exact promise.

## Authentication and isolation

Signup hashes the password with Python scrypt and issues an HS256 JWT with `sub`, `iat`, `exp` and `jti` claims. The configured `JWT_SECRET` signs tokens; expiry defaults to 12 hours and can be changed with `JWT_TTL_SECONDS`. The database stores the current token for each user so logout revokes it and each request checks ownership. The eval endpoint creates a new user on every call. User IDs are applied to cart, preview and order reads/writes.

Passwords use scrypt rather than bcrypt. SQLite is used instead of MongoDB/Mongoose. There is no refresh-token flow or account recovery.

## MCP and confirmation security

The official Python MCP SDK exposes Streamable HTTP. Each tool obtains the `Authorization` header from the MCP request context and resolves the bearer token before doing work. The tool list has typed Python signatures and return types. DNS rebinding protection is enabled and host/origin allowlists are configurable.

Preview stores a serialized, sorted snapshot of dish IDs, quantities and server prices. Placement uses `BEGIN IMMEDIATE`, verifies the preview belongs to the caller, is unused and unexpired, and exactly matches a freshly validated cart snapshot. It consumes the preview with a conditional update, creates the order and clears the cart in one transaction. A failed check rolls the transaction back. Amounts above ₹2,000 require a second confirmation flag. Prompt injection defense has two layers: restaurant descriptions are not returned, and the system prompt instructs Genie to treat tool output as data.

## Order simulator and streaming

Order lifecycle status advances every `SIMULATOR_STAGE_SECONDS` from PLACED through ACCEPTED, PREPARING, OUT_FOR_DELIVERY and DELIVERED. The order response includes calculated transition timestamps. Cancellation is permitted only in the initial two statuses. Chat streams JSON event objects over SSE. This is simulated tracking, not a restaurant or courier integration.

## Deployment status

The app is configured for same-origin local development. There is no live deployment, public MCP URL, production CORS setup or MongoDB integration. Production host allowlists and HTTPS termination still need configuration before deployment.
