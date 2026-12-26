"""Verify the live Streamable HTTP endpoint with the official independent MCP client."""
import asyncio, os, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv
load_dotenv(ROOT / ".env")
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from app import core

EXPECTED = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order",
            "place_order", "track_order", "cancel_order"}

async def main():
    profile = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500}
    token = core.create_user(profile)
    base = os.getenv("MCP_SERVER_URL", "http://localhost:8000/mcp")
    async with streamablehttp_client(base, headers={"Authorization": f"Bearer {token}"}, timeout=10) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.list_tools()
            names = {tool.name for tool in listed.tools}
            if names != EXPECTED:
                raise RuntimeError(f"MCP tool set mismatch: expected {len(EXPECTED)}, received {len(names)}")

            sample = core.search(profile)[0]
            calls = [
                ("search_restaurants", {"dish": "dosa"}),
                ("get_menu", {"restaurant_id": sample["restaurant_id"]}),
                ("add_to_cart", {"dish_id": sample["dish_id"], "quantity": 1}),
                ("view_cart", {}),
                ("preview_order", {}),
                # These three calls are deliberate refusal checks; they cannot place/cancel real orders.
                ("place_order", {"confirmation_id": "invalid-test-confirmation"}),
                ("track_order", {"order_id": "invalid-test-order"}),
                ("cancel_order", {"order_id": "invalid-test-order"}),
            ]
            for name, arguments in calls:
                result = await session.call_tool(name, arguments)
                if name in {"place_order", "track_order", "cancel_order"}:
                    if not result.isError:
                        raise RuntimeError(f"Safety check unexpectedly succeeded for {name}")
                elif result.isError:
                    raise RuntimeError(f"MCP tool failed: {name}")
            print("Independent MCP client passed: all 8 schemas and calls; invalid order operations were refused.")

if __name__ == "__main__": asyncio.run(main())
