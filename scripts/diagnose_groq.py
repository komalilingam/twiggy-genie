"""Inspect Groq model access without printing the API key or authorization headers."""
import json, os, re
from pathlib import Path
import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
KEY = os.getenv("GROQ_API_KEY", "").strip()
BASE = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1").strip().rstrip("/")
PREFERRED = ("openai/gpt-oss-20b", "openai/gpt-oss-120b", "qwen/qwen3.8-27b", "llama-3.3-70b-versatile")

def sanitize(value):
    text = str(value)
    if KEY: text = text.replace(KEY, "[redacted-key]")
    text = re.sub(r"(?i)bearer\s+[a-z0-9._~+/-]+=*", "Bearer [redacted]", text)
    text = re.sub(r"gsk_[a-zA-Z0-9_-]{16,}", "[redacted-key]", text)
    return text[:800]

def main():
    if not KEY:
        print("Groq model access check blocked: GROQ_API_KEY is empty.")
        return 2
    try:
        with httpx.Client(timeout=httpx.Timeout(8.0, connect=3.0), follow_redirects=False) as client:
            response = client.get(f"{BASE}/models", headers={"Authorization": f"Bearer {KEY}"})
    except httpx.TimeoutException as exc:
        print(f"Groq model access check failed: timeout ({type(exc).__name__}).")
        return 1
    except httpx.RequestError as exc:
        print(f"Groq model access check failed: network ({type(exc).__name__}).")
        return 1
    print(f"Groq /models HTTP status: {response.status_code}")
    if response.status_code != 200:
        try:
            body = response.json()
            detail = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        except ValueError:
            detail = response.text
        print(f"Sanitized response body: {sanitize(detail)}")
        print("Response source hints:", json.dumps({k: response.headers[k] for k in ("server", "via", "cf-ray", "x-request-id") if k in response.headers}))
        return 1
    try:
        ids = sorted(item["id"] for item in response.json().get("data", []) if isinstance(item, dict) and isinstance(item.get("id"), str))
    except (ValueError, AttributeError):
        print("Groq /models returned HTTP 200 with an unrecognized response schema.")
        return 1
    available = set(ids)
    selected = next((model for model in PREFERRED if model in available), None)
    print("Accessible model IDs:", json.dumps(ids))
    print("Accessible function-calling candidate:", selected or "none in configured candidate list")
    return 0 if selected else 1

if __name__ == "__main__": raise SystemExit(main())
