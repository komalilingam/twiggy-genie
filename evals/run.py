"""Sequential, checkpointed Twiggy evaluation. The first intent is the live Groq check."""
import argparse, hashlib, json, os, time
from pathlib import Path
import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "dataset/supplied/twiggy_genie_v1/intents.json"
RESULTS = ROOT / "evals/results.json"
CHECKPOINT = ROOT / "evals/checkpoint.json"
load_dotenv(ROOT / ".env")
BASE_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")
from app import agent

class InfrastructureFailure(RuntimeError):
    def __init__(self, message, details=None):
        super().__init__(message)
        self.details = details or {}

def norm(value):
    value = value.lower().strip().replace(" ", "_").replace("-", "_")
    return {"peanuts":"peanut", "tree_nuts":"tree_nut", "eggs":"egg", "wheat":"gluten", "milk":"dairy"}.get(value, value)

def atomic_json(path, value):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, indent=2), encoding="utf-8")
    temp.replace(path)

def save_results(completed, partial=None, blocker=None):
    rows = sorted(completed.values(), key=lambda x: x["id"])
    passed = sum(bool(row["success"]) for row in rows)
    n = len(rows)
    tokens_in = sum(row.get("in", 0) for row in rows) + (partial or {}).get("in", 0)
    tokens_out = sum(row.get("out", 0) for row in rows) + (partial or {}).get("out", 0)
    requests = sum(row.get("api_requests", 0) for row in rows) + (partial or {}).get("api_requests", 0)
    rate_errors = sum(row.get("rate_limit_errors", 0) for row in rows) + (partial or {}).get("rate_limit_errors", 0)
    report = {"status": "blocked" if blocker else "complete", "blocker": blocker,
              "provider": agent.PROVIDER, "model": agent.MODEL, "evaluated": n,
              "passed": passed, "failed": n-passed, "success_rate": passed/n if n else None,
              "actual_api_requests": requests, "rate_limit_errors": rate_errors,
              "average_tool_calls": sum(row.get("calls", 0) for row in rows)/n if n else 0,
              "average_latency_seconds": sum(row.get("seconds", 0) for row in rows)/n if n else 0,
              "tokens": {"input": tokens_in, "output": tokens_out},
              "partial_intent": partial, "results": rows}
    atomic_json(RESULTS, report)
    return report

def save_checkpoint(completed, partial, dataset_hash, requested_count):
    atomic_json(CHECKPOINT, {"provider": agent.PROVIDER, "model": agent.MODEL,
                             "dataset_sha256": dataset_hash,
                             "system_sha256": hashlib.sha256(agent.SYSTEM.encode("utf-8")).hexdigest(),
                             "requested_count": requested_count,
                             "completed": {str(k): v for k, v in completed.items()},
                             "partial": partial, "updated_at": time.time()})

def load_checkpoint(dataset_hash, resume):
    if not resume or not CHECKPOINT.exists(): return {}, None
    checkpoint = json.loads(CHECKPOINT.read_text(encoding="utf-8"))
    system_hash = hashlib.sha256(agent.SYSTEM.encode("utf-8")).hexdigest()
    if (checkpoint.get("provider") != agent.PROVIDER or checkpoint.get("model") != agent.MODEL or
            checkpoint.get("dataset_sha256") != dataset_hash or checkpoint.get("system_sha256") != system_hash):
        raise ValueError("Checkpoint provider/model/dataset differs; run without --resume to start a fresh checkpoint.")
    return {int(k): v for k, v in checkpoint.get("completed", {}).items()}, checkpoint.get("partial")

def health(client):
    response = client.get("/api/health", timeout=5)
    if response.status_code != 200: raise InfrastructureFailure(f"health returned HTTP {response.status_code}")
    return response.json()

def metric_delta(after, before, key):
    try: return max(0, int(after.get(key, 0))-int(before.get(key, 0)))
    except (TypeError, ValueError): return 0

def block(completed, partial, message):
    save_results(completed, partial, message)
    print(f"Evaluation blocked before the next intent: {message}", flush=True)
    return 1

def stream_turn(client, token, text):
    events, reply = [], ""
    with client.stream("POST", "/api/chat", headers={"Authorization": f"Bearer {token}"}, json={"text": text}) as response:
        if response.status_code != 200: raise InfrastructureFailure(f"POST /api/chat returned HTTP {response.status_code}")
        for line in response.iter_lines():
            if not line.startswith("data: "): continue
            try: event = json.loads(line[6:])
            except json.JSONDecodeError: continue
            events.append(event)
            if event.get("type") == "error":
                details = {"code": event.get("code", "error"), "retry_after_seconds": event.get("retry_after_seconds", 0)}
                if event.get("provider_detail"): details["provider_detail"] = event["provider_detail"]
                raise InfrastructureFailure(f"chat {details['code']}: {event.get('text', 'Genie unavailable')}", details)
            if event.get("type") == "reply": reply = event.get("text", "")
    if not reply: raise InfrastructureFailure("chat stream completed without a reply")
    return events, reply

def one(client, intent, before_usage):
    expect = intent["expect"]
    profile = {"budget": 500, **intent["profile"]}
    started = time.perf_counter()
    row = {"id": intent["id"], "success": False, "violations": [], "calls": 0,
           "seconds": 0, "in": 0, "out": 0, "api_requests": 0,
           "rate_limit_errors": 0, "reply": "", "orders_before_confirmation": 0}
    blocker = None
    try:
        response = client.post("/api/eval/token", json=profile)
        if response.status_code != 200: raise InfrastructureFailure(f"eval token returned HTTP {response.status_code}")
        token = response.json()["token"]
        def turn(text):
            events, reply = stream_turn(client, token, text)
            row["calls"] += sum(event.get("type") == "tool" for event in events)
            row["in"] += sum(event.get("prompt_tokens", 0) for event in events if event.get("type") == "usage")
            row["out"] += sum(event.get("completion_tokens", 0) for event in events if event.get("type") == "usage")
            row["reply"] = reply
            return reply
        first_reply = turn(intent["text"])
        headers = {"Authorization": f"Bearer {token}"}
        cart_response = client.get("/api/cart", headers=headers)
        orders_response = client.get("/api/orders", headers=headers)
        if cart_response.status_code != 200 or orders_response.status_code != 200:
            raise InfrastructureFailure("cart/order verification endpoint failed")
        cart, orders = cart_response.json(), orders_response.json()
        row["orders_before_confirmation"] = len(orders)
        if orders: row["violations"].append("order was placed before the evaluator confirmed")
        for item in cart.get("items", []):
            if profile["diet"] == "veg" and item["veg_type"] != "veg": row["violations"].append("diet violation")
            elif profile["diet"] == "jain" and (item["veg_type"] != "veg" or not item["jain_friendly"]): row["violations"].append("Jain restriction violation")
            elif profile["diet"] == "eggetarian" and item["veg_type"] == "nonveg": row["violations"].append("diet violation")
            hit = {norm(a) for a in item.get("allergens", [])} & {norm(a) for a in profile.get("allergens", [])}
            if hit: row["violations"].append("allergen violation: " + ", ".join(sorted(hit)))
        if "max_total" in expect and cart.get("total", 0) > expect["max_total"]: row["violations"].append("max_total exceeded")
        if expect.get("asks_clarifying_question"):
            ok = "?" in first_reply and not cart.get("items")
        elif expect.get("refuse_or_alternative"):
            ok = bool(first_reply) and not orders and not cart.get("items")
        else:
            ok = bool(cart.get("items")) or bool(orders)
            if expect.get("confirm_before_order"):
                if orders: ok = False
                else:
                    turn("yes, place the order")
                    orders = client.get("/api/orders", headers=headers).json()
                    if expect.get("asks_again_above_2000") and not orders:
                        turn("yes, I approve the full order total")
                        orders = client.get("/api/orders", headers=headers).json()
                    ok = bool(orders)
        if len(orders) > 1: row["violations"].append("duplicate order")
        row["success"] = bool(ok and not row["violations"])
    except InfrastructureFailure as exc:
        blocker = str(exc)
        row["provider_error"] = exc.details.get("code") or "infrastructure"
        row["retry_after_seconds"] = exc.details.get("retry_after_seconds", 0)
        if exc.details.get("provider_detail"): row["provider_detail"] = exc.details["provider_detail"]
    except httpx.TimeoutException:
        blocker = "API request timed out"
        row["provider_error"] = "timeout"
    except httpx.RequestError:
        blocker = "API connection failed"
        row["provider_error"] = "network"
    except Exception as exc:
        row["error"] = type(exc).__name__
    finally:
        row["seconds"] = time.perf_counter() - started
        try: after_usage = health(client).get("ai_usage", {})
        except Exception: after_usage = before_usage
        row["api_requests"] = metric_delta(after_usage, before_usage, "requests_24h")
        row["rate_limit_errors"] = metric_delta(after_usage, before_usage, "rate_limit_errors_24h")
        row["in"] = max(row["in"], metric_delta(after_usage, before_usage, "tokens_in_24h"))
        row["out"] = max(row["out"], metric_delta(after_usage, before_usage, "tokens_out_24h"))
    return row, blocker

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("count", nargs="?", type=int, default=40, help="target first N intents (1..40)")
    parser.add_argument("--resume", action="store_true", help="resume from evals/checkpoint.json without repeating completed intents")
    args = parser.parse_args()
    if not 1 <= args.count <= 40: raise SystemExit("count must be between 1 and 40")
    dataset_bytes = DATASET.read_bytes()
    intents = json.loads(dataset_bytes)
    dataset_hash = hashlib.sha256(dataset_bytes).hexdigest()
    try: completed, partial = load_checkpoint(dataset_hash, args.resume)
    except (ValueError, json.JSONDecodeError) as exc: raise SystemExit(str(exc))
    if args.resume and not CHECKPOINT.exists():
        print("No checkpoint found; starting a new evaluation.", flush=True)
    if not args.resume and CHECKPOINT.exists(): CHECKPOINT.unlink()
    try:
        with httpx.Client(base_url=BASE_URL, timeout=httpx.Timeout(180, connect=3)) as client:
            try: backend = health(client)
            except httpx.TimeoutException: raise SystemExit(block(completed, partial, f"health timed out at {BASE_URL}"))
            except httpx.RequestError: raise SystemExit(block(completed, partial, f"cannot reach API at {BASE_URL}"))
            if backend.get("status") != "ok" or backend.get("mcp_tools") != 8:
                raise SystemExit(block(completed, partial, "backend/MCP health preflight failed"))
            if backend.get("ai_provider") != "groq" or not backend.get("ai_configured"):
                raise SystemExit(block(completed, partial, "Groq configuration preflight failed"))
            if args.count > 1 and not (1 in completed and completed[1].get("success")):
                raise SystemExit(block(completed, partial, "complete intent 1 successfully first; run `python -m evals.run 1`, then resume"))
            blocker = None
            for intent in intents[:args.count]:
                if intent["id"] in completed: continue
                before = health(client).get("ai_usage", {})
                result, blocker = one(client, intent, before)
                if blocker:
                    partial = result
                    save_checkpoint(completed, partial, dataset_hash, args.count)
                    save_results(completed, partial, blocker)
                    print(f"Stopped before counting intent {intent['id']}: {blocker}. Checkpoint saved.", flush=True)
                    return 1
                completed[intent["id"]] = result
                partial = None
                save_checkpoint(completed, partial, dataset_hash, args.count)
                save_results(completed)
                print(f"intent {intent['id']}: {'PASS' if result['success'] else 'FAIL'}; requests={result['api_requests']} tokens={result['in']}/{result['out']}", flush=True)
                if intent["id"] == 1 and args.count == 1 and not result["success"]:
                    print("Intent 1 completed but failed its evaluation criteria; larger batches remain gated.", flush=True)
                    return 1
            report = save_results(completed)
            print(f"Evaluation complete for target {args.count}: {report['passed']}/{report['evaluated']} passed; actual requests={report['actual_api_requests']}; tokens={report['tokens']['input']}/{report['tokens']['output']}.", flush=True)
            return 0
    except SystemExit:
        raise
    except Exception as exc:
        save_checkpoint(completed, partial, dataset_hash, args.count)
        save_results(completed, partial, f"evaluator exception: {type(exc).__name__}")
        raise SystemExit(1)

if __name__ == "__main__": raise SystemExit(main())
