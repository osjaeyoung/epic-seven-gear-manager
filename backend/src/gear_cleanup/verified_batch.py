"""Recover identified gear IDs for a fresh selection from an empty game selection."""
from dataclasses import dataclass
import json
from pathlib import Path

from .matching import _unique_json_keys


@dataclass(frozen=True)
class VerifiedBatch:
    run_id: str
    keys: tuple[str, ...]


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_json_keys)


def _selected_ids(report):
    if report.get("mode", "select_only") != "select_only" or report.get("sold_keys") != []:
        return ()
    status = report.get("status")
    if status == "error" and (report.get("mode") != "select_only" or "uncertain_keys" not in report):
        return ()
    if status not in ("selection_ready", "stopped", "cancelled", "error") and not (
            status in ("scan_complete", "finished") and report.get("reached_end") is True):
        return ()
    selected = report.get("selected_keys")
    uncertain = report.get("uncertain_keys", [])
    if (not isinstance(selected, list) or not selected
            or not isinstance(uncertain, list)
            or any(not isinstance(key, str) or not key for key in selected + uncertain)
            or len(set(selected)) != len(selected)):
        return ()
    return selected


def _selection_proven(run, selected):
    detail_key = None
    confirmed = []
    with (run / "events.jsonl").open(encoding="utf-8-sig") as stream:
        for line in stream:
            event = json.loads(line, object_pairs_hook=_unique_json_keys)
            kind = event["event"]
            if (kind in ("open_sale", "confirm_sale", "sold_batch")
                    or kind == "action" and event.get("name") in ("open_sale", "confirm_sale")
                    or event.get("sold", 0) != 0):
                return False
            if kind == "detail_verified":
                detail_key = event["key"]
            elif kind == "selected":
                key = event["key"]
                ordinal = event.get("selected")
                if key != detail_key or type(ordinal) is not int or ordinal != len(confirmed) + 1:
                    return False
                confirmed.append(key)
                detail_key = None
    return confirmed == selected


def verified_run(run_dir, plan):
    """Return this run's proven IDs still eligible under the current filtered plan."""
    run = Path(run_dir)
    selection = plan["provenance"].get("inventory_filter")
    if not isinstance(selection, dict) or set(selection) != {"set", "substat"}:
        return None
    try:
        # Result files are smaller than manifests; skip empty, completed or disjoint
        # batches before reading the archived identities and the full event stream.
        report = _read_json(run / "result.json")
        selected = _selected_ids(report)
        if not selected:
            return None
        current = {row["id"]: row["identity_sha256"] for row in plan["targets"]}
        uncertain = set(report.get("uncertain_keys", []))
        eligible = [key for key in selected if current.get(key) and key not in uncertain]
        if not eligible:
            return None
        archived = _read_json(run / "targets.json")
        if (archived["source"]["sha256"] != plan["source"]["sha256"]
                or archived["provenance"].get("inventory_filter") != selection):
            return None
        previous = {row["id"]: row["identity_sha256"] for row in archived["targets"]}
        if len(previous) != len(archived["targets"]) or not all(key in previous for key in selected):
            return None
        keys = tuple(key for key in eligible if previous[key] == current[key])
        if keys and _selection_proven(run, selected):
            return VerifiedBatch(run.name, keys)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def _iter_batches(runs_dir, plan):
    for report in sorted(Path(runs_dir).glob("*/result.json"), reverse=True):
        batch = verified_run(report.parent, plan)
        if batch is not None:
            yield batch


def verified_batches(runs_dir, plan):
    """List independent recoverable runs newest first, without merging IDs."""
    return list(_iter_batches(runs_dir, plan))


def latest_verified_batch(runs_dir, plan):
    batch = next(_iter_batches(runs_dir, plan), None)
    return batch.keys if batch is not None else ()
