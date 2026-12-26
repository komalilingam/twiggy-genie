"""Print exact dataset filter counts for a no-result discovery query."""
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import core

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--city", default="Bengaluru")
    parser.add_argument("--query", default="biryani")
    parser.add_argument("--cuisine", default="South Indian")
    parser.add_argument("--diet", choices=core.DIETS, default="nonveg")
    parser.add_argument("--budget", type=int, default=500)
    parser.add_argument("--allergen", action="append", default=[])
    args = parser.parse_args()
    profile = {"city": args.city, "diet": args.diet, "budget": args.budget, "allergens": args.allergen}
    rows = list(core.D.values())
    city = [d for d in rows if core.R[d["restaurant_id"]]["city"] == args.city]
    query_all = [d for d in rows if args.query.casefold() in d["name"].casefold()]
    name = [d for d in city if args.query.casefold() in d["name"].casefold()]
    cuisine = [d for d in name if args.cuisine.casefold() in core.R[d["restaurant_id"]]["cuisine"].casefold()]
    open_rows = [d for d in cuisine if core.R[d["restaurant_id"]]["is_open"]]
    price = [d for d in open_rows if d["price"] <= args.budget]
    diet = [d for d in price if d["veg_type"] in core.DIETS[args.diet] and (args.diet != "jain" or d["jain_friendly"])]
    safe = [d for d in diet if not ({core.normalize_allergen(a) for a in d["allergens"]} & {core.normalize_allergen(a) for a in args.allergen})]
    alternatives = [d for d in rows if core.R[d["restaurant_id"]]["city"] == args.city
                    and args.cuisine.casefold() in core.R[d["restaurant_id"]]["cuisine"].casefold()
                    and core.R[d["restaurant_id"]]["is_open"] and d["price"] <= args.budget
                    and d["veg_type"] in core.DIETS[args.diet]
                    and (args.diet != "jain" or d["jain_friendly"])
                    and not ({core.normalize_allergen(a) for a in d["allergens"]} & {core.normalize_allergen(a) for a in args.allergen})]
    report = {"dataset": {"restaurants": len(core.R), "dishes": len(rows)}, "query": vars(args),
              "counts": {"all_dishes": len(rows), "query_name_any_city": len(query_all), "city_restaurants_dishes": len(city),
                         "city_and_name": len(name), "plus_cuisine": len(cuisine), "plus_open": len(open_rows),
                         "plus_budget": len(price), "plus_diet": len(diet), "plus_allergen_exclusion": len(safe)},
              "safe_alternatives_without_dish_name": len(alternatives),
              "alternative_diet_counts": {kind: sum(d["veg_type"] == kind for d in alternatives) for kind in ("veg", "egg", "nonveg")},
              "alternative_examples": [{"id": d["id"], "name": d["name"], "price": d["price"],
                                        "veg_type": d["veg_type"], "restaurant": core.R[d["restaurant_id"]]["name"]}
                                       for d in sorted(alternatives, key=lambda d: (-d["rating"], d["price"]))[:5]]}
    print(json.dumps(report, indent=2))

if __name__ == "__main__": main()
