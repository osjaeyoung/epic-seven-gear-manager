"""Exact, read-only identity matching against an offline Fribbels export.

A unique result identifies one record in that particular file, not an item in
the current game inventory. It is never a sale, keep, or execution decision.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from typing import Any


SLOTS = frozenset({"Weapon", "Armor", "Helmet", "Necklace", "Ring", "Boots"})
SETS = frozenset({
    "AttackSet", "HealthSet", "DefenseSet", "SpeedSet", "CriticalSet",
    "HitSet", "DestructionSet", "LifestealSet", "CounterSet", "ResistSet",
    "UnitySet", "RageSet", "ImmunitySet", "RevengeSet", "InjurySet",
    "PenetrationSet", "ProtectionSet", "TorrentSet", "FervorSet",
    "PursuitSet", "ReversalSet", "RiposteSet", "WarfareSet", "WeakeningSet",
})
STATS = frozenset({
    "Attack", "AttackPercent", "Defense", "DefensePercent", "Health",
    "HealthPercent", "Speed", "CriticalHitChancePercent",
    "CriticalHitDamagePercent", "EffectivenessPercent",
    "EffectResistancePercent",
})
INITIAL_SUBSTATS = {"Normal": 0, "Good": 1, "Rare": 2, "Heroic": 3, "Epic": 4}
FIXED_MAINS = {"Weapon": "Attack", "Armor": "Defense", "Helmet": "Health"}
# This source's converted fields retain three-step enhancement buckets and
# +15 main-stat maxima. They cannot prove an exact current identity below +15.
LOSSY_SOURCE_FIELDS = frozenset({"mainStatBaseValue", "mainStatValue", "mainStatId", "op"})


def _unique_json_keys(pairs: list[tuple[str, Any]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def load_export(path: str | Path) -> dict:
    """Read an existing JSON export without modifying it or inferring freshness.

    The SHA-256 covers the original bytes, including formatting. ``mtime`` is
    the file modification time in UTC, not the time inventory was captured.
    Unsupported roots and concurrent file changes raise ``ValueError``.
    """
    source_path = Path(path).expanduser().resolve(strict=True)
    before = source_path.stat()
    content = source_path.read_bytes()
    after = source_path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("Export changed while it was being read")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("이 파일을 UTF-8로 읽을 수 없습니다. Fribbels에서 새로 내보낸 장비 파일을 선택하세요.") from exc
    try:
        document = json.loads(text, object_pairs_hook=_unique_json_keys)
    except json.JSONDecodeError as exc:
        line = text.strip()
        if line.startswith("데이터 내보내기 ") and "\n" not in line and "\r" not in line:
            raise ValueError(
                "이 파일에는 ‘데이터 내보내기’ 경로 한 줄만 있습니다. "
                "Fribbels에서 장비 데이터를 새 파일로 내보낸 뒤 그 파일을 선택하세요."
            ) from exc
        raise ValueError(
            f"장비 파일의 JSON 형식을 읽을 수 없습니다({exc.lineno}행 {exc.colno}열). "
            "Fribbels에서 새로 내보낸 장비 파일을 선택하세요."
        ) from exc
    if not isinstance(document, dict) or not isinstance(document.get("items"), list):
        raise ValueError("Expected a Fribbels export object with an items array")
    if any(not isinstance(item, dict) for item in document["items"]):
        raise ValueError("Every export item must be an object")
    return {
        "sha256": sha256(content).hexdigest(),
        "path": str(source_path),
        "mtime": datetime.fromtimestamp(after.st_mtime, timezone.utc).isoformat(),
        "item_count": len(document["items"]),
        "items": document["items"],
    }


def _positive_integer(value: Any) -> bool:
    # bool, strings, and floats must not silently compare equal to an OCR int.
    return type(value) is int and value > 0


def _stat_identity(value: Any) -> tuple | None:
    if not isinstance(value, dict):
        return None
    stat_type, stat_value = value.get("type"), value.get("value")
    if not isinstance(stat_type, str) or stat_type not in STATS or not _positive_integer(stat_value):
        return None
    return stat_type, stat_value


def _identity(record: Any, *, observation: bool) -> tuple[tuple | None, list[str]]:
    """Validate completeness independently of a caller's ``complete`` flag."""
    if not isinstance(record, dict):
        return None, ["identity_not_an_object"]
    errors = []
    if observation:
        if record.get("complete") is not True:
            errors.append("observation_not_complete")
        if not isinstance(record.get("errors"), list) or record["errors"]:
            errors.append("observation_errors_present_or_missing")
    slot = record.get("slot" if observation else "gear")
    rarity = record.get("rarity" if observation else "rank")
    item_set, level, enhance = record.get("set"), record.get("level"), record.get("enhance")
    if not isinstance(slot, str) or slot not in SLOTS:
        errors.append("invalid_or_missing_slot")
    if not isinstance(rarity, str) or rarity not in INITIAL_SUBSTATS:
        errors.append("invalid_or_missing_rarity")
    if not isinstance(item_set, str) or item_set not in SETS:
        errors.append("invalid_or_missing_set")
    if not _positive_integer(level):
        errors.append("invalid_or_missing_level")
    if type(enhance) is not int or not 0 <= enhance <= 15:
        errors.append("invalid_or_missing_enhance")
    main = _stat_identity(record.get("main"))
    if main is None:
        errors.append("invalid_or_missing_main")
    elif isinstance(slot, str) and slot in FIXED_MAINS and main[0] != FIXED_MAINS[slot]:
        errors.append("main_type_incompatible_with_slot")
    subs = record.get("substats")
    sub_identities = []
    if not isinstance(subs, list):
        errors.append("invalid_or_missing_substats")
    else:
        for sub in subs:
            identity = _stat_identity(sub)
            if identity is None:
                errors.append("invalid_substat")
            else:
                sub_identities.append(identity)
        if isinstance(rarity, str) and rarity in INITIAL_SUBSTATS and type(enhance) is int and 0 <= enhance <= 15:
            expected_count = max(INITIAL_SUBSTATS[rarity], min(4, enhance // 3))
            if len(subs) != expected_count:
                errors.append("incomplete_or_excess_substat_count")
        if len({stat[0] for stat in sub_identities}) != len(sub_identities):
            errors.append("duplicate_substat_type")
        if main and any(stat[0] == main[0] for stat in sub_identities):
            errors.append("main_repeated_as_substat")
    if errors:
        return None, errors
    return (slot, item_set, level, enhance, rarity, main, tuple(sorted(sub_identities))), []


def _identifier(item: dict) -> str | int | None:
    for key in ("ingameId", "id"):
        value = item.get(key)
        if type(value) is int and value > 0:
            return value
        if isinstance(value, str) and value.strip() and value.lower() not in {"undefined", "null", "none"}:
            return value
    return None


def match_observation(observation: dict, export: dict) -> dict:
    """Return exact snapshot candidates; missing or uncertain input fails closed.

    No nearest-neighbour matching, rounding, stat-type substitution, enhancement
    reconstruction, or freshness inference occurs. Substat order is irrelevant.
    Raw converted entries below +15 are excluded because their enhancement and
    main values may be lossy. Duplicate signatures (even repeated IDs) remain
    ambiguous. A unique ID occurring elsewhere in the export is also ambiguous.
    """
    if not isinstance(export, dict) or not isinstance(export.get("items"), list):
        raise ValueError("Export must contain an items array")
    source = {key: export.get(key) for key in ("path", "sha256", "mtime", "item_count")}
    source["freshness"] = "not_verified"
    identity, errors = _identity(observation, observation=True)
    result = {
        "status": "incomplete" if errors else "unmatched",
        "candidate_ids": [],
        "candidate_count": 0,
        "source": source,
        "errors": errors,
        "excluded_export_items": {
            "invalid_identity": 0,
            "lossy_enhancement_or_main": 0,
            "missing_identifier": 0,
        },
    }
    if errors:
        return result
    matches = []
    identifiers = Counter()
    for item in export["items"]:
        if not isinstance(item, dict):
            result["excluded_export_items"]["invalid_identity"] += 1
            continue
        item_id = _identifier(item)
        if item_id is not None:
            identifiers[str(item_id)] += 1
        item_identity, item_errors = _identity(item, observation=False)
        if item_errors:
            result["excluded_export_items"]["invalid_identity"] += 1
            continue
        if item["enhance"] < 15 and LOSSY_SOURCE_FIELDS.intersection(item):
            result["excluded_export_items"]["lossy_enhancement_or_main"] += 1
            continue
        if item_id is None:
            result["excluded_export_items"]["missing_identifier"] += 1
        if item_identity == identity:
            # Retain unknown IDs here so they cannot hide a duplicate signature.
            matches.append(item_id)
    result["candidate_ids"] = [item_id for item_id in matches if item_id is not None]
    result["candidate_count"] = len(matches)
    if len(matches) > 1 or (matches and matches[0] is not None and identifiers[str(matches[0])] > 1):
        result["status"] = "ambiguous"
    elif len(matches) == 1 and matches[0] is not None:
        result["status"] = "unique"
    elif matches:
        result["errors"].append("matching_record_has_no_identifier")
    return result
