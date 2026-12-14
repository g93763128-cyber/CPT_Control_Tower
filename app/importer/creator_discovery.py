"""Discover Supply PR creators without coupling them to plants/departments."""
from app.services.supply_rules import classify_supply_pr, creator_value

def discover_creators(rows, pr_key='pr_number', plant_key='plant', creator_key='pr_creator_name') -> list[str]:
    names = {}
    for row in rows:
        if not classify_supply_pr(row.get(pr_key), row.get(plant_key))['is_supply']:
            continue
        name = creator_value(row.get(creator_key))
        names.setdefault(name.casefold(), name)
    return sorted(names.values(), key=str.casefold)
