"""Pure Supply scope rules. Creator and current workflow owner are independent."""
from app.core.config import PLANT_GROUPS, SUPPLY_PR_PREFIXES

PLANT_TO_LOCATION = {code: location for location, codes in PLANT_GROUPS.items() for code in codes}

def classify_supply_pr(pr_number: object, plant_code: object) -> dict:
    pr = str(pr_number or '').strip()
    plant = str(plant_code or '').strip()
    location = PLANT_TO_LOCATION.get(plant)
    is_supply = bool(location and pr.startswith(SUPPLY_PR_PREFIXES))
    return {'is_supply': is_supply, 'location': location if is_supply else None,
            'plant_code': plant, 'pr_prefix': next((p for p in SUPPLY_PR_PREFIXES if pr.startswith(p)), None)}

def creator_value(value: object) -> str:
    """Keep missing creator visible as '-' rather than dropping the PR."""
    clean = str(value or '').strip()
    return clean if clean else '-'
