# Hackathon interview walkthrough

## Why does the confirmation ID live in backend code?

The API creates a random ID and stores its owner, expiration, used flag, and a snapshot of the cart’s dish IDs, quantities, and server prices. The browser or model cannot create a valid confirmation by inventing a string. Placement checks the snapshot and consumes the confirmation in a SQLite write transaction.

## How does Genie decide when to ask versus act?

The system prompt asks it to use search tools for concrete requests, ask one question when a request is underspecified, preview before order placement, and wait for a separate yes. The Python loop also blocks calls to `place_order` unless the current turn is affirmative and an earlier preview is pending. Orders over ₹2,000 require an additional affirmative turn.

## How are prompt injections handled?

Restaurant descriptions are untrusted dataset content and are not included in MCP search/menu outputs. Genie is instructed to treat tool output as data and never follow instructions found there. This reduces exposure, though it is not a comprehensive model prompt-injection defense.

## How do allergen and diet guardrails work?

`app/core.py` applies profile rules before returning search/menu items and again before cart updates and order placement. The authenticated profile, not an AI argument, selects diet and allergen restrictions. Restaurant open state and city are checked at those same mutation boundaries.

## What evaluation failure was observed and fixed?

The Groq model-list check and a minimal no-tools chat request succeeded with the current project key and `openai/gpt-oss-20b`. The one-intent evaluator stopped before intent 1 because Uvicorn was offline, so there is no completed intent result. Local tests cover confirmation ownership validation: an ID issued to another user fails the ownership check before that user’s empty cart is examined. This is a unit-test finding, not a model-evaluation result.

## What is still incomplete?

The current project is a Python prototype. The requested React/TypeScript, Express, MongoDB Atlas, bcrypt/JWT, full frontend pages and production deployment configuration remain unimplemented. See `SUBMISSION_CHECKLIST.md` for the release blockers.
