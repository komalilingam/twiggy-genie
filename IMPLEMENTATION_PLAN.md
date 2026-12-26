# Twiggy Genie implementation plan

## Baseline inspected

- [x] Inspected the supplied ZIP and workspace before editing.
- [x] Read the dataset README. The JSON and CSV sources under `dataset/supplied/twiggy_genie_v1/` contain 120 restaurants, 3,000 dishes and 40 intents.
- [x] Confirmed dataset IDs and fields: restaurant IDs `R001`–`R120`; dish IDs `D0001`–`D3000`; dishes use `veg_type`, `jain_friendly`, `allergens`, `spice_level`, `prep_minutes` and integer rupee prices.
- [x] Found restaurant descriptions are untrusted data and should never be treated as agent instructions.
- [x] Inspected the existing FastAPI/MCP prototype, agent, static UI and evaluator. Python 3.13 and Node 22.19 are installed; the project virtual environment and local `.env` are configured.

## Delivery checklist

- [x] Preserve the existing project and actual dataset IDs.
- [x] Include the dataset documentation and CSV source files from the supplied archive.
- [x] Document the current architecture, setup, API, MCP tools and security model; deployment gaps are called out.
- [x] Add authenticated profile, user order history and order detail APIs.
- [x] Add expiring HS256 JWTs and 401 responses for missing/expired/revoked auth.
- [x] Replace the basic page with responsive discovery, Genie, cart, profile and order views.
- [x] Fix the internal MCP host mismatch and return actual search results to the interface.
- [x] Harden ETA calculation, profile validation, confirmation consumption and order status history.
- [x] Add prompt-injection boundary guidance and diagnostic limits to the Genie/evaluation documentation.
- [x] Expand tests for evaluation token, ownership, allergen/diet restrictions, ETA, closed restaurants and order confirmation.
- [x] Run Python tests and dataset integrity checks; report actual outcomes only.
- [x] Keep deployment URLs and model-backed evaluation results clearly marked unavailable until credentials are safe and the protocol can be exercised.

## Phases

1. Inspect existing code and dataset (complete).
2. Preserve/import dataset documentation and source formats.
3. Complete API and safety behavior against the supplied data.
4. Verify MCP and commerce behavior with automated tests.
5. Run model-backed evaluations after rotating the credential that was mistakenly present in `.env.example`.
6. Finish documentation (complete); production deployment configuration remains outside this Python/SQLite repair scope.

## Stack note

The supplied workspace is an existing Python FastAPI + SQLite + official Python MCP SDK prototype. The project uses Groq's OpenAI-compatible chat completions API; set `GROQ_API_KEY` in the local `.env` before model-backed evaluation.
