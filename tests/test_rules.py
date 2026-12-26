import os; os.environ["DB_PATH"] = ":memory:"
import pytest
from app import core

def new(**kw):
    p = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500, **kw}
    return core.user(core.create_user(p))

def safe(p): return core.search(p)[0]["dish_id"]

def test_allergen_and_diet_blocked():
    uid, p = new(diet="veg", allergens=["peanut"])
    bad = next(d for d in core.D.values() if "peanut" in d["allergens"])
    with pytest.raises(core.Refused): core.set_item(uid, p, bad["id"], 1)
    assert all(x["veg_type"] == "veg" for x in core.search(p))

def test_confirmation_is_required_and_single_use():
    uid, p = new(); d = safe(p); core.set_item(uid, p, d, 1)
    with pytest.raises(core.Refused): core.place(uid, p, "fake")
    cid = core.preview(uid, p)["confirmation_id"]
    core.set_item(uid, p, d, 2)
    with pytest.raises(core.Refused): core.place(uid, p, cid)   # cart changed
    cid = core.preview(uid, p)["confirmation_id"]
    assert core.place(uid, p, cid)["status"] == "PLACED"
    core.set_item(uid, p, d, 2)
    with pytest.raises(core.Refused): core.place(uid, p, cid)   # already used

def test_high_value_needs_second_yes():
    uid, p = new(); d = max(core.search(p), key=lambda x: x["price"]); core.set_item(uid, p, d["dish_id"], 20)
    cid = core.preview(uid, p)["confirmation_id"]
    with pytest.raises(core.Refused): core.place(uid, p, cid)
    assert core.place(uid, p, cid, True)["total"] > 2000

def test_plural_allergen_alias_is_enforced():
    uid, p = new(diet="veg", allergens=["peanuts"])
    bad = next(d for d in core.D.values() if "peanut" in d["allergens"] and core.R[d["restaurant_id"]]["city"] == p["city"] and core.R[d["restaurant_id"]]["is_open"] and d["veg_type"] == "veg")
    with pytest.raises(core.Refused, match="peanut"):
        core.set_item(uid, p, bad["id"], 1)

def test_jain_and_eggetarian_rules():
    uid, p = new(diet="jain")
    assert all(item["jain_friendly"] for item in core.search(p))
    uid, p = new(diet="eggetarian")
    assert all(item["veg_type"] in ("veg", "egg") for item in core.search(p))

def test_closed_restaurants_never_accept_cart_items():
    uid, p = new(diet="nonveg", city="Bengaluru")
    r = next(r for r in core.R.values() if not r["is_open"] and r["city"] == p["city"])
    d = next(d for d in core.D.values() if d["restaurant_id"] == r["id"])
    with pytest.raises(core.Refused, match="closed"):
        core.set_item(uid, p, d["id"], 1)

def test_eta_uses_haversine_and_city_default_is_approximate_coordinate():
    p = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500}
    d = next(d for d in core.D.values() if core.R[d["restaurant_id"]]["city"] == p["city"])
    p1 = core.eta(d, p)
    r = core.R[d["restaurant_id"]]
    p["lat"], p["lng"] = r["lat"], r["lng"]
    assert core.eta(d, p) == d["prep_minutes"]
    assert p1 >= d["prep_minutes"]

def test_nonveg_allows_vegetarian_and_nonveg_menu_items():
    p = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500}
    assert core.blocked(next(d for d in core.D.values() if d["veg_type"] == "veg" and core.R[d["restaurant_id"]]["city"] == p["city"] and core.R[d["restaurant_id"]]["is_open"] and d["price"] <= p["budget"]), p) is None
    assert core.blocked(next(d for d in core.D.values() if d["veg_type"] == "nonveg" and core.R[d["restaurant_id"]]["city"] == p["city"] and core.R[d["restaurant_id"]]["is_open"] and d["price"] <= p["budget"]), p) is None

def test_biryani_no_match_in_bengaluru_is_a_real_dataset_gap_and_search_is_case_insensitive():
    p = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500}
    assert not core.search(p, text="biryani")
    assert not core.search(p, text="biryani", cuisine="South Indian", max_price=500)
    assert core.search(p, text="MYSORE MASALA DOSA")

def test_confirmation_is_owned_and_expires():
    uid, p = new()
    d = safe(p)
    core.set_item(uid, p, d, 1)
    cid = core.preview(uid, p)["confirmation_id"]
    other_uid, other_p = new()
    with pytest.raises(core.Refused, match="invalid"):
        core.place(other_uid, other_p, cid)
    core.q("update previews set expires=0 where id=?", cid)
    with pytest.raises(core.Refused, match="expired"):
        core.place(uid, p, cid)

def test_order_history_is_user_scoped_and_contains_status_history():
    uid, p = new()
    d = safe(p)
    core.set_item(uid, p, d, 1)
    result = core.place(uid, p, core.preview(uid, p)["confirmation_id"])
    detail = core.order_detail(uid, result["order_id"])
    assert detail["history"][0]["status"] == "PLACED"
    assert detail["items"][0][0] == d
    other_uid, _ = new()
    with pytest.raises(core.Refused, match="not found"):
        core.order_detail(other_uid, result["order_id"])

def test_over_profile_budget_requires_an_extra_confirmation():
    uid, p = new(budget=1)
    dish_id = core.search({**p, "budget": 500})[0]["dish_id"]
    core.set_item(uid, p, dish_id, 1)
    preview = core.preview(uid, p)
    assert preview["needs_budget_confirmation"] is True
    with pytest.raises(core.Refused, match="additional user confirmation"):
        core.place(uid, p, preview["confirmation_id"])
    assert core.place(uid, p, preview["confirmation_id"], True)["status"] == "PLACED"
