"""File-backed sale targets; no inventory grading or game input.

The scanner's ``enhance`` is sometimes a three-level bucket and ``main`` is
the +15 maximum. Bucket identity is an explicit opt-in, not an exact-current
main-stat claim. All other visible identity fields must match exactly, and
uniqueness is checked against the ENTIRE source inventory, including keepers.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re

from .matching import (
    _identity, _identifier, _unique_json_keys, FIXED_MAINS, INITIAL_SUBSTATS,
    LOSSY_SOURCE_FIELDS, SETS, SLOTS, STATS,
)


SCHEMA_VERSION = 1
RAW_TYPES = {
    "att": "Attack", "att_rate": "AttackPercent", "def": "Defense",
    "def_rate": "DefensePercent", "max_hp": "Health",
    "max_hp_rate": "HealthPercent", "speed": "Speed",
    "cri": "CriticalHitChancePercent", "cri_dmg": "CriticalHitDamagePercent",
    "acc": "EffectivenessPercent", "res": "EffectResistancePercent",
}
DISCARD_STATUSES = frozenset({"discard", "sell", "정리", "정리 추천", "판매"})


def _json_hash(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":")).encode("utf-8")).hexdigest()


def _present(value):
    return value is not None and value is not False and str(value).strip().lower() not in {
        "", "0", "false", "none", "null", "undefined"}


def is_chaos_item(item):
    """Fribbels retains the chaos token in the equipment or main-stat code, including reforges."""
    return any(isinstance(value, str) and "chaos" in value.casefold().split("_")
               for value in (item.get("code"), item.get("mainStatId")))


def _protection(item):
    reasons = []
    if any(_present(item.get(key)) for key in ("l", "locked", "lockedInScanner")):
        reasons.append("locked_in_export")
    if any(_present(item.get(key)) for key in ("p", "ingameEquippedId", "equippedById", "equippedId", "equipped")):
        reasons.append("equipped_in_export")
    if _present(item.get("storage")):
        reasons.append("storage_not_current_inventory")
    if is_chaos_item(item):
        reasons.append("chaos_manual_only")
    return reasons


def _scaled_raw(value, stat_type):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("invalid_raw_main_value")
    number = Decimal(str(value)) * (100 if stat_type.endswith("Percent") else 1)
    if not number.is_finite():
        raise ValueError("invalid_raw_main_value")
    nearest = number.to_integral_value()
    # Source JSON may serialize 0.7 as 0.7000000000000001. This tolerance is
    # for raw float representation only, never for OCR text or stat matching.
    if abs(number - nearest) > Decimal("0.0000001") or number <= 0:
        raise ValueError("invalid_raw_main_value")
    return int(nearest)


def describe_item(item):
    """Return validated identity constraints without pretending lost values exist."""
    identity, errors = _identity(item, observation=False)
    if errors:
        raise ValueError(";".join(errors))
    item_id = _identifier(item)
    if item_id is None:
        raise ValueError("missing_item_id")
    slot, item_set, level, enhance, rarity, main, subs = identity
    lo = hi = enhance
    main_lo = main_hi = main[1]
    precision = "exact"
    raw = bool(LOSSY_SOURCE_FIELDS.intersection(item))
    if raw and enhance < 15:
        if enhance not in (0, 3, 6, 9, 12):
            raise ValueError("invalid_scanner_enhancement_bucket")
        if RAW_TYPES.get(item.get("mainStatType")) != main[0]:
            raise ValueError("raw_main_type_mismatch")
        base = _scaled_raw(item.get("mainStatBaseValue"), main[0])
        maximum = _scaled_raw(item.get("mainStatValue"), main[0])
        op = item.get("op")
        if not isinstance(op, list) or not op or len(op[0]) < 2:
            raise ValueError("raw_main_operation_missing")
        if RAW_TYPES.get(op[0][0]) != main[0] or _scaled_raw(op[0][1], main[0]) != base:
            raise ValueError("raw_main_operation_mismatch")
        if maximum != main[1] or base > maximum:
            raise ValueError("raw_main_bounds_mismatch")
        # e is EXP, not the enhancement level. Only explicit zero proves +0.
        exp = item.get("e")
        if exp is not None and (type(exp) is not int or exp < 0):
            raise ValueError("invalid_enhancement_exp")
        if exp == 0:
            if enhance != 0:
                raise ValueError("zero_exp_nonzero_bucket")
            main_lo = main_hi = base
        else:
            hi = enhance + 2
            main_lo, main_hi = base, maximum
            precision = "bucket"
    return {
        "id": str(item_id), "slot": slot, "set": item_set, "level": level,
        "rarity": rarity, "main_type": main[0],
        "main_value_range": [main_lo, main_hi], "enhance_range": [lo, hi],
        "enhancement_precision": precision,
        "substats": [{"type": kind, "value": value} for kind, value in subs],
        "protection": _protection(item),
    }


def _invariant(item):
    return (item["slot"], item["set"], item["level"], item["rarity"], item["main_type"],
            tuple(sorted((s["type"], s["value"]) for s in item["substats"])))


def _ranges_overlap(a, b):
    return max(a[0], b[0]) <= min(a[1], b[1])


def _known_categories(record):
    """Only independent, recognized visible categories can rule out a collision.

    Invalid numeric stats, substats and scanner enhancement buckets provide no
    evidence here. Missing categories are wildcards, including an empty mask.
    """
    if not isinstance(record, dict):
        return {}
    known = {}
    for source_key, key, allowed in (("gear", "slot", SLOTS), ("set", "set", SETS),
                                     ("rank", "rarity", INITIAL_SUBSTATS)):
        value = record.get(source_key)
        if isinstance(value, str) and value in allowed:
            known[key] = value
    main = record.get("main")
    main_type = main.get("type") if isinstance(main, dict) else None
    if isinstance(main_type, str) and main_type in STATS:
        if "mainStatType" in record and RAW_TYPES.get(str(record["mainStatType"])) != main_type:
            return known
        if known.get("slot") in FIXED_MAINS and FIXED_MAINS[known["slot"]] != main_type:
            known.pop("slot")
        else:
            known["main_type"] = main_type
    return known


def _catalog(export):
    if not isinstance(export, dict) or not isinstance(export.get("items"), list):
        raise ValueError("invalid_export")
    if not isinstance(export.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", export["sha256"]):
        raise ValueError("source_sha256_required")
    catalog, invalid = [], []
    ids = Counter(str(_identifier(x)) for x in export["items"] if isinstance(x, dict))
    for item in export["items"]:
        try:
            described = describe_item(item)
            if ids[described["id"]] != 1:
                described["protection"].append("duplicate_source_id")
            catalog.append(described)
        except (ValueError, TypeError, KeyError) as exc:
            item_id = _identifier(item) if isinstance(item, dict) else None
            invalid.append({"id": str(item_id) if item_id is not None else None,
                            "reason": str(exc), "known_categories": _known_categories(item)})
    return catalog, invalid


def build_manifest(export, target_ids, *, allow_bucket_identity=False, provenance=None):
    """Build explicit targets, never decide which gear should be discarded.

    ``target_ids`` is supplied by a user-selected decision list. Freshness is
    not inferred from a file's mtime. The source hash pins the decision input.
    """
    if type(allow_bucket_identity) is not bool:
        raise ValueError("allow_bucket_identity_must_be_boolean")
    if not isinstance(target_ids, (list, tuple)):
        raise ValueError("target_ids_must_be_an_explicit_list")
    if any(isinstance(x, bool) or not isinstance(x, (int, str)) or not str(x).strip() for x in target_ids):
        raise ValueError("invalid_target_id")
    ids = [str(x) for x in target_ids]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate_requested_id")
    catalog, invalid = _catalog(export)
    by_id, by_options = defaultdict(list), defaultdict(list)
    # Keepers, storage and excluded records also participate in collision checks.
    # A scanner's current main value cannot reliably distinguish otherwise identical gear.
    for row in catalog:
        by_id[row["id"]].append(row)
        by_options[_invariant(row)].append(row)
    requested = set(ids)
    targets, excluded = [], []
    for target_id in ids:
        candidates = by_id[target_id]
        if len(candidates) != 1:
            excluded.append({"id": target_id, "reasons": ["missing_or_invalid_source_identity"]})
            continue
        item = candidates[0]
        reasons = item["protection"].copy()
        if any(all(item[key] == value for key, value in row["known_categories"].items())
               for row in invalid):
            # A malformed keeper still blocks every target it could be mistaken for.
            reasons.append("source_contains_unvalidated_records")
        if item["enhancement_precision"] == "bucket" and not allow_bucket_identity:
            reasons.append("bucket_identity_requires_opt_in")
        if any(other is not item and _ranges_overlap(item["enhance_range"], other["enhance_range"])
               for other in by_options[_invariant(item)]):
            reasons.append("ambiguous_with_other_inventory_record")
        if reasons:
            excluded.append({"id": target_id, "reasons": reasons})
            continue
        target = deepcopy(item)
        target["identity_sha256"] = _json_hash(item)
        targets.append(target)
    if provenance is not None and not isinstance(provenance, dict):
        raise ValueError("provenance_must_be_an_object")
    origin = deepcopy(provenance or {"kind": "explicit_ids"})
    return {
        "schema_version": SCHEMA_VERSION, "kind": "gear_cleanup_targets",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source": {k: export.get(k) for k in ("sha256", "path", "mtime", "item_count")},
        "provenance": origin, "archived_preview": origin.get("archived_preview", False),
        "policy": {"allow_bucket_identity": allow_bucket_identity, "action": "sell",
                   "batch_size": 20},
        "requested_ids": ids, "requested_count": len(requested),
        "targets": targets, "target_count": len(targets), "excluded": excluded,
        "invalid_source_records": invalid,
        "limitations": ["Current-game lock/equipment state must also be checked by the executor.",
                        "A source hash proves file consistency, not current inventory freshness.",
                        "Bucket identity matches exact substats and enhancement interval; current main value is only bounded by raw base and +15 maximum."],
    }


def manifest_from_review(export, review_path, *, allow_bucket_identity=False):
    """Import only explicit discard statuses; existing reports stay previews."""
    path = Path(review_path).resolve(strict=True)
    content = path.read_bytes()
    report = json.loads(content.decode("utf-8-sig"), object_pairs_hook=_unique_json_keys)
    if report.get("summary", {}).get("sourceSha256") != export["sha256"]:
        raise ValueError("review_source_sha256_mismatch")
    records = report.get("records")
    if not isinstance(records, list):
        raise ValueError("review_records_missing")
    ids = [r["id"] for r in records if r.get("status") in DISCARD_STATUSES]
    return build_manifest(export, ids, allow_bucket_identity=allow_bucket_identity, provenance={
        "kind": "review_report", "path": str(path), "sha256": sha256(content).hexdigest(),
        "report_date": report.get("summary", {}).get("reportDate"),
        "archived_preview": True,
        "note": "Imported existing judgments without reclassification; select an explicit current target manifest before execution.",
    })


def validate_manifest(manifest, export, *, allow_archived=False):
    """Validate every target against the pinned full source, not just its ID."""
    if manifest.get("schema_version") != SCHEMA_VERSION or manifest.get("kind") != "gear_cleanup_targets":
        raise ValueError("unsupported_manifest")
    if manifest.get("source", {}).get("sha256") != export.get("sha256"):
        raise ValueError("manifest_source_sha256_mismatch")
    if (manifest.get("archived_preview") is not False or
            manifest.get("provenance", {}).get("archived_preview") is True) and not allow_archived:
        raise ValueError("archived_review_preview_cannot_execute")
    policy = manifest.get("policy", {})
    if policy.get("action") != "sell" or policy.get("batch_size") != 20:
        raise ValueError("unsupported_manifest_policy")
    rebuilt = build_manifest(export, manifest.get("requested_ids"),
                             allow_bucket_identity=policy.get("allow_bucket_identity"),
                             provenance=manifest.get("provenance"))
    if manifest.get("targets") != rebuilt["targets"] or manifest.get("excluded") != rebuilt["excluded"]:
        raise ValueError("manifest_identity_or_exclusion_tampered")
    if manifest.get("target_count") != len(rebuilt["targets"]):
        raise ValueError("manifest_target_count_mismatch")
    return deepcopy(manifest)


def load_manifest(path, export, *, allow_archived=False):
    manifest = json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_json_keys)
    return validate_manifest(manifest, export, allow_archived=allow_archived)


class TargetIndex:
    """Exact invariant matching against all records, then target membership."""

    def __init__(self, export, manifest, *, allow_archived=False):
        self.manifest = validate_manifest(manifest, export, allow_archived=allow_archived)
        self.catalog, self.invalid = _catalog(export)
        self.targets = {row["id"]: row for row in self.manifest["targets"]}
        self.records_by_id = {str(_identifier(row)): deepcopy(row) for row in export["items"]
                              if isinstance(row, dict) and str(_identifier(row)) in self.targets}

    def match_detail(self, observation):
        identity, errors = _identity(observation, observation=True)
        result = {"status": "incomplete", "target_id": None, "candidate_ids": [],
                  "errors": errors, "enhancement_precision": None}
        if errors:
            return result
        if observation.get("lock_state") in ("locked", True) or observation.get("equipped_state") in ("equipped", True):
            result["status"] = "protected"
            return result
        slot, item_set, level, enhance, rarity, main, subs = identity
        invariant = (slot, item_set, level, rarity, main[0], subs)
        candidates = [x for x in self.catalog if _invariant(x) == invariant
                      and x["enhance_range"][0] <= enhance <= x["enhance_range"][1]]
        result["candidate_ids"] = [x["id"] for x in candidates]
        if len(candidates) > 1:
            result["status"] = "ambiguous"
        elif not candidates:
            result["status"] = "unmatched"
        else:
            candidate = candidates[0]
            base, maximum = candidate["main_value_range"]
            evidence = observation.get("evidence")
            reading = evidence.get("enhance") if isinstance(evidence, dict) else None
            unbadged = isinstance(reading, dict) and reading.get("source") == "unbadged_zero"
            # The zero badge is visually absent. Require the observed main stat to
            # corroborate +0 before accepting an export that may also cover +1/+2.
            if unbadged and (enhance != 0 or main[1] != base):
                result["status"] = "unmatched"
                result["errors"] = ["unbadged_zero_main_differs_from_base"]
            elif not base <= main[1] <= maximum:
                result["status"] = "unmatched"
                result["errors"] = ["main_value_outside_source_bounds"]
            elif candidate["protection"]:
                result["status"] = "protected"
            elif candidate["id"] not in self.targets:
                result["status"] = "not_target"
            else:
                result.update(status="unique", target_id=candidate["id"],
                              enhancement_precision=candidate["enhancement_precision"],
                              observed_enhance=enhance, observed_main=deepcopy(observation["main"]))
        return result

    def prefilter(self, features):
        """Cheap candidate IDs only. Partial numeric readings never authorize sale.

        Supported keys: slot, set, rarity, level, enhance, main_type,
        main_value, substat_values (the complete four/three values, any order).
        Missing values impose no restriction. Caller must use match_detail.
        """
        candidates = list(self.targets.values())
        for key in ("slot", "set", "rarity", "level", "main_type"):
            if features.get(key) is not None:
                candidates = [x for x in candidates if x[key] == features[key]]
        if type(features.get("enhance")) is int:
            candidates = [x for x in candidates if x["enhance_range"][0] <= features["enhance"] <= x["enhance_range"][1]]
        if type(features.get("main_value")) is int:
            candidates = [x for x in candidates if x["main_value_range"][0] <= features["main_value"] <= x["main_value_range"][1]]
        if features.get("substat_values") is not None:
            values = features["substat_values"]
            if not isinstance(values, list) or any(type(x) is not int for x in values):
                return []
            candidates = [x for x in candidates if sorted(values) == sorted(s["value"] for s in x["substats"])]
        return [x["id"] for x in candidates]
