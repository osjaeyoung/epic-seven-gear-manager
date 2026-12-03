"""Narrow an existing equipment decision to the user's inventory filters."""

from .matching import SETS, STATS
from .targets import validate_manifest


def _set_targets(plan, targets):
    ids = [item["id"] for item in targets]
    plan.update(targets=targets, target_count=len(ids), requested_ids=ids, requested_count=len(ids),
                excluded=[])
    if "reasons_by_id" in plan["provenance"]:
        reasons = plan["provenance"]["reasons_by_id"]
        plan["provenance"]["reasons_by_id"] = {key: reasons[key] for key in ids if key in reasons}


def restrict_to_verified(plan, keys):
    """Narrow this freshly loaded, validated plan to the previous verified IDs in order."""
    targets = {item["id"]: item for item in plan["targets"]}
    _set_targets(plan, [targets[key] for key in dict.fromkeys(keys) if key in targets])
    plan["provenance"]["previous_verified_only"] = True


def hide_max_enhanced(plan):
    """Keep only targets whose validated enhancement interval is below +15."""
    eligible = [row for row in plan["targets"] if row["enhance_range"][1] < 15]
    if len(eligible) != len(plan["targets"]):
        _set_targets(plan, eligible)
    plan["provenance"]["hide_max_enhanced"] = True


def filter_manifest(export, plan, set_key=None, substat=None, *, removed_ids=()):
    """Return a standard target manifest for one set and one included substat.

    A None filter matches every value. Keep the complete export for identity
    validation, including protected items, keepers and reported removals.
    """
    if set_key is not None and (not isinstance(set_key, str) or set_key not in SETS):
        raise ValueError("알 수 없는 장비 세트입니다.")
    if substat is not None and (not isinstance(substat, str) or substat not in STATS):
        raise ValueError("알 수 없는 보조 능력치입니다.")
    if not isinstance(removed_ids, (list, tuple, set, frozenset)):
        raise ValueError("정리 완료 ID 목록을 읽을 수 없습니다.")
    if any(type(key) not in (str, int) or not str(key).strip() for key in removed_ids):
        raise ValueError("정리 완료 목록에 잘못된 ID가 있습니다.")
    removed = {str(key) for key in removed_ids}

    result = validate_manifest(plan, export, allow_archived=True)
    eligible = [item for item in result["targets"]
                if item["id"] not in removed
                and (set_key is None or item["set"] == set_key)
                and (substat is None or any(stat["type"] == substat for stat in item["substats"]))]
    _set_targets(result, eligible)
    provenance = result["provenance"]
    provenance["inventory_filter"] = {"set": set_key, "substat": substat}
    return result
