"""Validate dataset counts, original identifiers and restaurant relationships."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DATASET = ROOT / "dataset/supplied/twiggy_genie_v1"
restaurants = json.loads((DATASET / "restaurants.json").read_text(encoding="utf-8"))
dishes = json.loads((DATASET / "dishes.json").read_text(encoding="utf-8"))
intents = json.loads((DATASET / "intents.json").read_text(encoding="utf-8"))
from app import core
rids = {r["id"] for r in restaurants}
assert len(restaurants) == 120, f"expected 120 restaurants, found {len(restaurants)}"
assert len(dishes) == 3000, f"expected 3000 dishes, found {len(dishes)}"
assert len(intents) == 40, f"expected 40 intents, found {len(intents)}"
assert set(core.R) == {r["id"] for r in restaurants}, "runtime restaurant IDs differ from the supplied source"
assert set(core.D) == {d["id"] for d in dishes}, "runtime dish IDs differ from the supplied source"
assert len(rids) == len(restaurants), "restaurant IDs are not unique"
assert len({d["id"] for d in dishes}) == len(dishes), "dish IDs are not unique"
assert all(d["restaurant_id"] in rids for d in dishes), "dish has an unknown restaurant ID"
assert {r["city"] for r in restaurants} == {"Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"}
print(f"Validated: {len(restaurants)} restaurants, {len(dishes)} dishes, {len(intents)} intents")
