# Twiggy Genie

Twiggy Genie is a food-ordering prototype built around the supplied Twiggy restaurant dataset. It includes a FastAPI commerce API, an official MCP Streamable HTTP server, a Groq tool-calling chat loop, an order-confirmation gate and an HTML chat/cart client.

## Current implementation

This project uses Python, FastAPI, SQLite, the official Python MCP SDK and Groq's OpenAI-compatible chat completions API. It includes dataset-backed discovery, signed JWT authentication, profile preferences, responsive food browsing, Genie chat, user-scoped carts and orders, and backend confirmation gates.

## Dataset

The supplied archive is preserved at `dataset/supplied/twiggy_genie_v1/`. Its README describes:

- 120 restaurants and 3,000 dishes across Bengaluru, Mumbai, Delhi, Hyderabad, Chennai and Pune.
- 40 intent/evaluation examples.
- Original IDs `R001`–`R120` and `D0001`–`D3000`.
- Restaurant fields: city, cuisine, coordinates, rating, opening hours, open status and price band.
- Dish fields: restaurant relationship, veg type, Jain flag, spice, allergens, rupee price, preparation time and rating.

The runtime loads the canonical JSON at `dataset/supplied/twiggy_genie_v1/restaurants.json` and `dishes.json`; all recommendation and cart prices come from those records. Restaurant descriptions are omitted from tool responses because descriptions are untrusted input and can contain prompt injections.

## Requirements and setup

Python 3.13 was used for the local checks. The package set is in `requirements.txt`.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

The app loads `.env` from the project root without printing its contents. Add your Groq key to the `GROQ_API_KEY=` line in the project-root `.env` file. Do not put the key in `.env.example` or paste it into chat. The configured model is `openai/gpt-oss-20b`; set `AI_PROVIDER=groq`. Run the API from the repository root:

```powershell
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Keep the terminal open while Uvicorn is running. Open <http://127.0.0.1:8000>. The browser app supports signup/login, profile preferences, dataset-backed discovery, Genie chat, a live cart, order confirmation, and order tracking. API schema: `/docs`.

## Evaluation token

The evaluator-facing contract is:

```powershell
$body = '{"diet":"veg","allergens":["peanuts"],"city":"Bengaluru","budget":500}'
$token = (Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/eval/token -ContentType 'application/json' -Body $body).token
```

It creates an isolated user and returns exactly `{"token":"…"}`. Use that value in an `Authorization: Bearer <token>` header. Diet values are `veg`, `jain`, `eggetarian`, and `nonveg`.

## Commerce APIs

- `POST /api/signup`, `POST /api/login`, `POST /api/logout`
- `GET /api/profile`, `PUT /api/profile`
- `GET /api/restaurants?city=Bengaluru&cuisine=South`
- `GET /api/restaurants/{restaurant_id}/menu`
- `GET /api/dishes?q=paneer&max_price=300&max_eta=30`
- `GET /api/cart`, `PUT /api/cart/{dish_id}?quantity=2` (quantity zero removes)
- `POST /api/orders/preview`, `POST /api/orders`
- `GET /api/orders`, `GET /api/orders/{order_id}`, `POST /api/orders/{order_id}/cancel`
- `POST /api/chat` returns server-sent events with `usage`, `tool` and `reply` event objects.

All authenticated APIs require a bearer token. Prices are server-owned integer rupees from the dataset. The cart is user-scoped and limited to one restaurant. Menu/search/cart operations apply diet, Jain, allergen, city and availability filters. ETA uses Haversine distance and a configurable speed; evaluation accounts use city-centroid coordinates, so their ETAs are approximate.

## MCP

The official Python MCP SDK serves Streamable HTTP at `http://localhost:8000/mcp`. Requests require the same bearer token. The eight tools are `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, and `cancel_order`.

To inspect the endpoint, run `npx @modelcontextprotocol/inspector`, select Streamable HTTP and enter `http://localhost:8000/mcp`. Set the Authorization header to `Bearer <token>`. The server enables MCP DNS-rebinding protection. Set `MCP_ALLOWED_HOSTS` to a comma-separated list of the actual host headers in a deployment, and optionally `MCP_ALLOWED_ORIGINS` for browser origins.

`preview_order` issues an opaque, per-user confirmation ID with an expiration. `place_order` checks ownership, expiry, single-use status, the exact current item/quantity/price snapshot, current restaurant availability and restrictions inside a SQLite `BEGIN IMMEDIATE` transaction. Totals above ₹2,000 also require the `confirm_high_value` flag; the chat agent requests a second affirmative turn for that case.

## Tests and evaluation

Run unit and contract checks:

```powershell
python -m pytest -q
```

The latest local result is recorded in `evals/REPORT.md`. Tests cover signup/login and JWT expiry, token isolation, dietary/allergen guardrails, budget confirmations, order preview/placement, and MCP tool registration. The separate MCP client check is `python scripts/check_mcp.py`.

All chat and evaluator model requests share a SQLite-backed Groq limiter: a seven-second minimum gap, the configured 10 RPM / 100 RPD / 8,000 TPM / 200,000 TPD ceilings, response-header reset handling, and a per-request TPM estimate. Completion is capped at 768 tokens with low reasoning effort. The evaluator is sequential, checkpoints every completed intent, and resumes without repeating completed intents. It uses the first full intent as the Groq integration check, so it avoids a separate duplicate AI preflight.

Run the first case, then grow the batch:

```powershell
python -m evals.run 1
python -m evals.run 5 --resume
python -m evals.run 25 --resume
python -m evals.run 40 --resume
```

If the daily quota blocks a run, wait for Groq's reset and repeat the same target with `--resume`. Completed intents stay in `evals/checkpoint.json`; partial results and actual requests/tokens/rate errors are written to `evals/results.json`.

Check the minimal Groq connection after adding the key in `.env`:

```powershell
python scripts/check_groq.py
```

The script reports only a status category, sanitized provider detail, and model name; it never prints the key or request headers.

The evaluator checks local backend and MCP readiness without making a duplicate AI request. Its first full intent is the live Groq connectivity check. Run the one-intent command first; only after it passes, increase the target using `--resume` as shown above. Groq lists `openai/gpt-oss-20b` as supporting tool use; account access remains controlled by Groq.

For a live MCP protocol check with the official independent client, start Uvicorn and run `python scripts/check_mcp.py`. It checks all eight tool schemas, dataset search/menu/cart/preview calls, and verifies invalid order operations are refused.

To inspect exact dataset filter counts for the reported Bengaluru biryani search:

```powershell
python scripts/diagnose_search.py
```

## Configuration

See `.env.example` for environment names. Authentication uses signed HS256 JWTs with configurable expiration and scrypt password hashing. SQLite is the database for this repair pass. `MONGODB_URI` is unused.

## Architecture and limitations

See [ARCHITECTURE.md](ARCHITECTURE.md), [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md), [WALKTHROUGH.md](WALKTHROUGH.md), and [SUBMISSION_CHECKLIST.md](SUBMISSION_CHECKLIST.md). No live URLs or public GitHub repository are supplied or invented. Deployment is not ready: split frontend/backend hosting, production CORS, MongoDB, production auth, and remote Groq-backed evaluation still need completion.
