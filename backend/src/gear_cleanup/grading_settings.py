"""Local account grading preferences shared by preview and inventory cleanup."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from .runtime_paths import DATA_ROOT as ROOT, ASSET_ROOT, PUBLIC


DEFAULTS_PATH = (ASSET_ROOT / "grade-defaults.json" if PUBLIC else
                 ROOT.parents[1] / "2026-11-19-gear-review-121867d6" / "grade-defaults.json")
SETTINGS_PATH = ROOT / "config" / "gear-grading.json"
_LIMITS = {
    "targetHit": (0, 150), "targetCrit": (0, 150), "targetOther": (0, 150),
    "keepLeft": (0, 150), "keepRight": (0, 150), "flatHitLimit": (1, 6),
    "trialPercent": (1, 100), "minUseful": (1, 4),
}
_SWITCHES = {"rejectFlatMain", "allowConcentration"}


def validate_settings(settings):
    if not isinstance(settings, dict) or settings.keys() != _LIMITS.keys() | _SWITCHES:
        raise ValueError("판정 기준에서 설정 항목을 확인할 수 없습니다.")
    for field, (low, high) in _LIMITS.items():
        value = settings[field]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{field} 값은 {low}~{high} 사이 정수로 입력하세요.")
    if any(type(settings[key]) is not bool for key in _SWITCHES):
        raise ValueError("깡주옵 정리와 몰빵 허용 항목은 켜기 또는 끄기로 설정하세요.")
    return dict(settings)


def default_settings():
    return validate_settings(json.loads(DEFAULTS_PATH.read_text(encoding="utf-8-sig")))


def load_settings():
    try:
        raw = SETTINGS_PATH.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return default_settings()
    return validate_settings(json.loads(raw))


def save_settings(settings):
    content = json.dumps(validate_settings(settings), ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=SETTINGS_PATH.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        temporary.write_text(content, encoding="utf-8")
        os.replace(temporary, SETTINGS_PATH)
    finally:
        temporary.unlink(missing_ok=True)


def require_active_policy(manifest):
    """Explicit item selections remain usable; graded lists must match today's rules."""
    origin = manifest.get("provenance", {})
    if (origin.get("kind") != "current_grading"
            and not (origin.get("kind") == "review_report" and not origin.get("manual_review"))
            and "grading_settings" not in origin and "rules_sha256" not in origin):
        return
    from .account_review import ACCOUNT_RULES_DIR, _rules_hash
    if (origin.get("grading_settings") != load_settings()
            or origin.get("rules_sha256") != _rules_hash(ACCOUNT_RULES_DIR)):
        raise ValueError("판정 기준이 달라졌습니다. 판정 기준 폴더에서 최신 장비 목록을 불러오세요.")
