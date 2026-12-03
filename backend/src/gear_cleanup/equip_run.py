"""Preview and apply exact Fribbels items in the selected hero's gear screen."""
from __future__ import annotations

from collections import Counter
import time

from .matching import SLOTS, _identifier, _identity, match_observation


SLOT_NAMES = {
    "Weapon": "무기", "Helmet": "투구", "Armor": "갑옷",
    "Necklace": "목걸이", "Ring": "반지", "Boots": "신발",
}


class EquipStop(Exception):
    """A screen transition or input could not be verified."""


class LiveEquipPort:
    def __init__(self):
        from .equip_detail import EquipTooltipReader
        from .equip_vision import EquipmentScreenReader
        from .live_port import connect_stove

        self.screen = EquipmentScreenReader()
        self.tooltip = EquipTooltipReader(self.screen.detail_reader)
        self.device = connect_stove()

    def capture(self):
        import cv2

        frame = self.device.capture_backend.capture()
        if frame is None or frame.shape[:2] != (720, 1280):
            raise EquipStop("1280×720 게임 화면을 읽을 수 없습니다.")
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        state = self.screen.read(rgb)
        return {**state, "_frame": rgb}

    def detail(self, view, slot):
        return self.tooltip.read(view["_frame"], expected_slot=slot)

    def click(self, point):
        backend = self.device.input_backend
        if not backend.click(*point, delay=.28):
            reason = getattr(backend, "last_click_error", "") or "창 연결을 확인하세요."
            raise EquipStop(f"게임 창에 클릭을 전달할 수 없습니다 · {reason}")

    def scroll(self, down):
        self.wheel_at((985, 485), down)

    def wheel_at(self, point, down):
        if not self.device.input_backend.wheel_one(*point, down=down, delay=.38):
            raise EquipStop("장비 목록을 스크롤할 수 없습니다.")

    def configure_filters(self, hero, slot, plan, cancelled):
        from .equip_filters_ui import apply_equip_filters
        apply_equip_filters(self, hero, slot, item_set=plan["set"], main=plan["main"],
                            substats=plan["subs"], cancelled=cancelled)

    def filter_values(self, view):
        from .equip_filters_ui import read_equip_filters
        return read_equip_filters(view["_frame"])

    def settle_change(self):
        # Input can return just before the change animation or a confirmation.
        import time
        time.sleep(.45)

    def close(self):
        self.device.close()


def _hero(name):
    return "".join((name or "").split())


def _clean(view):
    return (view.get("state") == "ready" and view.get("change_active") is False
            and view.get("dirty_slots") is not None and not view["dirty_slots"])


def _one_change(view, slot):
    return (view.get("state") == "preview" and view.get("change_active") is True
            and set(view.get("dirty_slots") or ()) == {slot})


def _visible_card(view, point):
    # Shine/portraits animate and a settling row can move 1–2 pixels. The
    # card position only opens a preview; identity is proven by its tooltip.
    matches = [tuple(card["center"]) for card in view.get("cards", ())
               if abs(card["center"][0]-point[0]) <= 2 and abs(card["center"][1]-point[1]) <= 4]
    return matches[0] if len(matches) == 1 else None


def _previously_read(previous, following):
    """Skip the overlapping rows only when the visible card sequence aligns uniquely."""
    old = [card.get("key") for card in previous.get("cards", ())]
    new = [card.get("key") for card in following.get("cards", ())]
    offsets = []
    for start in range(1, len(old)):
        shared = min(len(old) - start, len(new))
        if (shared >= 5 and all(new[:shared]) and len(set(new[:shared])) >= 3
                and old[start:start+shared] == new[:shared]):
            offsets.append(shared)
    return offsets[0] if len(offsets) == 1 else 0


class _EquipSession:
    def __init__(self, hero, port, log, cancelled, export, auto_filters=True):
        from .equip_vision import CHANGE_CENTER, CURRENT_SLOT_CENTERS, RESET_CENTER, SLOT_CENTERS

        self.hero = hero
        self.port = port
        self.log = log
        self.cancelled = cancelled
        self.export = export
        self.auto_filters = auto_filters
        self.tabs, self.current = SLOT_CENTERS, CURRENT_SLOT_CENTERS
        self.reset, self.change = RESET_CENTER, CHANGE_CENTER
        self.submitted = False
        self.coverage_verified = True
        self.skipped_center = False
        self.staging_slot = None

    def check_cancel(self):
        if self.cancelled():
            raise EquipStop("사용자가 중지했습니다.")

    def snap(self, slot=None):
        for attempt in range(3):
            self.check_cancel()
            view = self.port.capture()
            if view.get("state") in ("ready", "preview") and _hero(view.get("hero")):
                break
            if view.get("state") not in ("ready", "preview", "unknown"):
                raise EquipStop(f"게임 메뉴가 열려 있습니다 ({view.get('state')}). 메뉴를 닫고 ‘{self.hero}’의 장비 관리에서 실행하세요.")
            if attempt < 2:
                time.sleep(.12)
        else:
            detail = "영웅 이름 판독 실패" if view.get("state") in ("ready", "preview") else "장비 관리 화면 판독 실패"
            raise EquipStop(f"{detail} · 목표 ‘{self.hero}’. 해당 영웅의 장비 관리 화면으로 이동하고 열린 창을 닫아 주세요.")
        if _hero(view["hero"]) != _hero(self.hero):
            raise EquipStop(f"선택한 영웅은 ‘{self.hero}’, 게임에 열린 영웅은 ‘{view['hero']}’입니다. 같은 영웅을 선택하세요.")
        if slot and view.get("slot") != slot:
            raise EquipStop("선택한 장비 부위가 바뀌었습니다.")
        return view

    def clean(self, slot=None):
        view = self.snap(slot)
        if not _clean(view):
            raise EquipStop("변경 대기 중인 장비가 있습니다. 화면의 선택을 확인하세요.")
        return view

    def click(self, point):
        self.check_cancel()
        self.port.click(point)

    def clear_preview(self, slot):
        view = self.snap(slot)
        if _one_change(view, slot):
            self.click(self.reset)
        view = self.clean(slot)
        self.staging_slot = None
        return view

    def list_view(self, slot):
        view = self.snap(slot)
        if _clean(view) or (self.staging_slot == slot and _one_change(view, slot)):
            return view
        raise EquipStop("목록을 확인하는 동안 다른 부위가 변경 대기 상태가 됐습니다.")

    def inspect_card(self, slot, point):
        self.click(point)
        self.staging_slot = slot
        return self.list_view(slot)

    def dismiss(self, slot):
        view = self.clean(slot)
        detail = self.port.detail(view, slot)
        if detail.get("complete") or detail.get("tooltipBox"):
            self.click((695, 650))  # empty space left of the inventory
            view = self.clean(slot)
            detail = self.port.detail(view, slot)
            if detail.get("complete") or detail.get("tooltipBox"):
                raise EquipStop("기존 장비 상세창을 닫을 수 없습니다.")

    def equipped(self, slot, target):
        # A fresh tooltip must be associated with the equipped item itself.
        self.dismiss(slot)
        self.click(self.current[slot])
        view = self.clean(slot)
        observation = self.port.detail(view, slot)
        owner = observation.get("ownerName")
        matches = (_identity(observation, observation=True)[0] == target
                   and (not owner or _hero(owner) == _hero(self.hero)))
        if not matches and (observation.get("complete") or observation.get("tooltipBox")):
            self.dismiss(slot)
        return matches

    def move_page(self, slot, down):
        self.list_view(slot)
        self.check_cancel()
        self.port.scroll(down)
        if down:
            self.down_wheels += 1
            self.log(f"{SLOT_NAMES[slot]} · 목록 휠 내림 {self.down_wheels}회")
        view = self.list_view(slot)
        if not view.get("page_key"):
            raise EquipStop("장비 목록 위치를 읽을 수 없습니다.")
        return view

    def boundary_mark(self, page, slot):
        # Many unequipped weapons have identical artwork. After a wheel pulse,
        # the same visible cards are not proof of a boundary on their own.
        cards = page.get("cards", ())
        if not cards:
            return None
        for card in (cards[0], cards[-1]):
            point = tuple(card["center"])
            view = self.list_view(slot)
            point = _visible_card(view, point)
            if point is None:
                return None
            selected = self.inspect_card(slot, point)
            rid = None
            if (_one_change(selected, slot) and
                    [tuple(c["center"]) for c in selected["cards"] if c.get("selected")] == [_visible_card(selected, point)]):
                obs = self.port.detail(selected, slot)
                match = match_observation(obs, self.export)
                if match["status"] == "unique":
                    rid = str(match["candidate_ids"][0])
            if rid is not None:
                return point, rid
        return None

    def rewind(self, slot):
        page = self.list_view(slot)
        repeated, mark = False, None
        for _ in range(400):
            new = self.move_page(slot, False)
            same_art = new["page_key"] == page.get("page_key")
            new_mark = self.boundary_mark(new, slot) if same_art else None
            if same_art and repeated and (new_mark == mark or not new_mark or not mark):
                return self.list_view(slot), mark is not None and new_mark == mark, new_mark
            repeated, mark = same_art, new_mark
            page = new
        raise EquipStop("목록 처음을 확인하지 못했습니다.")

    def selected(self, view, slot, point, target):
        if not _one_change(view, slot):
            return False
        selected = [tuple(card["center"]) for card in view["cards"] if card.get("selected")]
        if len(selected) != 1 or selected[0] != _visible_card(view, point):
            return False
        return _identity(self.port.detail(view, slot), observation=True)[0] == target

    def scan_down(self, slot, item, target, page, *, remember_start):
        """Inspect visible options before sending any wheel input."""
        already_read = 0
        repeated, mark, start_mark = False, None, None
        for page_number in range(1, 401):
            if page_number == 1 or page_number % 10 == 0:
                self.log(f"{SLOT_NAMES[slot]} · 목록 {page_number}번째 위치, 보이는 후보 검사")
            candidates = page.get("cards", ())[already_read:]
            if item.get("enhance") == 15:
                candidates = sorted(candidates, key=lambda card: not card.get("enhance15_hint", False))
            for card in candidates:
                if not self.auto_filters and card.get("set") and card["set"] != item["set"]:
                    continue
                point = tuple(card["center"])
                before = self.list_view(slot)
                point = _visible_card(before, point)
                if point is None:
                    self.skipped_center = True
                    continue
                view = self.inspect_card(slot, point)
                if self.selected(view, slot, point, target):
                    return point, False, start_mark
                # Reset also clears the game's filters. Stay on the same slot
                # and replace this preview directly with the next candidate.
            if page_number == 1 and remember_start:
                start_mark = mark = self.boundary_mark(page, slot)
                self.log(f"{SLOT_NAMES[slot]} · 장비 목록에서 휠을 내려 다음 후보를 찾습니다.")
            new = self.move_page(slot, True)
            same_art = new["page_key"] == page["page_key"]
            new_mark = self.boundary_mark(new, slot) if same_art else None
            if same_art and repeated and (new_mark == mark or not new_mark or not mark):
                return None, mark is not None and new_mark == mark, start_mark
            if same_art:
                # A stationary, uniquely identified item at the very same pixel
                # verifies the wheel did not reveal a new row.
                already_read = len(new["cards"]) if new_mark and new_mark == mark else 0
            else:
                already_read = _previously_read(page, new)
            repeated, mark = same_art, new_mark
            page = new
        raise EquipStop("장비 목록 끝을 확인하지 못했습니다.")

    def stage(self, slot, item, target):
        point, end_verified, start_mark = self.scan_down(
            slot, item, target, self.clean(slot), remember_start=True)
        if point:
            return point
        # A saved filter or tab might open halfway down the list. Only rewind
        # after an unsuccessful downward pass, then cover any unseen rows.
        self.log(f"{SLOT_NAMES[slot]} · 처음 표시됐던 위치 위쪽에 남은 장비가 있는지 확인합니다.")
        top, head_verified, head_mark = self.rewind(slot)
        if start_mark is None or head_mark != start_mark:
            point, end_verified, _ = self.scan_down(slot, item, target, top, remember_start=False)
        self.coverage_verified = head_verified and end_verified and not self.skipped_center
        return point

    def restore_list(self, slot=None):
        """Only dismiss a recognized filter menu on the same hero and slot."""
        from .equip_filters_ui import _OUTSIDE
        for step in range(4):
            self.check_cancel()
            view = self.port.capture()
            state = view.get("state")
            if state in ("set_filter", "main_filter", "sub_filter"):
                if (_hero(view.get("hero")) != _hero(self.hero) or view.get("slot") not in self.tabs
                        or (slot and view.get("slot") != slot)
                        or view.get("dirty_slots") or view.get("change_active") is not False):
                    raise EquipStop("필터 복구 중 영웅·부위 또는 변경 상태가 달라졌습니다.")
                self.click(_OUTSIDE)
                break
            if state != "unknown" or step == 3:
                break
            time.sleep(.12)
        return self.clean(slot)

    def filter_scope(self, view, item):
        from .equip_filters_ui import ALL
        values = self.port.filter_values(view)
        allowed = {ALL, *(a["type"] for a in item["substats"])}
        return (values.get("set") in (ALL, item["set"])
                and values.get("main") in (ALL, item["main"]["type"])
                and all(values.get(f"sub{idx}") in allowed for idx in range(1, 5)))

    def prepare_list(self, slot, item, plan):
        from .equip_filters_ui import EquipFilterError
        try:
            self.port.configure_filters(self.hero, slot, plan, self.cancelled)
        except EquipFilterError as first:
            self.log(f"{SLOT_NAMES[slot]} · 필터 재확인 · {first}")
            view = self.restore_list(slot)
            if self.filter_scope(view, item):
                self.log(f"{SLOT_NAMES[slot]} · 현재 필터에 목표가 포함되어 실물 옵션 탐색을 계속합니다.")
                return True
            try:
                self.port.configure_filters(self.hero, slot, dict(plan, main=None, subs=[]), self.cancelled)
            except EquipFilterError as second:
                self.log(f"{SLOT_NAMES[slot]} · 세트만 적용한 필터 재확인 · {second}")
                view = self.restore_list(slot)
                covered = self.filter_scope(view, item)
                self.log(f"{SLOT_NAMES[slot]} · 복구한 목록에서 실물 대조" + ("" if covered else " · 필터 범위 미확인"))
                return covered
            self.clean(slot)
            self.log(f"{SLOT_NAMES[slot]} · 세트만 남기고 실물 옵션을 대조합니다.")
            return True
        self.clean(slot)
        from .equip_filter_plan import describe_filters
        self.log(f"{SLOT_NAMES[slot]} · 적용된 필터 · {describe_filters(plan)}")
        return True

    def process(self, item, key, commit):
        slot = item["gear"]
        self.down_wheels = 0
        self.skipped_center = False
        view = self.clean()
        if view.get("slot") != slot:
            self.click(self.tabs[slot])
            self.clean(slot)
        if self.equipped(slot, key):
            return "already_equipped", "현재 장착 확인"
        known_scope = True
        if self.auto_filters:
            from .equip_filter_plan import choose_filters, describe_filters
            plan = choose_filters(item, self.export)
            self.log(f"{SLOT_NAMES[slot]} · 자동 필터 설정 중 · {describe_filters(plan)}")
            known_scope = self.prepare_list(slot, item, plan)
        point = self.stage(slot, item, key)
        if point is None:
            if self.staging_slot is not None:
                self.clear_preview(slot)
            if not known_scope:
                return "filter_unconfirmed", "표시 목록에서 목표를 찾지 못했습니다. 필터 범위는 미확인입니다."
            if not self.coverage_verified:
                return "list_unverified", "목록 경계에서 카드의 상세 옵션을 대조할 수 없어 탐색 범위 미확인"
            return "not_found", "현재 필터의 목록 끝까지 확인했으나 일치 장비 미확인"
        if not commit:
            self.clear_preview(slot)
            return "previewed", "후보 옵션 일치 · 미리보기 해제"
        # Re-read the exact hero, tab, highlighted card, full tooltip and all
        # six staged slots from one fresh frame immediately before committing.
        if not self.selected(self.snap(slot), slot, point, key):
            raise EquipStop("장착 직전 후보 또는 변경 부위가 달라졌습니다.")
        self.check_cancel()
        self.submitted = True
        self.port.click(self.change)
        self.port.settle_change()
        view = self.snap(slot)
        if not _clean(view) or not self.equipped(slot, key):
            raise EquipStop("게임의 확인 창 또는 현재 장착 장비를 확인하세요.")
        self.submitted = False
        return "applied", "변경 후 현재 장착 옵션 일치"


def run_equip(hero_name, targets, export, *, commit=False, auto_filters=True, log=None, cancelled=None, port=None):
    """Work one planned slot at a time; each fresh call re-reads actual equipment.

    A submitted command is never retried within the run. If the game shows an
    unknown confirmation dialogue, the user resolves it and can rerun the plan.
    """
    log = log or (lambda text: None)
    cancelled = cancelled or (lambda: False)
    targets = list(targets)
    if not isinstance(hero_name, str) or not _hero(hero_name) or not targets:
        raise ValueError("영웅과 최소 한 부위의 장비가 필요합니다.")
    slots = [item.get("gear") for item in targets]
    if any(slot not in SLOTS for slot in slots) or len(set(slots)) != len(targets):
        raise ValueError("부위마다 하나씩만 지정할 수 있습니다.")
    todo = []
    for item in sorted(targets, key=lambda entry: list(SLOT_NAMES).index(entry["gear"])):
        obs = dict(item, slot=item["gear"], rarity=item.get("rank"), complete=True, errors=[])
        result = match_observation(obs, export)
        item_id = _identifier(item)
        valid = (item_id is not None and result["status"] == "unique"
                 and list(map(str, result["candidate_ids"])) == [str(item_id)])
        record = {"slot": item["gear"], "id": item_id,
                  "status": "queued" if valid else "ambiguous",
                  "message": "" if valid else "GEAR에서 고유한 실물 장비로 확인되지 않았습니다."}
        todo.append((record, item, _identity(obs, observation=True)[0]))
    owned = port is None
    status, message = "completed", ""
    row = session = None
    try:
        if any(entry[0]["status"] == "queued" for entry in todo):
            log("클라이언트 연결 및 화면 판독 준비 중…")
            port = port or LiveEquipPort()
            log(f"화면 확인 중 · {hero_name} 장비 관리")
            session = _EquipSession(hero_name, port, log, cancelled, export, auto_filters)
            session.restore_list()
            for row, item, key in todo:
                if row["status"] != "queued":
                    continue
                log(f'{SLOT_NAMES[item["gear"]]} · 현재 장착과 후보를 확인합니다.')
                row["status"], row["message"] = session.process(item, key, commit)
                log(f'{SLOT_NAMES[item["gear"]]} · {row["message"]}')
    except (EquipStop, OSError, RuntimeError, ValueError) as exc:
        status = "pending_confirmation" if session and session.submitted else "stopped"
        message = str(exc)
        if row is not None:
            row["status"], row["message"] = status, message
        if status == "pending_confirmation":
            message = "장비 변경을 요청했습니다. 게임에서 결과를 확인한 뒤 같은 영웅으로 다시 검사하세요. " + message
    finally:
        if owned and port is not None:
            port.close()
    rows = [entry[0] for entry in todo]
    counts = Counter(row["status"] for row in rows)
    verified = counts["applied"] + counts["already_equipped"] + counts["previewed"]
    if status == "completed" and len(rows) != verified:
        status = "partial"
    message = message or f"목표 {len(rows)}부위 · 일치 확인 {verified} · 변경 후 확인 {counts['applied']}"
    return {"status": status, "message": message, "slots": rows, "applied": counts["applied"],
            "verified": verified, "pending": len(rows) - verified}
