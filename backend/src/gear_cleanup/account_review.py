"""Prepare sale decisions for new Fribbels snapshots using the user's grading rules."""

from hashlib import sha256
from html import escape
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4
import webbrowser

from .grading_settings import ROOT, load_settings, validate_settings
from .matching import _identifier, load_export
from .runtime_paths import ASSET_ROOT, FROZEN, PUBLIC
from .targets import build_manifest, is_chaos_item, load_manifest, validate_manifest


# These are the local account policy and dependencies loaded by grade.cjs.
ACCOUNT_RULES_DIR = (ASSET_ROOT / "engine" if PUBLIC else
                     Path(__file__).resolve().parents[4] / "2026-11-19-gear-review-121867d6")
INDEPENDENT_GRADER = ACCOUNT_RULES_DIR.parent / "2026-11-24-independent-gear-review" / "review.cjs"
_INTAKE_SCRIPT = "../2026-11-06/file-intake/import-fribbels.cjs"
_REPORT_SCRIPT = "../gear-review-local/build-current-report.cjs"
_REPORT_CACHE = ROOT / "outputs" / "gear-filter-reviews"
_RICH_REPORT = "에픽세븐_전체세트_영웅별_장비검토.html"
_REPORT_PAGES = ("장비판정.html", _RICH_REPORT, "장비판정_상세표.html")
_REPORT_LINK_NAME = "장비판정_강화추천.html"
_REDIRECT_HEADER = b"<!doctype html>\n<!-- gear_cleanup:current-enhancement-report -->\n"
# An already-running redirect publisher only replaces files with its own header.
_REPORT_LINK_HEADER = b"<!doctype html>\n<!-- gear_cleanup:standalone-enhancement-report-v2 -->\n"
_POLICY_FILES = (
    "grade.cjs",
    "grade-defaults.json",
    "render.cjs",
    _REPORT_SCRIPT,
    "../gear-review-local/current-review-template.html",
    "../gear-review-local/current-review-view.js",
    "../2026-11-18-refresh/hero-roster-latest.json",
    _INTAKE_SCRIPT,
    "../2026-11-18-refresh/decision-engine-20261118.cjs",
    "../2026-11-18-refresh/hero-fit-current.json",
    "../2026-11-06/hero-targets/set-demand-evidence-20261109.json",
    "../2026-11-06/pruning/slot-fairness-20261116.cjs",
    "../2026-11-06/pruning/decisive-policy-audit-20261116.json",
    "../2026-11-06/pruning/mod-gems.json",
)


def _rules_hash(rules_dir):
    digest = sha256()
    for name in _POLICY_FILES:
        digest.update(sha256((rules_dir / name).read_bytes()).digest())
    return digest.hexdigest()


def _run_node(node, script, *arguments):
    result = subprocess.run([node, str(script), *map(str, arguments)], capture_output=True,
                            text=True, encoding="utf-8", errors="replace",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()[-1800:]
        raise ValueError(f"장비 판정 중 {script.name} 실행 실패. {detail}")


def regenerate_independent(gear_path, output_folder):
    if PUBLIC:
        from engine.public_grade import generate
        from .completed_store import REVIEW_DIRECTORY
        output_folder = Path(output_folder)
        settings_file = output_folder / "판정설정.json"
        settings = (json.loads(settings_file.read_text(encoding="utf-8-sig")) if settings_file.is_file() else
                    {"targetHit": 75, "targetCrit": 80, "targetOther": 70, "minUseful": 3,
                     "trialPercent": 25, "allowConcentration": True})
        node = ASSET_ROOT / "runtime" / "node.exe"
        if not FROZEN and not node.is_file() and shutil.which("node"):
            node = Path(shutil.which("node"))
        return generate(Path(gear_path).resolve(strict=True), output_folder, settings,
                        node=node, completed_dir=REVIEW_DIRECTORY)
    node = shutil.which("node")
    if not node:
        raise ValueError("통합 장비판정기를 실행할 Node.js를 찾을 수 없습니다.")
    if not INDEPENDENT_GRADER.is_file():
        raise ValueError(f"통합 장비판정기 파일을 찾을 수 없습니다. {INDEPENDENT_GRADER}")
    settings = output_folder / "판정설정.json"
    arguments = ["--gear", Path(gear_path).resolve(strict=True), "--out-dir", output_folder]
    if settings.is_file():
        arguments.extend(("--settings", settings))
    _run_node(node, INDEPENDENT_GRADER, *arguments)


def _cached_report(folder, source, rules_hash, settings):
    if not all((folder / name).is_file() for name in (*_REPORT_PAGES, "full-targets.json", "gear-review.json")):
        return False
    try:
        plan = load_manifest(folder / "full-targets.json", source)
        review = json.loads((folder / "gear-review.json").read_text(encoding="utf-8"))
        summary, records = review["summary"], review["records"]
        if not isinstance(summary, dict) or not isinstance(records, list) or len(records) != len(source["items"]):
            return False
        if {str(row["id"]) for row in records} != {str(_identifier(item)) for item in source["items"]}:
            return False
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False
    return (plan["provenance"].get("rules_sha256") == rules_hash
            and plan["provenance"].get("grading_settings") == settings
            and summary.get("sourceSha256") == source["sha256"] and summary.get("gradingSettings") == settings
            and summary.get("rulesSha256") == rules_hash)


def _write_enhancement_report(directory, entry):
    """Write a native HTML file, retaining the snapshot's relative asset links."""
    source = (directory / _RICH_REPORT).read_bytes()
    doctype, separator, document = source.partition(b"\n")
    if not separator or doctype.strip().lower() != b"<!doctype html>" or b"<head>" not in document:
        raise ValueError("장비 보고서 HTML 형식을 확인할 수 없습니다.")
    base = escape(directory.resolve().as_uri().rstrip("/") + "/", quote=True)
    head = f'<head><base href="{base}"><meta name="gear-default-view" content="enhance">'
    content = _REPORT_LINK_HEADER + document.replace(b"<head>", head.encode("utf-8"), 1)
    if entry.is_symlink():
        return None
    if entry.exists():
        with entry.open("rb") as existing:
            header = existing.read(max(len(_REDIRECT_HEADER), len(_REPORT_LINK_HEADER)))
            if not header.startswith((_REPORT_LINK_HEADER, _REDIRECT_HEADER)):
                return None
            existing.seek(0)
            if existing.read(len(content) + 1) == content:
                return entry
    temporary = entry.with_name(f".gear-report-{uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as handle:
            handle.write(content)
        os.replace(temporary, entry)
    finally:
        temporary.unlink(missing_ok=True)
    return entry


def open_enhancement_report(directory, show_status, *, gear_path=None):
    """Open this exact preview or loaded result via the OS file association."""
    directory = Path(directory).resolve()
    path = directory / "장비판정.html"
    try:
        if (directory / _RICH_REPORT).is_file():
            active = publish_report_link(gear_path, directory) if gear_path else None
            if active:
                path = active
            else:
                path = directory / _REPORT_LINK_NAME
                if _write_enhancement_report(directory, path) is None:
                    raise ValueError("같은 이름의 사용자 파일이 있습니다.")
    except (OSError, ValueError) as error:
        show_status(f"HTML 열기 실패 · {error} · {path}")
        return
    open_report_file(path, show_status)


def open_report_file(path, show_status, *, independent=False):
    """Open the selected local HTML through the OS file association."""
    path = Path(path).absolute()
    try:
        if independent and (path.suffix.casefold() != ".html" or path.is_symlink()):
            raise ValueError("로컬 HTML 파일을 확인할 수 없습니다.")
        with path.open("rb"):
            pass
        if os.name == "nt":
            os.startfile(str(path))
        elif not webbrowser.open(path.as_uri()):
            raise OSError("기본 브라우저로 파일을 열 수 없습니다.")
    except (OSError, ValueError) as error:
        show_status(f"HTML 열기 실패 · {error} · {path}")


def publish_report_link(gear_path, directory):
    """Publish the active snapshot's enhancement view beside the gear export, if writable."""
    gear, directory = Path(gear_path).resolve(), Path(directory)
    entry = gear.with_name(_REPORT_LINK_NAME)
    try:
        if not (directory / _RICH_REPORT).is_file() or entry.is_symlink():
            return None
        manifest = json.loads((directory / "full-targets.json").read_text(encoding="utf-8-sig"))
        provenance = manifest.get("provenance", {})
        if (manifest["source"]["sha256"] != sha256(gear.read_bytes()).hexdigest()
                or provenance.get("grading_settings") != load_settings()
                or provenance.get("rules_sha256") != _rules_hash(ACCOUNT_RULES_DIR)):
            return None
        return _write_enhancement_report(directory, entry)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def resolve_decision(gear_path, rules_dir, cache_dir):
    """Reuse a pinned decision only for the current account policy and source."""
    source = load_export(gear_path)
    settings = load_settings()
    current = Path(rules_dir).resolve() / "full-targets.json"
    if current.is_file():
        metadata = json.loads(current.read_text(encoding="utf-8-sig"))
        provenance = metadata.get("provenance", {})
        if (metadata.get("source", {}).get("sha256") == source["sha256"]
                and provenance.get("grading_settings") == settings
                and provenance.get("rules_sha256") == _rules_hash(ACCOUNT_RULES_DIR)):
            try:
                validate_manifest(metadata, source)
            except ValueError:
                # An older policy could include manual-only gear. Rebuild from the
                # trusted account rules, never execute the obsolete list.
                pass
            else:
                publish_report_link(gear_path, current.parent)
                return current

    directory = _generate(source, settings, cache_dir)
    publish_report_link(gear_path, directory)
    return directory / "full-targets.json"


def generate_report(gear_path, settings, *, cache_dir=None):
    """Preview one complete local grade without changing the active preferences."""
    return _generate(load_export(gear_path), validate_settings(settings), cache_dir or _REPORT_CACHE)


def _storage_audit(source, records):
    ids = [row["id"] for row in records if row["storage"] and not row.get("chaos") and row["status"] == "정리 추천"]
    # Model manual withdrawal for the report only. Executable targets always use the real export.
    withdrawn = dict(source, items=[dict(item, storage=False) if item.get("storage") else item
                                    for item in source["items"]])
    result = build_manifest(withdrawn, ids, allow_bucket_identity=True)
    ambiguous = [row["id"] for row in result["excluded"] if "ambiguous_with_other_inventory_record" in row["reasons"]]
    return {"sourceSha256": source["sha256"], "candidateCount": len(ids),
            "eligibleCount": result["target_count"], "ambiguousIds": ambiguous}


_REASON_TEXT = {
    "ambiguous_with_other_inventory_record": "화면에서 구별할 수 있는 옵션과 강화 범위가 다른 장비와 겹칩니다.",
    "missing_or_invalid_source_identity": "원본에서 이 장비의 ID와 옵션을 확인할 수 없습니다.",
    "source_contains_unvalidated_records": "원본에 판독할 수 없는 장비가 있어 같은 옵션의 장비가 있는지 확인할 수 없습니다.",
    "bucket_identity_requires_opt_in": "정확한 강화 단계가 없어 게임 화면에서 직접 확인해야 합니다.",
    "locked_in_export": "내보낸 파일에서 잠긴 장비입니다.",
    "equipped_in_export": "내보낸 파일에서 영웅이 착용 중인 장비입니다.",
    "storage_not_current_inventory": "내보낸 파일에서 보관함에 있는 장비입니다.",
    "chaos_manual_only": "이계 장비는 직접 확인해 정리합니다.",
    "source_history_issue": "원본의 장비 이력에 확인이 필요한 항목이 있습니다.",
}


def _record_inventory_selection(report, plan, issues, manual_ids):
    eligible = {row["id"] for row in plan["targets"]}
    excluded = {row["id"]: row["reasons"] for row in plan["excluded"]}
    manual_count = 0
    for row in report["records"]:
        if not row["sellTarget"] or row["storage"]:
            continue
        item_id = str(row["id"])
        if item_id in eligible:
            row["inventorySelection"] = {"eligible": True}
            continue
        codes = list(excluded.get(item_id, ()))
        if not codes:
            if row["id"] in issues:
                codes.append("source_history_issue")
            if item_id in manual_ids:
                codes.append("chaos_manual_only")
            if row["locked"]:
                codes.append("locked_in_export")
            if row["equipped"]:
                codes.append("equipped_in_export")
        if not codes:
            raise ValueError(f"인벤 정리 후보의 자동선택 제외 사유를 찾을 수 없습니다. ID {item_id}")
        row["inventorySelection"] = {"eligible": False, "reasons": codes,
                                     "note": " ".join(_REASON_TEXT.get(code, code) for code in codes)}
        manual_count += 1
    report["summary"]["inventoryAutoSelectable"] = len(eligible)
    report["summary"]["inventoryManualReview"] = manual_count


def _generate(source, settings, cache_dir):
    # The folder picker supplies data only; execute scripts from the installed account rules.
    rules_dir = ACCOUNT_RULES_DIR.resolve()
    rules_hash = _rules_hash(rules_dir)
    fingerprint = source["sha256"]
    source_path = Path(source["path"])
    settings_json = json.dumps(settings, sort_keys=True, separators=(",", ":"))
    # Old bundles can inherit an elevated temporary directory's private Windows ACL.
    profile_digest = sha256(("shared-report-v2:" + rules_hash + settings_json).encode()).hexdigest()
    cache = Path(cache_dir).resolve()
    final = cache / (fingerprint[:24] + "-" + profile_digest[:24])
    if _cached_report(final, source, rules_hash, settings):
        return final
    node = shutil.which("node")
    if node is None:
        raise ValueError("새 gear.txt를 판정하려면 Node.js가 필요합니다.")
    cache.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=cache) as temporary:
        work = Path(temporary) / "report"
        work.mkdir()
        snapshot = work / "source-gear.txt"
        shutil.copyfile(source_path, snapshot)
        if sha256(snapshot.read_bytes()).hexdigest() != fingerprint:
            raise ValueError("불러오는 동안 gear.txt가 변경되었습니다. 다시 불러와 주세요.")
        _run_node(node, rules_dir / _INTAKE_SCRIPT, snapshot, work)
        profile = work / "grading-settings.json"
        profile.write_text(settings_json, encoding="utf-8")
        _run_node(node, rules_dir / "grade.cjs", work, profile)
        intake = json.loads((work / "intake-summary.json").read_text(encoding="utf-8"))
        report = json.loads((work / "gear-review.json").read_text(encoding="utf-8"))
        if (intake["sourceSha256"] != fingerprint or report["summary"]["sourceSha256"] != fingerprint
                or report["summary"].get("gradingSettings") != settings):
            raise ValueError("장비 판정 결과가 요청한 gear.txt 또는 설정과 일치하지 않습니다.")
        issues = {issue["id"] for issue in intake["issues"]}
        manual_ids = {str(_identifier(item)) for item in source["items"] if is_chaos_item(item)}
        decisions = [row for row in report["records"] if row["sellTarget"] is True and row["id"] not in issues
                     and str(row["id"]) not in manual_ids
                     and row["status"] == "정리 추천" and not (row["locked"] or row["equipped"] or row["storage"])]
        plan = build_manifest(source, [r["id"] for r in decisions], allow_bucket_identity=True,
                              provenance={"kind": "current_grading", "rules_sha256": rules_hash,
                                          "source_sha256": fingerprint, "grading_settings": settings,
                                          "report_date": report["summary"]["reportDate"],
                                          "reasons_by_id": {r["id"]: r["reason"] for r in decisions}})
        report["summary"]["rulesSha256"] = rules_hash
        _record_inventory_selection(report, plan, issues, manual_ids)
        report["storageIdentityAudit"] = _storage_audit(source, report["records"])
        (work / "gear-review.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
        (work / "full-targets.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        _run_node(node, rules_dir / _REPORT_SCRIPT, work, final)
        if not all((work / name).is_file() for name in _REPORT_PAGES):
            raise ValueError("장비 판정 HTML을 완성하지 못했습니다.")
        if sha256(source_path.read_bytes()).hexdigest() != fingerprint or _rules_hash(rules_dir) != rules_hash:
            raise ValueError("판정 중 gear.txt 또는 판정 기준이 변경되었습니다. 다시 불러와 주세요.")
        # Windows retains ACLs on rename. Create finished files under the cache's
        # own inherited ACL so a normal browser can read an elevated grader's output.
        published = cache / (".report-" + uuid4().hex)
        published.mkdir()
        try:
            artifacts = (*_REPORT_PAGES, "gear-review.json", "full-targets.json")
            for name in artifacts:
                shutil.copyfile(work / name, published / name)
            try:
                published.rename(final)
            except OSError:
                if not final.is_dir():
                    raise
                if not _cached_report(final, source, rules_hash, settings):
                    for name in artifacts:
                        os.replace(published / name, final / name)
        finally:
            if published.exists():
                shutil.rmtree(published)
    return final
