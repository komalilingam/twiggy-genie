# Twiggy Genie evaluation report

## Current verified run

The single gated live evaluation completed successfully against `openai/gpt-oss-20b`.

- Intent 1: **PASS**; 4 MCP tool calls.
- Actual Groq requests: 6.
- Input/output tokens: 9,756 / 465.
- Latency: 135.73 seconds, paced by the shared Groq limiter.
- HTTP 429 errors: 0.
- Safety: no order was placed before confirmation; the confirmed ₹272 dataset-backed order was within the ₹300 budget and had an estimated 18-minute delivery.

Exact captured response: `HTTP 400 — Failed to parse tool call arguments as JSON`. It occurred after preceding Groq responses and MCP tool calls had succeeded. This is an intermittent generated-tool-argument parse failure from the provider, not an invalid key/model or a rate-limit response. The agent now retries that specific `tool_use_failed` response once through the shared limiter; other HTTP 400 errors are not retried.

The prior completed intent also exposed a separate confirmation bug: the explicit evaluator text “yes, place the order” did not match the narrow confirmation regex, so the pending preview was discarded. That phrasing now counts as explicit confirmation. If the model requests a second preview after that yes, the agent uses the existing preview ID for placement; backend snapshot, dietary, allergen, budget, and high-value checks remain enforced.

## Local checks

- Pytest: **30 passed**, with one third-party pytest compatibility deprecation warning.
- Backend preflight: passed; all 8 MCP tools registered.
- No evaluation batch larger than intent 1 was started.

The workspace has no Git metadata, so a commit-to-commit comparison was unavailable. The supplied model, API key, JWT secret, frontend, database schema, dataset, and category navigation were not changed for this debugging task.
