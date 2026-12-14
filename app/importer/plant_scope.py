"""Plant scope and Supply PR business rules. Creator is never a vertical key."""
from app.core.config import PLANT_GROUPS, SUPPLY_PR_PREFIXES, MISSING_CREATOR_VALUE

PLANT_TO_LOCATION = {code: location for location, codes in PLANT_GROUPS.items() for code in codes}

def normalize_plant(value: object) -> str:
    text = str(value or "").strip()
    return text[:-2] if text.endswith(".0") else text

def location_for_plant(value: object) -> str | None:
    return PLANT_TO_LOCATION.get(normalize_plant(value))

def is_in_scope_plant(value: object) -> bool:
    return normalize_plant(value) in PLANT_TO_LOCATION

def is_supply_pr(value: object) -> bool:
    pr = str(value or "").strip()
    return pr.startswith(SUPPLY_PR_PREFIXES)

def creator_display(value: object) -> str:
    """Preserve Ariba's dash marker; never infer a replacement creator."""
    text = str(value or "").strip()
    return text if text else MISSING_CREATOR_VALUE
