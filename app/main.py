import contextlib, hmac, json, sqlite3, secrets, os, logging
import httpx
from typing import Literal
from fastapi import FastAPI, HTTPException, Header, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.responses import JSONResponse
from fastapi.responses import Response
from pydantic import BaseModel, Field
from mcp.server.fastmcp import FastMCP, Context
from mcp.server.transport_security import TransportSecuritySettings
from . import core, agent

class Profile(BaseModel):
    diet: Literal["veg", "jain", "eggetarian", "nonveg"]
    allergens: list[str] = []
    city: str
    budget: int = Field(500, gt=0)
    name: str = ""
    email: str = ""
    address: str = ""
    lat: float | None = None
    lng: float | None = None
class Login(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    password: str = Field(min_length=8)
class Signup(Login):
    profile: Profile

class Dish(BaseModel):
    dish_id: str; name: str; restaurant_id: str; restaurant: str; price: int
    spice_level: int; veg_type: str; rating: float; eta_minutes: int
    jain_friendly: bool = False; allergens: list[str] = []; prep_minutes: int = 0
class Item(Dish): qty: int
class Cart(BaseModel):
    items: list[Item]; total: int; over_budget: bool; subtotal: int = 0; budget: int = 0
class Preview(Cart):
    confirmation_id: str; needs_high_value_confirmation: bool; confirmation_expires_in_seconds: int = 300
    confirmation_expires_at: float = 0; restaurant: dict = {}; delivery_address: str = ""; estimated_delivery_minutes: int = 0
    validation_results: dict = {}
    needs_budget_confirmation: bool = False
class Order(BaseModel):
    order_id: str; status: str; total: int; history: list[dict] = []
class Restaurant(BaseModel):
    restaurant_id: str; name: str; cuisine: str; rating: float; is_open: bool

mcp = FastMCP("twiggy", stateless_http=True, json_response=True,
              transport_security=TransportSecuritySettings(
                  enable_dns_rebinding_protection=True,
                  allowed_hosts=[x.strip() for x in os.getenv("MCP_ALLOWED_HOSTS", "localhost:8000,127.0.0.1:8000,testserver").split(",") if x.strip()],
                  allowed_origins=[x.strip() for x in os.getenv("MCP_ALLOWED_ORIGINS", "").split(",") if x.strip()]))

def me(ctx: Context):
    header = ctx.request_context.request.headers.get("authorization", "")
    return core.user(header.removeprefix("Bearer "))

@mcp.tool()
def search_restaurants(ctx: Context, dish: str = "", cuisine: str = "", max_price: int | None = None, min_rating: float = 0,
                       max_eta_minutes: int | None = None, min_spice: int = 1, max_spice: int = 5, veg_only: bool = False) -> list[Dish]:
    """Find up to six best matching safe dishes; each result retains full decision fields."""
    return core.search(me(ctx)[1], dish, cuisine, max_price, min_rating, max_eta_minutes, min_spice, max_spice, veg_only)[:6]
@mcp.tool()
def get_menu(ctx: Context, restaurant_id: str) -> list[Dish]:
    """Get up to eight menu items filtered for this user's diet and allergens."""
    return core.menu(me(ctx)[1], restaurant_id)[:8]
@mcp.tool()
def add_to_cart(ctx: Context, dish_id: str, quantity: int = 1) -> Cart:
    """Set a dish's quantity in the cart (0 removes it)."""
    return core.set_item(*me(ctx), dish_id, quantity)
@mcp.tool()
def view_cart(ctx: Context) -> Cart:
    """Show the cart."""
    return core.cart(*me(ctx))
@mcp.tool()
def preview_order(ctx: Context) -> Preview:
    """Preview the order. Show it to the user and wait for a yes."""
    return core.preview(*me(ctx))
@mcp.tool()
def place_order(ctx: Context, confirmation_id: str, confirm_high_value: bool = False) -> Order:
    """Place a previewed order, only after the user said yes."""
    return core.place(*me(ctx), confirmation_id, confirm_high_value)
@mcp.tool()
def track_order(ctx: Context, order_id: str) -> Order:
    """Current status of an order."""
    return core.track(me(ctx)[0], order_id)
@mcp.tool()
def cancel_order(ctx: Context, order_id: str) -> Order:
    """Cancel an order that is not yet being prepared."""
    return core.cancel(me(ctx)[0], order_id)

mcp_app = mcp.streamable_http_app()

@contextlib.asynccontextmanager
async def lifespan(_):
    async with mcp.session_manager.run(): yield

app = FastAPI(title="Twiggy", lifespan=lifespan)
log = logging.getLogger("twiggy.api")

@app.exception_handler(core.Refused)
def refused(_, e): return JSONResponse({"error": str(e)}, 400)

@app.post("/api/signup")
def signup(s: Signup):
    try: return {"token": core.create_user(s.profile.model_dump(), s.email.strip().lower(), s.password)}
    except sqlite3.IntegrityError: raise HTTPException(409, "Email already registered")
@app.post("/api/login")
def login(l: Login):
    row = core.q("select pw,token from users where email=?", l.email.strip().lower())
    if not row or not hmac.compare_digest(core.hash_pw(l.password, row[0][0].split("$")[0]), row[0][0]):
        raise HTTPException(401, "Wrong email or password")
    return {"token": row[0][1]}
@app.post("/api/eval/token")
def eval_token(p: Profile): return {"token": core.create_user(p.model_dump())}
@app.get("/api/health")
def health():
    cfg = agent.config_status()
    return {"status": "ok", "restaurants": len(core.R), "dishes": len(core.D),
            "ai_provider": cfg["provider"], "ai_configured": cfg["configured"], "ai_model": cfg["model"],
            "mcp_tools": len(mcp._tool_manager.list_tools()), "ai_usage": agent.limiter.snapshot()}
def authenticated(authorization: str):
    if not authorization.startswith("Bearer "): raise HTTPException(401, "Bearer token required")
    try:
        return core.user(authorization.removeprefix("Bearer ").strip())
    except core.Refused:
        raise HTTPException(401, "Your session is invalid or expired. Please sign in again.")

@app.get("/api/profile")
def get_profile(authorization: str = Header("")):
    return authenticated(authorization)[1]
@app.put("/api/profile")
def put_profile(p: Profile, authorization: str = Header("")):
    uid, _ = authenticated(authorization)
    return core.update_profile(uid, p.model_dump())
@app.post("/api/logout")
def logout(authorization: str = Header("")):
    uid, _ = authenticated(authorization)
    replacement = secrets.token_urlsafe(32)
    core.q("update users set token=? where id=?", replacement, uid)
    return {"logged_out": True}
@app.get("/api/restaurants")
def restaurants(city: str = "", cuisine: str = "", min_rating: float = 0) -> list[Restaurant]:
    return [Restaurant(restaurant_id=r["id"], **{k: r[k] for k in ("name", "cuisine", "rating", "is_open")})
            for r in core.R.values() if city in ("", r["city"]) and cuisine.lower() in r["cuisine"].lower() and r["rating"] >= min_rating]

@app.get("/api/restaurants/{restaurant_id}/menu")
def restaurant_menu(restaurant_id: str, authorization: str = Header("")):
    _, profile = authenticated(authorization)
    if restaurant_id not in core.R: raise HTTPException(404, "Restaurant not found")
    return core.menu(profile, restaurant_id)
@app.get("/api/dishes")
def dishes(q: str = "", cuisine: str = "", max_price: int | None = None, min_rating: float = 0,
           max_eta: int | None = None, min_spice: int = 1, max_spice: int = 5, category: str = "",
           authorization: str = Header("")):
    _, profile = authenticated(authorization)
    return core.search(profile, q, cuisine, max_price, min_rating, max_eta, min_spice, max_spice,
                       category=category, limit=None if category else 20)

@app.get("/api/dish-categories")
def dish_categories(cuisine: str = "", max_price: int | None = None, authorization: str = Header("")):
    _, profile = authenticated(authorization)
    available = core.search(profile, cuisine=cuisine, max_price=max_price, limit=None)
    counts = {name: 0 for name, _ in core.FOOD_CATEGORIES}
    for item in available:
        dish = core.D[item["dish_id"]]
        for name in core.dish_categories(dish):
            counts[name] += 1
    rows = [{"name": "All Food", "icon": "🍽️", "count": len(available)}]
    rows.extend({"name": name, "icon": icon, "count": counts[name]}
                for name, icon in core.FOOD_CATEGORIES if counts[name] > 0)
    return rows
@app.put("/api/cart/{dish_id}")
def put_cart(dish_id: str, quantity: int = Query(..., ge=0, le=20), authorization: str = Header("")):
    uid, profile = authenticated(authorization)
    return core.set_item(uid, profile, dish_id, quantity)
@app.get("/api/cart")
def get_cart(authorization: str = Header("")):
    return core.cart(*authenticated(authorization))
@app.post("/api/orders/preview")
def preview_order(authorization: str = Header("")):
    return core.preview(*authenticated(authorization))
class PlaceRequest(BaseModel): confirmation_id: str; confirm_high_value: bool = False
@app.post("/api/orders")
def place_order(body: PlaceRequest, authorization: str = Header("")):
    return core.place(*authenticated(authorization), body.confirmation_id, body.confirm_high_value)
@app.get("/api/orders")
def orders(authorization: str = Header("")):
    uid, _ = authenticated(authorization)
    return core.order_history(uid)
@app.get("/api/orders/{order_id}")
def order(order_id: str, authorization: str = Header("")):
    uid, _ = authenticated(authorization)
    return core.order_detail(uid, order_id)
@app.post("/api/orders/{order_id}/cancel")
def cancel_order(order_id: str, authorization: str = Header("")):
    uid, _ = authenticated(authorization)
    return core.cancel(uid, order_id)

class Chat(BaseModel):
    text: str = Field(min_length=1, max_length=1000)

@app.get("/")
def home(): return FileResponse(core.ROOT/"app/static/index.html")
@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="18" fill="#ee5b20"/><path d="M18 42c3-17 13-24 29-23-1 17-9 28-26 29m8 2c3-10 9-18 18-25" fill="none" stroke="#fff9f1" stroke-width="5" stroke-linecap="round"/></svg>'
    return Response(svg, media_type="image/svg+xml")
@app.post("/api/chat")
async def chat(body: Chat, authorization: str = Header("")):
    token = authorization.removeprefix("Bearer ").strip()
    authenticated(authorization)
    async def events():
        try:
            async for e in agent.run(app, token, body.text): yield f"data: {json.dumps(e)}\n\n"
        except Exception as exc:
            agent.sessions.pop(token, None)
            category, message = agent.safe_error(exc)
            # Deliberately omit exception text, request content and authorization headers.
            log.error("Genie turn failed category=%s exception_type=%s api_status=%s provider_error=%s",
                      category, type(exc).__name__,
                      exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else "",
                      agent.sanitized_exception_detail(exc))
            retry_after = exc.retry_after if isinstance(exc, agent.RateLimitBlocked) else 0
            yield f"data: {json.dumps({'type':'error','code':category,'text':message,'provider_detail':agent.sanitized_exception_detail(exc),'retry_after_seconds':retry_after,'ai_usage':agent.limiter.snapshot()})}\n\n"
    return StreamingResponse(events(), media_type="text/event-stream")

app.mount("/", mcp_app)  # serves /mcp
