"""Make one minimal Groq request without printing or exposing the API key."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import load_dotenv
ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
from app import agent

def main():
    status = agent.config_status()
    if not status["configured"]:
        print("Groq check blocked: GROQ_API_KEY is empty or missing from the project .env.")
        return 2
    try:
        agent.probe()
        print(f"Groq connectivity passed for configured model {status['model']}.")
        return 0
    except Exception as exc:
        category, detail = agent.safe_error(exc)
        provider = agent.sanitized_exception_detail(exc)
        suffix = f" provider={provider}" if provider else ""
        print(f"Groq connectivity failed category={category}: {detail}{suffix}")
        return 1

if __name__ == "__main__": raise SystemExit(main())
