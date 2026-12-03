"""Choose in-game filters from the actual inventory before reading equipment cards."""
from itertools import combinations

from .matching import FIXED_MAINS, SETS, SLOTS, STATS


def choose_filters(item, export):
    """Prefer the fewest extra filter picks that leave at most one five-card row.

    An extra filter is a selectable main stat or any of the item's substat
    types. Numeric values and substat order are only relevant to the later
    tooltip verification. Equipped items remain in the estimate.
    """
    slot, item_set = item["gear"], item["set"]
    if slot not in SLOTS or item_set not in SETS:
        raise ValueError("장비 부위 또는 세트를 식별할 수 없습니다.")
    slot_items = [row for row in export["items"] if row.get("gear") == slot
                  and not row.get("storage") and not row.get("inStorage")]
    pool = [row for row in slot_items if row.get("set") == item_set]
    if not pool:
        raise ValueError("현재 GEAR 인벤토리에 해당 부위와 세트가 없습니다.")

    stat_types = {stat["type"] for stat in item["substats"]}
    main_type = item["main"]["type"]
    if not stat_types <= STATS or main_type not in STATS:
        raise ValueError("장비의 능력치 종류를 식별할 수 없습니다.")
    options = [("sub", kind) for kind in sorted(stat_types)]
    if slot not in FIXED_MAINS:
        options.append(("main", main_type))
    hits = {option: set() for option in options}
    for index, row in enumerate(pool):
        known = {("sub", stat.get("type")) for stat in (row.get("substats") or [])}
        known.add(("main", (row.get("main") or {}).get("type")))
        for option in known.intersection(hits):
            hits[option].add(index)
    if options and not set.intersection(*(hits[option] for option in options)):
        raise ValueError("인벤토리에 지정한 실물 옵션 조합이 없습니다.")

    # Fully redundant fields cannot improve any combination. Put selective
    # fields first for useful partial filtering and deterministic tie-breaking.
    options = sorted((option for option in options if len(hits[option]) < len(pool)),
                     key=lambda option: (len(hits[option]), option))
    chosen, count = (), len(pool)
    for length in range(1, len(options) + 1):
        if count <= 5:
            break
        for selection in combinations(options, length):
            remaining = len(set.intersection(*(hits[option] for option in selection)))
            if remaining < count:
                chosen, count = selection, remaining
    return {"slot": slot, "set": item_set,
            "main": next((kind for field, kind in chosen if field == "main"), None),
            "subs": [kind for field, kind in chosen if field == "sub"],
            "slot_candidates": len(slot_items), "set_candidates": len(pool), "candidates": count}


STAT_SHORT = {
    "Attack": "깡공", "Defense": "깡방", "Health": "깡생",
    "AttackPercent": "공%", "DefensePercent": "방%", "HealthPercent": "생%",
    "Speed": "속도", "CriticalHitChancePercent": "치확", "CriticalHitDamagePercent": "치피",
    "EffectivenessPercent": "효적", "EffectResistancePercent": "효저",
}


def describe_filters(plan):
    from .reader import SETS as korean_sets

    set_name = next((ko.removesuffix("의세트") for ko, code in korean_sets.items() if code == plan["set"]), plan["set"])
    parts = [set_name + " 세트"]
    if plan["main"]:
        parts.append("주 " + STAT_SHORT[plan["main"]])
    if plan["subs"]:
        parts.append("부 " + "/".join(STAT_SHORT[kind] for kind in plan["subs"]))
    parts.append(f"예상 {plan['candidates']}개")
    return " · ".join(parts)
