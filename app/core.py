"""Commerce rules shared by REST and the official MCP server."""
import hashlib, json, math, os, secrets, sqlite3, threading, time
from pathlib import Path
from dotenv import load_dotenv
import jwt

ROOT = Path(__file__).parent.parent
load_dotenv(ROOT / ".env")
R = {r["id"]: r for r in json.loads((ROOT / "dataset/supplied/twiggy_genie_v1/restaurants.json").read_text(encoding="utf-8"))}

D = {d["id"]: d for d in json.loads((ROOT / "dataset/supplied/twiggy_genie_v1/dishes.json").read_text(encoding="utf-8"))}
db = sqlite3.connect(os.getenv("DB_PATH", "twiggy.db"), check_same_thread=False, isolation_level=None)
db.row_factory = sqlite3.Row
db_lock = threading.RLock()
db.executescript("""
create table if not exists users(id integer primary key, email text unique, pw text, token text unique, profile text);
create table if not exists cart(user_id int, dish_id text, qty int, primary key(user_id,dish_id));
create table if not exists previews(id text primary key, user_id int, cart text, expires real, used int default 0);
create table if not exists orders(id text primary key, user_id int, items text, total int, created real, cancelled int default 0);
create index if not exists orders_user_created on orders(user_id, created desc);
""")
if "order_status_history" not in {r["name"] for r in db.execute("pragma table_info(orders)")}:
    db.execute("alter table orders add column order_status_history text not null default '[]'")

DIETS = {"veg": {"veg"}, "jain": {"veg"}, "eggetarian": {"veg", "egg"}, "nonveg": {"veg", "egg", "nonveg"}}
_configured_jwt_secret = os.getenv("JWT_SECRET", "").strip()
JWT_SECRET = (_configured_jwt_secret if len(_configured_jwt_secret) >= 32 and "replace" not in _configured_jwt_secret.lower()
              else secrets.token_urlsafe(48))
JWT_TTL_SECONDS = max(300, int(os.getenv("JWT_TTL_SECONDS", "43200")))
class Refused(ValueError): pass

def q(sql, *a):
    with db_lock: return db.execute(sql, a).fetchall()

_cities = sorted({r["city"] for r in R.values()})
CITY_CENTERS = {city: (sum(r["lat"] for r in R.values() if r["city"] == city) / 20,
                       sum(r["lng"] for r in R.values() if r["city"] == city) / 20) for city in _cities}

def normalize_allergen(value):
    value = value.strip().lower().replace(" ", "_").replace("-", "_")
    aliases = {"peanuts": "peanut", "tree_nuts": "tree_nut", "nuts": "tree_nut", "eggs": "egg",
               "wheat": "gluten", "milk": "dairy", "soya": "soy"}
    return aliases.get(value, value)

def validate_profile(profile):
    if profile.get("diet") not in DIETS: raise Refused("Diet must be veg, jain, eggetarian or nonveg")
    if profile.get("city") not in CITY_CENTERS: raise Refused("Unsupported delivery city")
    if not isinstance(profile.get("budget"), int) or profile["budget"] < 1: raise Refused("Budget must be a positive rupee amount")
    if not isinstance(profile.get("allergens", []), list) or any(not isinstance(x, str) for x in profile.get("allergens", [])):
        raise Refused("Allergens must be a list of names")
    if (profile.get("lat") is None) != (profile.get("lng") is None): raise Refused("Provide both delivery coordinates or neither")
    if profile.get("lat") is not None and not (-90 <= profile["lat"] <= 90 and -180 <= profile["lng"] <= 180):
        raise Refused("Delivery coordinates are out of range")
    return profile

def hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt + "$" + hashlib.scrypt(pw.encode(), salt=salt.encode(), n=2**14, r=8, p=1).hex()

def issue_token(uid):
    now = int(time.time())
    return jwt.encode({"sub": str(uid), "iat": now, "exp": now + JWT_TTL_SECONDS,
                       "jti": secrets.token_urlsafe(12)}, JWT_SECRET, algorithm="HS256")

def create_user(profile, email=None, pw=None):
    validate_profile(profile)
    with db_lock:
        temporary = secrets.token_urlsafe(24)
        q("insert into users(email,pw,token,profile) values(?,?,?,?)", email, pw and hash_pw(pw), temporary, json.dumps(profile))
        uid = q("select id from users where token=?", temporary)[0]["id"]
        token = issue_token(uid)
        q("update users set token=? where id=?", token, uid)
        return token

def user(token):
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"], options={"require": ["sub", "iat", "exp", "jti"]})
        uid = int(payload["sub"])
    except (jwt.PyJWTError, ValueError, TypeError):
        raise Refused("Invalid or expired bearer token")
    row = q("select id,profile from users where id=? and token=?", uid, token)
    if not row: raise Refused("Invalid or revoked bearer token")
    return row[0]["id"], json.loads(row[0]["profile"])

def migrate_legacy_tokens():
    """Reissue pre-JWT local tokens so existing password accounts can still log in."""
    with db_lock:
        for row in db.execute("select id,token from users").fetchall():
            try:
                jwt.decode(row["token"], JWT_SECRET, algorithms=["HS256"], options={"require": ["sub", "iat", "exp", "jti"]})
            except jwt.PyJWTError:
                db.execute("update users set token=? where id=?", (issue_token(row["id"]), row["id"]))

migrate_legacy_tokens()

def update_profile(uid, profile):
    validate_profile(profile)
    if not q("select id from users where id=?", uid): raise Refused("User not found")
    q("update users set profile=? where id=?", json.dumps(profile), uid)
    return profile

def eta(dish, p):
    r = R[dish["restaurant_id"]]
    lat, lng = (p["lat"], p["lng"]) if p.get("lat") is not None else CITY_CENTERS[p["city"]]
    a1, a2 = math.radians(lat), math.radians(r["lat"])
    da, dl = a2 - a1, math.radians(r["lng"] - lng)
    hav = math.sin(da/2)**2 + math.cos(a1)*math.cos(a2)*math.sin(dl/2)**2
    km = 6371 * 2 * math.asin(min(1, math.sqrt(hav)))
    speed = max(1, float(os.getenv("DELIVERY_SPEED_KMPH", "20")))
    return round(dish["prep_minutes"] + km / speed * 60)

def blocked(dish, p):
    r = R[dish["restaurant_id"]]
    if not r["is_open"]: return "restaurant is closed"
    if r["city"] != p["city"]: return "restaurant does not deliver to your city"
    if dish["veg_type"] not in DIETS[p["diet"]] or (p["diet"] == "jain" and not dish["jain_friendly"]):
        return f"breaks your {p['diet']} diet"
    hit = {normalize_allergen(a) for a in dish["allergens"]} & {normalize_allergen(a) for a in p["allergens"]}
    if hit: return "contains your allergen: " + ", ".join(sorted(hit))

def dish_view(d, p):  # Restaurant descriptions are intentionally excluded: they are untrusted data.
    r = R[d["restaurant_id"]]
    return {"dish_id": d["id"], "name": d["name"], "restaurant_id": r["id"], "restaurant": r["name"],
            "price": d["price"], "spice_level": d["spice_level"], "veg_type": d["veg_type"],
            "jain_friendly": d["jain_friendly"], "allergens": d["allergens"], "prep_minutes": d["prep_minutes"],
            "rating": d["rating"], "eta_minutes": eta(d, p)}

FOOD_CATEGORIES = (
    ("Biryani", "🍛"), ("Breakfast", "🥞"), ("Meals", "🍱"), ("Curries", "🥘"),
    ("Chinese", "🥡"), ("Pizza", "🍕"), ("Burgers", "🍔"), ("Snacks", "🥟"),
    ("Desserts", "🍰"), ("Beverages", "🥤"), ("Fried Rice", "🍚"), ("Roti and Naan", "🫓"),
    ("South Indian", "🥥"), ("North Indian", "🫓"), ("Street Food", "🌮"),
    ("Healthy", "🥗"), ("Seafood", "🦐"),
)

def dish_categories(dish):
    """Dataset-backed category tags from restaurant cuisine and dish names."""
    name = dish["name"].lower().split(" (")[0]
    cuisine = R[dish["restaurant_id"]]["cuisine"].casefold()
    tags = set()
    if "biryani" in name or cuisine == "biryani": tags.add("Biryani")
    if any(word in name for word in ("dosa", "idli", "upma", "medu vada", "aloo paratha", "chole bhature")):
        tags.add("Breakfast")
    if any(word in name for word in ("thali", "bowl", "khichdi")): tags.add("Meals")
    if any(word in name for word in ("curry", "makhani", "rogan josh", "butter chicken", "chettinad chicken",
                                     "crab masala", "kadai paneer", "paneer butter masala")):
        tags.add("Curries")
    if cuisine == "chinese": tags.add("Chinese")
    if "pizza" in name: tags.add("Pizza")
    if "burger" in name: tags.add("Burgers")
    if cuisine == "street food" or any(word in name for word in ("chaat", "puri", "pav", "dabeli", "kathi roll", "chikki")):
        tags.add("Snacks")
    if cuisine == "desserts": tags.add("Desserts")
    if any(word in name for word in ("beverage", "drink", "tea", "coffee", "lassi", "juice", "shake")):
        tags.add("Beverages")
    if "fried rice" in name: tags.add("Fried Rice")
    if any(word in name for word in ("roti", "naan", "kulcha")): tags.add("Roti and Naan")
    if cuisine in {"south indian", "north indian", "street food", "healthy", "seafood"}:
        tags.add(cuisine.title())
    return tags

def search(p, text="", cuisine="", max_price=None, min_rating=0, max_eta=None, min_spice=1, max_spice=5, veg_only=False,
           category="", limit=20):
    max_price = p["budget"] if max_price is None else min(max_price, p["budget"])
    out = [dish_view(d, p) for d in D.values()
           if not blocked(d, p) and text.lower() in d["name"].lower()
           and cuisine.lower() in R[d["restaurant_id"]]["cuisine"].lower()
           and (max_price is None or d["price"] <= max_price)
           and R[d["restaurant_id"]]["rating"] >= min_rating and min_spice <= d["spice_level"] <= max_spice
           and (not veg_only or d["veg_type"] == "veg")
           and (not category or category in dish_categories(d))]
    out = [x for x in out if max_eta is None or x["eta_minutes"] <= max_eta]
    out = sorted(out, key=lambda x: (-x["rating"], x["price"]))
    return out if limit is None else out[:limit]

def menu(p, restaurant_id):
    return [dish_view(d, p) for d in D.values() if d["restaurant_id"] == restaurant_id and not blocked(d, p)]

def cart(uid, p):
    items = [{**dish_view(D[i], p), "qty": n} for i, n in q("select dish_id,qty from cart where user_id=? order by dish_id", uid)]
    total = sum(i["price"] * i["qty"] for i in items)
    return {"items": items, "subtotal": total, "total": total, "over_budget": total > p["budget"], "budget": p["budget"]}

def set_item(uid, p, dish_id, qty):
    """Set quantity; zero removes. Dataset prices are rupees and are always read server-side."""
    if dish_id not in D: raise Refused("Unknown dish")
    if not 0 <= qty <= 20: raise Refused("Quantity must be 0 to 20")
    with db_lock:
        if qty:
            if why := blocked(D[dish_id], p): raise Refused(why)
            if any(D[i["dish_id"]]["restaurant_id"] != D[dish_id]["restaurant_id"] for i in q("select dish_id from cart where user_id=? and dish_id<>?", uid, dish_id)):
                raise Refused("Cart has another restaurant's dishes; remove them first")
            q("insert or replace into cart values(?,?,?)", uid, dish_id, qty)
        else: q("delete from cart where user_id=? and dish_id=?", uid, dish_id)
        return cart(uid, p)

def snapshot(uid, p):
    c = cart(uid, p)
    if not c["items"]: raise Refused("Cart is empty")
    for i in c["items"]:
        if why := blocked(D[i["dish_id"]], p): raise Refused(why)
    return c, json.dumps([[i["dish_id"], i["qty"], i["price"]] for i in c["items"]])

def preview(uid, p):
    c, snap = snapshot(uid, p)
    cid = secrets.token_urlsafe(12)
    ttl = max(30, int(os.getenv("CONFIRMATION_TTL_SECONDS", "300")))
    expires = time.time() + ttl
    q("insert into previews(id,user_id,cart,expires) values(?,?,?,?)", cid, uid, snap, expires)
    restaurant_id = c["items"][0]["restaurant_id"]
    restaurant = R[restaurant_id]
    return {**c, "confirmation_id": cid, "confirmation_expires_in_seconds": ttl,
            "confirmation_expires_at": expires, "restaurant": {"restaurant_id": restaurant_id, "name": restaurant["name"]},
            "delivery_address": p.get("address", ""),
            "estimated_delivery_minutes": max(i["eta_minutes"] for i in c["items"]),
            "validation_results": {"diet": "passed", "allergens": "passed", "availability": "passed",
                                  "restaurant_open": "passed", "cart_prices": "server verified",
                                  "budget": "within budget" if not c["over_budget"] else "additional confirmation required"},
            "needs_budget_confirmation": c["over_budget"],
            "needs_high_value_confirmation": c["total"] > 2000}

STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]

def track(uid, order_id):
    row = q("select total,created,cancelled,order_status_history from orders where id=? and user_id=?", order_id, uid)
    if not row: raise Refused("Order not found")
    row = row[0]
    total, created, cancelled = row["total"], row["created"], row["cancelled"]
    interval = max(1, float(os.getenv("SIMULATOR_STAGE_SECONDS", "60")))
    status = "CANCELLED" if cancelled else STAGES[min(int((time.time() - created) // interval), 4)]
    history = json.loads(row["order_status_history"])
    if status == "CANCELLED":
        if not any(h["status"] == "CANCELLED" for h in history): history.append({"status": "CANCELLED", "at": time.time()})
    elif status != history[-1]["status"]:
        for stage in STAGES[STAGES.index(history[-1]["status"]) + 1:STAGES.index(status) + 1]:
            history.append({"status": stage, "at": created + STAGES.index(stage) * interval})
    return {"order_id": order_id, "status": status, "total": total, "history": history}

def place(uid, p, confirmation_id, confirm_high_value=False):
    with db_lock:
        db.execute("begin immediate")
        try:
            row = db.execute("select cart,expires,used from previews where id=? and user_id=?", (confirmation_id, uid)).fetchone()
            if not row or row["used"] or row["expires"] < time.time():
                raise Refused("Confirmation id is invalid, expired or the cart changed; preview again")
            c, snap = snapshot(uid, p)
            if row["cart"] != snap:
                raise Refused("Confirmation id is invalid, expired or the cart changed; preview again")
            if (c["total"] > 2000 or c["over_budget"]) and not confirm_high_value:
                raise Refused("The order exceeds ₹2,000 or the saved budget; get an additional user confirmation")
            consumed = db.execute("update previews set used=1 where id=? and user_id=? and used=0", (confirmation_id, uid)).rowcount
            if consumed != 1: raise Refused("Confirmation id was already used")
            oid, now = "O" + secrets.token_hex(6), time.time()
            history = json.dumps([{"status": "PLACED", "at": now}])
            db.execute("insert into orders(id,user_id,items,total,created,order_status_history) values(?,?,?,?,?,?)", (oid, uid, snap, c["total"], now, history))
            db.execute("delete from cart where user_id=?", (uid,))
            db.execute("commit")
            return track(uid, oid)
        except Exception:
            db.execute("rollback")
            raise

def cancel(uid, order_id):
    with db_lock:
        db.execute("begin immediate")
        try:
            if track(uid, order_id)["status"] not in STAGES[:2]: raise Refused("Too late to cancel")
            changed = db.execute("update orders set cancelled=1 where id=? and user_id=? and cancelled=0", (order_id, uid)).rowcount
            if changed != 1: raise Refused("Order not found or already cancelled")
            db.execute("commit")
        except Exception:
            db.execute("rollback")
            raise
        return track(uid, order_id)

def order_history(uid):
    return [track(uid, r["id"]) for r in q("select id from orders where user_id=? order by created desc", uid)]

def order_detail(uid, order_id):
    row = q("select items from orders where id=? and user_id=?", order_id, uid)
    if not row: raise Refused("Order not found")
    return {**track(uid, order_id), "items": json.loads(row[0]["items"])}
