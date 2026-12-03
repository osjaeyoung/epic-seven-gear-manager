"""Resolve hero allocation slots to physical items in the selected GEAR export."""
import json
from collections import Counter
from pathlib import Path

from .matching import _identifier, match_observation

SLOT_LABELS = dict(Weapon="무기", Helmet="투구", Armor="갑옷", Necklace="목걸이", Ring="반지", Boots="신발")
MODES = dict(current="현재 장비", low="가공 예상", high="가공 예상", held="보류", open="빈자리", unowned="미보유")


def read_plan(path):
    document = json.loads(Path(path).read_bytes().decode("utf-8-sig"))
    if not isinstance(document, dict) or not isinstance(document.get("builds"), list):
        raise ValueError("영웅별 장비 배분 JSON을 선택하세요.")
    builds = {}
    for build in document["builds"]:
        if not isinstance(build, dict) or not isinstance(build.get("name"), str) or not isinstance(build.get("items"), list):
            raise ValueError("배분표에서 영웅 이름 또는 부위 목록을 읽을 수 없습니다.")
        name = build["name"].strip()
        if not name or name in builds:
            raise ValueError(f"배분표에서 영웅 이름을 구분할 수 없습니다. {name}")
        seen = set()
        for piece in build["items"]:
            if not isinstance(piece, dict) or piece.get("gear") not in SLOT_LABELS or piece["gear"] in seen:
                raise ValueError(f"{name}의 장비 부위가 잘못되었거나 중복됩니다.")
            seen.add(piece["gear"])
        builds[name] = build
    return document.get("sourceSha256"), builds


def _stats(piece):
    return [(s.get("type"), s.get("value")) for s in [piece.get("main") or {}, *piece.get("substats", [])]]


def resolve_slots(export, pieces):
    items = {str(_identifier(item)): item for item in export["items"] if _identifier(item) is not None}
    counts = Counter(str(_identifier(item)) for item in export["items"])
    resolved = []
    for piece in pieces:
        identifier = str(piece.get("id", "")).strip()
        slot = piece["gear"]
        item = items.get(identifier)
        if not item or counts[identifier] != 1:
            resolved.append((slot, None, "GEAR에 실물 ID가 없거나 중복됨"))
        elif item.get("gear") != slot:
            resolved.append((slot, None, "실물 ID의 부위가 다름"))
        elif item.get("storage") or item.get("inStorage"):
            resolved.append((slot, None, "보관함 · 인벤으로 옮긴 뒤 GEAR 갱신"))
        else:
            signature = dict(item, slot=slot, rarity=item.get("rank"), complete=True, errors=[])
            match = match_observation(signature, export)
            if match["status"] != "unique":
                message = "같은 옵션의 장비가 여러 개 · 수동 장착" if match["status"] == "ambiguous" else "GEAR에서 현재 옵션 확인 불가"
                resolved.append((slot, None, message))
                continue
            adjustment = piece.get("adjust") or {}
            changes = []
            if adjustment.get("reforge") and item.get("level") != piece.get("level"):
                changes.append("재련")
            if adjustment.get("new") and _stats(item) != _stats(piece):
                changes.append("변환")
            resolved.append((slot, item, ("현재 실물 장착 · " + "·".join(changes) + " 별도") if changes else "현재 실물 장착"))
    return resolved
