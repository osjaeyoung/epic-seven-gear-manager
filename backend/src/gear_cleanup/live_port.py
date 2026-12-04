"""STOVE adapter for streaming selection and sale; input is explicit at runtime.

Constructing/importing this module sends no input. Real input only starts when
the user presses Start in the local launcher. The original EAB installation is
not modified. Captures are RGB internally; the existing EAB device uses BGR.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import threading
import time
import uuid

import cv2
import numpy as np
from PIL import Image

from .live_vision import COLUMNS, GRID, LiveInventoryReader, VALUE_CENTERS, matches_candidate, visual_distance
from .reader import GearDetailReader
from .runner import Card, View, SafeSelectionSkip
from .sale_dialog import SaleDialogReader


BROWSE_HINT = "일반 장비 인벤토리입니다. 오른쪽 위 ‘관리’를 누르고 정리를 시작하세요."


def _same_scrim_contents(lit, dim, box):
    """Selection halves the art and text brightness. Exclude the check and outline."""
    x, y = box[:2]
    for center in VALUE_CENTERS:
        left, top, right, bottom = 114, center - 8, 167, center + 8
        original = lit[y+top:y+bottom, x+left:x+right]
        selected = dim[y+top:y+bottom, x+left:x+right]
        if not original.size or original.shape != selected.shape:
            return False
        expected = cv2.convertScaleAbs(original, alpha=.5)
        if max(cv2.mean(cv2.absdiff(expected, selected))[:3]) > 1.5:
            return False
    portrait = np.s_[y+33:y+92, x+12:x+64]
    expected = cv2.convertScaleAbs(lit[portrait], alpha=.5)
    actual = dim[portrait]
    if expected.shape != actual.shape or not expected.size:
        return False
    if max(cv2.mean(cv2.absdiff(expected, actual))[:3]) <= 1.5:
        return True
    # An animated item's portrait can advance a frame while its checkbox is
    # toggled. Compare the actual printed marks under the same selection scrim.
    old = cv2.convertScaleAbs(lit[y:y+122, x:x+174], alpha=.5)
    return _same_portrait_marks(old, dim[y:y+122, x:x+174], checkbox_transition=True)


def _same_retained_print(original, checked):
    """Compare a verified card's print as it reappears at another scroll offset."""
    if original.shape != checked.shape:
        return False
    # Use the opaque portrait to align the two renders. Checkmarks and focus
    # glows lie outside this rectangle. The numeric column is translucent.
    art = original[33:92, 12:64]
    search = checked[31:94, 12:64]
    if art.std() < 8 or search.std() < 4:
        return False
    _, score, _, (_, offset) = cv2.minMaxLoc(cv2.matchTemplate(search, art, cv2.TM_CCOEFF_NORMED))
    if score < .985:
        return False
    dy = offset - 2
    for left, top, right, bottom in ((10, 13, 30, 28), (61, 78, 90, 93), (31, 100, 61, 118)):
        # Printed level, set badge and equipment score, away from the check.
        a = original[top:bottom, left:right]
        b = checked[top+dy:bottom+dy, left:right]
        if a.std() < 8 or b.std() < 4 or cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED).item() < .95:
            return False
    # The text column is translucent: the same checked card takes on a new
    # backdrop as it scrolls. Compare its numeral strokes without that backdrop.
    rendered = original.astype(np.float32)
    first_strokes = rendered - cv2.GaussianBlur(rendered, (0, 0), .75)
    rendered = checked.astype(np.float32)
    second_strokes = rendered - cv2.GaussianBlur(rendered, (0, 0), .75)
    # x<102 overlaps the green check; x>=167 contains the selection outline.
    digit_bands = [(x, min(x+10, 167)) for x in range(119, 166, 8)]
    for center in VALUE_CENTERS:
        first = first_strokes[center-8:center+8]
        second = second_strokes[center-8+dy:center+8+dy]
        # Each type icon and each printed digit must agree, including % signs.
        # A whole-card similarity score dilutes a one-digit discrepancy.
        if min(first[:, 119:167].std(), second[:, 119:167].std()) < 3:
            return False
        for left, right in [(102, 118), *digit_bands]:
            a, b = first[:, left:right], second[:, left:right]
            contrast_a, contrast_b = a.std(), b.std()
            if left != 102 and max(contrast_a, contrast_b) < 2.5:
                continue
            if min(contrast_a, contrast_b) < 1 or cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED).item() < .95:
                return False
    return True


def _matches_verified_check(proof, box, pixels, gray, revision):
    if proof["column"] != box[0]:
        return False
    reference = proof.get("checked_pixels")
    if reference is not None:
        # Use the actual, detail-verified selection appearance. The green
        # check overlaps a stat icon and the lit border crosses the text ROI.
        if (proof["checked_revision"] == revision and proof["checked_box"] == tuple(box)
                and np.array_equal(reference, pixels)):
            return True
        if _same_retained_print(cv2.cvtColor(reference, cv2.COLOR_RGB2GRAY), gray):
            return True
    return _same_retained_print(proof["print"], gray)


def _same_card_pixels(reference, current, box):
    """Ignore only the neighboring card's outline. Retain all printed fields."""
    x, y, right, bottom = box
    old = reference[y+5:bottom-2, x+4:right-3]
    new = current[y+5:bottom-2, x+4:right-3]
    return bool(old.size and old.shape == new.shape and cv2.norm(old, new, cv2.NORM_INF) == 0)


def _same_outline_fringe(plain, outlined):
    """Check the single antialiased gold column over any printed text."""
    original = plain.astype(np.float32)
    toward_gold = np.array((255, 240, 60), dtype=np.float32) - original
    difference = outlined.astype(np.float32) - original
    opacity = np.sum(difference * toward_gold, axis=1) / np.maximum(1, np.sum(toward_gold**2, axis=1))
    opacity = np.clip(opacity, 0, .07)
    predicted = original + opacity[:, None] * toward_gold
    return np.max(np.abs(predicted - outlined)) <= 2 and np.max(np.abs(np.diff(opacity))) <= .03


def _same_card_with_portrait_glow(before, after, box, *, toggled_neighbor=None):
    """A pulsing portrait border can change the page hash on a stationary card."""
    x, y, right, bottom = box
    old = before[y:bottom, x:right]
    new = after[y:bottom, x:right]
    if old.shape != (122, 174, 3) or old.shape != new.shape:
        return False
    # The solid outline extends four pixels left and can tint one additional
    # column where the last digit or percent sign is still visible.
    text_end = 170
    if toggled_neighbor is not None and toggled_neighbor[0] - x in (171, 172):
        neighbor_x, selected = toggled_neighbor
        text_end = neighbor_x - x - 4
        fringe = text_end - 1
        first, second = old[5:119, fringe], new[5:119, fringe]
        if not np.array_equal(first, second):
            plain, outlined = (first, second) if selected else (second, first)
            if not _same_outline_fringe(plain, outlined):
                return False
            text_end = fringe
    if not np.array_equal(old[5:119, 96:text_end], new[5:119, 96:text_end]):
        return False
    return _same_portrait_marks(old, new)


def _same_portrait_marks(old, new, *, checkbox_transition=False):
    # The glow changes the background behind these marks. Compare the strokes
    # of the level, enhancement, set, score and equipment drawing separately.
    # The checked outline crosses the banner's top edge; the green check tip
    # covers the set badge's upper-right corner. Its central glyph stays visible.
    enhance_top, set_top = (4, 66) if checkbox_transition else (2, 61)
    for left, top, right, bottom in ((10, 11, 36, 29), (65, enhance_top, 91, 19), (65, set_top, 87, 84),
                                      (19, 94, 70, 112), (18, 31, 67, 78)):
        first, second = old[top:bottom, left:right], new[top:bottom, left:right]
        delta = cv2.absdiff(first, second)
        if max(cv2.mean(delta)[:3]) > 6:
            # The violet pulse behind the level and item art can change blue
            # considerably while the opaque lettering and drawing stay fixed.
            if (np.mean(np.max(delta, axis=2) <= 1) < .5
                    or cv2.mean(cv2.cvtColor(delta, cv2.COLOR_RGB2GRAY))[0] > 3):
                return False
        strokes = []
        for region in (first, second):
            gray = cv2.cvtColor(region, cv2.COLOR_RGB2GRAY).astype(np.float32)
            strokes.append(gray - cv2.GaussianBlur(gray, (0, 0), .75))
        if (min(s.std() for s in strokes) < 4
                or cv2.matchTemplate(*strokes, cv2.TM_CCOEFF_NORMED).item() < .995):
            return False
    return True


def same_page(a, b, before_frame=None, after_frame=None, *, compare_inventory=True, allow_toggle=True):
    if not a or not b or a.get("scene") != "inventory" or b.get("scene") != "inventory":
        return False
    if compare_inventory and a.get("inventory_count") != b.get("inventory_count"):
        return False
    aa, bb = a.get("cards", []), b.get("cards", [])
    if not aa or len(aa) != len(bb):
        return False
    toggled = {tuple(y["box"][:2]): y["selected"] for x, y in zip(aa, bb)
               if x["box"] == y["box"] and x["selected"] != y["selected"]}
    for x, y in zip(aa, bb):
        if x["box"] != y["box"]:
            return False
        distance = visual_distance(x["visual_key"], y["visual_key"])
        if x["selected"] != y["selected"]:
            if not allow_toggle or before_frame is None or after_frame is None:
                return False
            lit, dim = (before_frame, after_frame) if y["selected"] else (after_frame, before_frame)
            if not _same_scrim_contents(lit, dim, x["box"]):
                return False
        elif distance > 12:
            left, top = x["box"][:2]
            neighbor = next(((nx, selected) for (nx, ny), selected in toggled.items()
                             if abs(ny - top) <= 1 and nx - left in (171, 172)), None)
            if (before_frame is None or after_frame is None
                    or not _same_card_with_portrait_glow(before_frame, after_frame, x["box"],
                                                        toggled_neighbor=neighbor)):
                return False
    return True


def _isolated_unchecked_box(before, after, original, current, target, select, previous_skip=None):
    """Prove the checkbox change independently of one unreadable unchecked cell."""
    if (not before or before.get("scene") != "inventory" or after.get("scene") != "inventory"
            or type(before.get("inventory_count")) is not int
            or before["inventory_count"] != after.get("inventory_count")
            or type(before.get("total_selected")) is not int or type(after.get("total_selected")) is not int):
        return None
    old = {tuple(item["box"]): item for item in before["cards"]}
    new = {tuple(item["box"]): item for item in after["cards"]}
    if len(old) != len(before["cards"]) or len(new) != len(after["cards"]):
        return None
    prior = {box for box, card in old.items() if card["selected"]}
    now = {box for box, card in new.items() if card["selected"]}
    expected, delta = prior, 0
    if target is not None:
        if (target not in old or target not in new or old[target]["selected"] == select
                or new[target]["selected"] != select):
            return None
        lit, dim = (original, current) if select else (current, original)
        if not _same_scrim_contents(lit, dim, target):
            return None
        expected, delta = (prior | {target}, 1) if select else (prior - {target}, -1)
    if now != expected or after.get("total_selected") != before["total_selected"] + delta:
        return None

    anchors = []
    changed = old.keys() ^ new.keys()
    for box in old.keys() & new.keys():
        if box == target:
            continue
        if _same_card_pixels(original, current, box):
            x, y = box[:2]
            # Solid empty regions must never count as evidence for a stationary grid.
            if original[y+33:y+92, x+12:x+64].std() >= 8:
                anchors.append(box)
            continue
        neighbor = ((target[0], select) if target and abs(target[1] - box[1]) <= 1 else None)
        if not _same_card_with_portrait_glow(original, current, box, toggled_neighbor=neighbor):
            changed.add(box)
    if (len(changed) != 1 or changed & (prior | now) or not anchors
            or max(box[1] for box in anchors) < min(box[3] for box in anchors)):
        return None
    skipped = changed.pop()
    if previous_skip and previous_skip != skipped:
        return None
    return skipped


def find_stove_window():
    from ..finder.window_finder import WindowFinder
    windows = [w for w in WindowFinder.find_all_windows()
               if w.title in WindowFinder.DEFAULT_TARGET_TITLES and not w.is_minimized]
    if len(windows) != 1:
        raise ValueError("실행 중인 에픽세븐 일반 창 하나를 열어 주세요.")
    return windows[0]


def resize_stove_window():
    from ..finder.window_finder import WindowFinder
    from ..finder.window_resizer import WindowResizer
    window = find_stove_window()
    current = WindowFinder.get_window_info(window.hwnd)
    if (not current or current.pid != window.pid or current.class_name != "GLFW30"
            or current.process_name.lower() not in ("epicseven.exe", "epic7.exe")):
        raise ValueError("크기를 조정할 에픽세븐 게임 창을 확인할 수 없습니다.")
    resizer = WindowResizer()
    resizer.request(window.hwnd)
    for _ in range(8):
        time.sleep(.25)
        width, height = resizer.client_size(window.hwnd)
        if (width, height) == resizer.TARGET_SIZE:
            return window.hwnd
    raise ValueError(f"게임 화면이 {width}×{height}입니다. 1280×720 크기 조정이 적용되지 않았습니다.")


def connect_stove(hwnd=None):
    from ..backend.capture.win32 import Win32CaptureBackend
    from ..backend.input.win32 import Win32InputBackend
    from ..core.device import UnifiedDevice
    if hwnd is None:
        hwnd = find_stove_window().hwnd
    cap = Win32CaptureBackend(hwnd=hwnd, auto_rebind=False)
    width, height = cap.get_raw_size()
    if (width, height) != (1280, 720):
        raise ValueError(f"게임 화면 {width}×{height} · ‘1280×720으로 맞추기’를 눌러 주세요.")
    inp = Win32InputBackend(hwnd=hwnd, auto_rebind=False)
    return UnifiedDevice(cap, inp, "GearCleanup-STOVE")


def _substat_speed(stats):
    return next((stat["value"] for stat in stats if stat["type"] == "Speed"), 0)


def _grid_scroll_pixels(before, after):
    """Measure real downward travel from two distinctive strips of stat digits."""
    if before is None or after is None or before.shape != (720, 1280, 3) or after.shape != before.shape:
        return None

    def digit_mask(frame):
        columns = [frame[GRID[1]+2:GRID[3]-2, x+119:x+171].min(axis=2) for x in COLUMNS]
        return np.uint8(np.concatenate(columns, axis=1) > 105)

    old, new = digit_mask(before), digit_mask(after)
    shifts = []
    for start in (4, 82):
        patch = new[start:start+72]
        if np.count_nonzero(patch) < 100:
            return None
        scores = cv2.matchTemplate(old[start:], patch, cv2.TM_CCOEFF_NORMED)[:, 0]
        shift = int(np.argmax(scores))
        alternatives = scores[np.abs(np.arange(scores.size) - shift) > 4]
        if shift < 80 or scores[shift] < .88 or scores[shift] - alternatives.max() < .12:
            return None
        shifts.append(shift)
    return max(shifts) if abs(shifts[0] - shifts[1]) <= 1 else None


def _scroll_print(features):
    if not features.get("slot") or not features.get("set"):
        return ()
    stats = [features.get("main"), *features.get("substats", ())]
    if len(stats) != 5 and not (len(stats) == 4 and features.get("empty_fourth_row") is True):
        return ()
    if any(not s or not s.get("type") or type(s.get("value")) is not int for s in stats):
        return ()
    if len({s["type"] for s in stats[1:]}) != len(stats) - 1:
        return ()
    return (features["slot"], features["set"], *((s["type"], s["value"]) for s in stats))


class LiveCleanupPort:
    def __init__(self, device, index, *, stop_event=None, output_dir=None,
                 log=lambda event: None, vision=None, detail=None, dialogs=None, record_trial=False,
                 record_pages=False, speed_sorted=False):
        self.device, self.index = device, index
        self.stop_event = stop_event or threading.Event()
        self.detail = detail or GearDetailReader()
        self.vision = vision or LiveInventoryReader(self.detail)
        self.dialogs = dialogs or SaleDialogReader(self.detail)
        self.output_dir = Path(output_dir) if output_dir else None
        self.log = log
        self.record_trial = record_trial
        self.record_pages = record_pages
        self.target_speeds = None
        self.catalog_by_speed = {}
        if speed_sorted:
            self.target_speeds = frozenset(_substat_speed(item["substats"]) for item in index.targets.values())
            for item in index.catalog:
                group = (item["set"], item["slot"], _substat_speed(item["substats"]))
                self.catalog_by_speed.setdefault(group, []).append(item)
        self.scope = uuid.uuid4().hex
        self.revision = 0
        self.last_observation = None
        self.observation_frame = None
        self.last_view = None
        self.last_observed_check_count = None
        self.frame = None
        self.last_scroll_frame = None
        self.last_wheel_notches = 0
        self.wheel_samples = 0
        self.wheel_rows = 1
        self.numeric_frame = None
        self.numeric_keys = {}
        self.unstable_unchecked_box = None
        self.scanning_only = False
        self.scan_revision = 0
        self.scan_entry_error = ""
        self.scene_errors = ()
        self.scan_observation = None
        self.scan_frame = None
        self.scan_view = None
        self.verified = {}
        self.sold = set()
        self.sale_requested = None
        self.sale_submitted = False
        self.committed_empty_count = None
        self.last_dialog = None
        self.last_error = ""
        if self.output_dir:
            self.output_dir.mkdir(parents=True, exist_ok=True)

    def cancelled(self):
        if self.stop_event.is_set():
            return True
        # F8 works even while the game has focus. Reading a key never sends one.
        try:
            import ctypes
            if ctypes.windll.user32.GetAsyncKeyState(0x77) & 0x8000:
                self.stop_event.set()
                return True
        except (AttributeError, OSError):
            pass
        return False

    def _frame(self):
        if self.cancelled():
            raise RuntimeError("사용자가 중지했습니다.")
        cap = getattr(self.device, "capture_backend", None)
        if cap and cap.get_raw_size() != (1280, 720):
            raise RuntimeError("실행 중 게임 창 크기가 바뀌었습니다.")
        image = self.device.capture_frame()
        if image is None or image.shape != (720, 1280, 3):
            raise RuntimeError("1280×720 게임 화면을 캡처하지 못했습니다.")
        return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)

    def _record(self, event):
        event = {"time": datetime.now().astimezone().isoformat(), **event}
        if event["event"] == "page" and event.get("moved", True) and (self.record_pages or self.record_trial):
            event["evidence"] = self._save_frames("trial" if self.record_trial else "page", screen=self.frame)
            view = self.scan_view if self.scanning_only else self.last_view
            if view and view.state == "inventory":
                event["read_cards"] = len(view.cards)
                event["candidate_ids"] = [card.key for card in view.cards if card.key and not card.selected]
        elif self.record_pages and event["event"] in ("scan_only", "stopped") and event.get("reason") not in ("cancelled", "unexpected_visible_selection"):
            event["vision_errors"] = self.scene_errors
            event["evidence"] = self._save_frames("interruption", screen=self.frame)
        elif self.record_trial and (event["event"] == "detail_verified"
                                    or (event["event"] == "stopped" and event.get("reason") != "unexpected_visible_selection")):
            event["evidence"] = self._save_frames("trial", screen=self.frame)
        if event.get("event") in ("scan_only", "stopped") and event.get("reason") == "unexpected_visible_selection":
            event["verified_ids"] = list(self.verified)
            event["screen_count"] = self.last_observed_check_count
            if self.last_view and self.last_view.state == "inventory":
                event["visible_checks"] = [{"box": card.box, "key": card.key}
                                           for card in self.last_view.cards if card.selected]
            event["evidence"] = self._save_frames("check-identity", before=self.last_scroll_frame,
                                                  after=self.frame)
        self.log(event)
        if self.output_dir:
            with (self.output_dir / "events.jsonl").open("a", encoding="utf-8") as file:
                file.write(json.dumps(event, ensure_ascii=False) + "\n")

    def _save_frames(self, prefix, **frames):
        evidence = {}
        if self.output_dir:
            stamp = time.time_ns()
            for label, frame in frames.items():
                if frame is None:
                    continue
                filename = f"{prefix}-{stamp}-{label}.png"
                try:
                    Image.fromarray(frame).save(self.output_dir / filename)
                    evidence[label] = filename
                except OSError:
                    continue
        return evidence

    def _catalog_candidates(self, features):
        candidates = [key for key, record in self.index.targets.items()
                      if key not in self.sold and matches_candidate(record, features)]
        if len(candidates) == 1 and any(other["id"] != candidates[0] and matches_candidate(other, features)
                                        for other in self._catalog_rows(features)):
            return []
        return candidates

    def _catalog_rows(self, features):
        if self.target_speeds is None:
            return self.index.catalog
        stats = features.get("substats", ())
        if len(stats) != 4 and not (len(stats) == 3 and features.get("empty_fourth_row") is True):
            return ()
        if any(not stat or not stat.get("type") for stat in stats):
            return ()
        group = (features.get("set"), features.get("slot"), _substat_speed(stats))
        return self.catalog_by_speed.get(group, ())

    def _read_target_page(self, frame, *, for_scan=False):
        options = {"target_speeds": self.target_speeds} if self.target_speeds is not None else {}
        observed = self.vision.read(frame, read_numbers=True, for_scan=for_scan, **options)
        if observed.get("speed_page_skipped"):
            self._record({"event": "speed_page_skipped", "cards": len(observed["cards"])})
        return observed

    def capture_scan(self):
        """Read the filtered grid for wheel-only traversal once selection is frozen."""
        if not self.scanning_only:
            self.scanning_only = True
            self.scan_entry_error, self.last_error = self.last_error, ""
        self.last_observed_check_count = None
        self.frame = self._frame()
        current = self.vision.read(self.frame, read_numbers=False, for_scan=True)
        self.scene_errors = tuple(current.get("errors", ()))
        if current["scene"] != "inventory":
            self.scan_view = View("unknown", scope_signature=self.scope)
            return self.scan_view
        if (self.scan_view and self.scan_view.state == "inventory"
                and same_page(self.scan_observation, current, self.scan_frame, self.frame,
                              compare_inventory=False, allow_toggle=False)):
            cards = self.scan_view.cards
            signature = self.scan_view.page_signature
        else:
            current = self._read_target_page(self.frame, for_scan=True)
            if current["scene"] != "inventory":
                self.scan_view = View("unknown", scope_signature=self.scope)
                return self.scan_view
            cards = []
            for item in current["cards"]:
                candidates = self._catalog_candidates(item["candidate_features"])
                key = candidates[0] if len(candidates) == 1 else None
                cards.append(Card(key, tuple(item["box"]), item["selected"], actionable=key is not None,
                                  scroll_print=_scroll_print(item["candidate_features"])))
            self.scan_revision += 1
            signature = f"scan-{self.scan_revision}"
        self.scan_observation = current
        self.scan_frame = self.frame
        self.last_observed_check_count = current["total_selected"]
        self.scan_view = View("inventory", tuple(cards), current["total_selected"],
                              current["inventory_count"], signature, scope_signature=self.scope)
        return self.scan_view

    def capture(self, *, refresh_numbers=False, toggle_reference=None):
        self.last_observed_check_count = None
        rgb = self._frame()
        observed = self.vision.read(rgb, read_numbers=False)
        self.scene_errors = tuple(observed.get("errors", ()))
        self.frame = rgb
        if observed["scene"] == "inventory_browse" and not self.last_error:
            self.last_error = BROWSE_HINT
        elif observed["scene"] == "inventory" and self.last_error == BROWSE_HINT:
            self.last_error = ""
        # A proven count decrease can commit the last batch even when the
        # manually filtered list has become empty. This exception is only for
        # the submitted transaction, never for starting/ending a scan blindly.
        committed_empty = bool(self.sale_submitted and self.sale_requested
            and observed.get("errors") == ["no_complete_cards_detected"]
            and observed.get("total_selected") == 0
            and observed.get("inventory_count") == self.sale_requested["inventory"]-self.sale_requested["count"])
        previously_committed_empty = (self.committed_empty_count is not None
            and observed.get("errors") == ["no_complete_cards_detected"]
            and observed.get("total_selected") == 0
            and observed.get("inventory_count") == self.committed_empty_count)
        committed_empty = committed_empty or previously_committed_empty
        if committed_empty:
            observed["scene"] = "inventory"
        if observed["scene"] != "inventory":
            if observed["scene"] == "filter":
                self.last_error = "실행 중 필터창이 열렸습니다. 설정 후 다시 시작하세요."
                self.stop_event.set()
            if self.sale_requested is not None:
                dialog = self.dialogs.read(rgb)
                if dialog.get("recognized"):
                    self.last_dialog = dialog
                    count = dialog.get("count")
                    # Absence of a quantity label is not claimed as OCR. The
                    # source is explicitly the last verified global selection.
                    view = View("sale_confirm", selected_count=self.sale_requested["count"],
                                inventory_count=self.sale_requested["inventory"],
                                sale_count=count if count is not None else self.sale_requested["count"],
                                sale_count_source="dialog" if count is not None else "verified_selection",
                                scope_signature=self.scope)
                    self.last_view = view
                    return view
            self.last_view = View("unknown", scope_signature=self.scope)
            return self.last_view

        self.last_observed_check_count = observed["total_selected"]
        if self.sale_submitted and self.sale_requested:
            expected = self.sale_requested["inventory"] - self.sale_requested["count"]
            if observed["total_selected"] == 0 and observed["inventory_count"] == expected:
                if committed_empty:
                    self.committed_empty_count = expected
                self.sold.update(self.verified)
                if self.target_speeds is not None:
                    self.target_speeds = frozenset(_substat_speed(item["substats"])
                                                  for key, item in self.index.targets.items() if key not in self.sold)
                self.verified.clear()
                self.sale_requested = None
                self.sale_submitted = False
                self.last_dialog = None
                self.last_observation = None

        previous = self.last_observation
        isolated = None
        if toggle_reference is None:
            unchanged = same_page(previous, observed, self.observation_frame, rgb, allow_toggle=False)
            if not unchanged and self.unstable_unchecked_box is not None:
                isolated = _isolated_unchecked_box(previous, observed, self.observation_frame, rgb,
                                                   None, None, self.unstable_unchecked_box)
        else:
            previous, previous_frame, target_box, selecting = toggle_reference
            unchanged = same_page(previous, observed, previous_frame, rgb)
            if not unchanged:
                isolated = _isolated_unchecked_box(previous, observed, previous_frame, rgb,
                                                   target_box, selecting, self.unstable_unchecked_box)
                if isolated is None:
                    self.last_view = View("unknown", scope_signature=self.scope)
                    return self.last_view
        if isolated is not None:
            if isolated != self.unstable_unchecked_box:
                self._record({"event": "unchecked_cell_omitted", "box": isolated})
            self.unstable_unchecked_box = isolated
            unchanged = True
        numeric_read = False
        if committed_empty:
            self.revision += 1
        elif unchanged and not refresh_numbers:
            old_by_box = {tuple(card["box"]): card for card in previous["cards"]}
            for current in observed["cards"]:
                box = tuple(current["box"])
                current["candidate_features"] = ({} if box == self.unstable_unchecked_box else
                                                 deepcopy(old_by_box[box]["candidate_features"]))
        else:
            observed = self._read_target_page(rgb)
            if observed["scene"] != "inventory":
                self.last_view = View("unknown", scope_signature=self.scope)
                return self.last_view
            numeric_read = True
            if not unchanged:
                self.revision += 1
                self.unstable_unchecked_box = None

        cards = []
        for item in observed["cards"]:
            features = item["candidate_features"]
            candidates = self._catalog_candidates(features)
            # Known retained selections may be OCR-dimmed after scrolling. Use
            # their already-verified visual evidence solely to retain the ID.
            if item["selected"]:
                if candidates:
                    if len(candidates) != 1 or candidates[0] not in self.verified:
                        candidates = []
                elif (self.verified and observed["total_selected"] == len(self.verified)
                      and not any(matches_candidate(entry, features) for entry in self._catalog_rows(features))):
                    x, y, right, bottom = item["box"]
                    pixels = rgb[y:bottom, x:right]
                    checked = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
                    candidates = [key for key, proof in self.verified.items()
                                  if _matches_verified_check(proof, item["box"], pixels, checked, self.revision)]
            key = candidates[0] if len(candidates) == 1 else None
            # A numeric prefilter on another unselected card can resemble a
            # target already retained offscreen. It is not proof the pending
            # target became unchecked; skip this uncertain occurrence.
            if not item["selected"] and key in self.verified:
                key = None
            cards.append(Card(key, tuple(item["box"]), bool(item["selected"]),
                              actionable=key is not None,
                              reason="" if key else "unmatched_or_ambiguous_numeric_prefilter",
                              scroll_print=_scroll_print(features)))
        if numeric_read:
            self.numeric_frame = rgb
            self.numeric_keys = {c.box: c.key for c in cards if c.key and not c.selected}
        self.last_observation = observed
        self.observation_frame = rgb
        self.last_view = View("inventory", tuple(cards), observed["total_selected"],
                              observed["inventory_count"], str(self.revision),
                              end_of_list=committed_empty, scope_signature=self.scope)
        return self.last_view

    def _click(self, x, y):
        if self.cancelled():
            return False
        self.last_observed_check_count = None
        return self.device.tap(int(x), int(y), delay=.25) is True

    @staticmethod
    def _checked_boxes(view):
        return {item.box for item in view.cards if item.selected}

    def _selection_transition(self, before, after, box, select):
        if (after.state != "inventory" or after.page_signature != before.page_signature
                or after.inventory_count != before.inventory_count):
            return "unknown"
        prior, now = self._checked_boxes(before), self._checked_boxes(after)
        expected = prior | {box} if select else prior - {box}
        if now == expected and after.selected_count == before.selected_count + (1 if select else -1):
            return "changed"
        if now == prior and after.selected_count == before.selected_count:
            return "unchanged"
        return "inconsistent"

    def _settle_toggle(self, before, before_frame, box, select):
        """Only observe after an input. Never click again to test delivery."""
        states = []
        reference = (self.last_observation, before_frame, box, select)
        max_reads = 4
        attempt = 0
        while attempt < max_reads:
            attempt += 1
            after = self.capture(toggle_reference=reference)
            state = self._selection_transition(before, after, box, select)
            if state == "unchanged":
                # A missed checkmark plus a stale numeric counter cannot prove
                # a no-op when the selection buttons or detail panel changed.
                for x1, y1, x2, y2 in ((360, 88, 645, 122), (740, 88, 792, 125),
                                        (875, 153, 1230, 530)):
                    difference = cv2.absdiff(before_frame[y1:y2, x1:x2], self.frame[y1:y2, x1:x2])
                    if max(cv2.mean(difference)[:3]) > 1:
                        state = "unknown"
                        break
            states.append(state)
            if state == "inconsistent":
                break
            if states[-2:] == ["changed", "changed"]:
                return "changed", after
            if (attempt == 4 and not select and state in ("unknown", "changed")
                    and self.last_observed_check_count == before.selected_count - 1):
                # A transient banner can hide a row while the header already
                # shows the restored count. Wait once for two complete frames.
                max_reads += 2
                time.sleep(1.2 if state == "unknown" else .12)
            elif attempt < max_reads:
                time.sleep(.12)
        if states == ["unchanged"] * 4:
            return "unchanged", after
        return "unknown", after

    def _selection_report(self, event, card, before, after, stage, *, point=None, evidence_frame=None):
        evidence = (self._save_frames("selection", before=evidence_frame, after=self.frame)
                    if evidence_frame is not None else {})
        self._record({"event": event, "candidate": card.key, "card_box": list(card.box),
                      "stage": stage, "count_before": before.selected_count,
                      "count_after": after.selected_count if after.state == "inventory" else None,
                      "checked_before": sorted(self._checked_boxes(before)),
                      "checked_after": sorted(self._checked_boxes(after)) if after.state == "inventory" else None,
                      "page_before": before.page_signature, "page_after": after.page_signature,
                      "point": point, "evidence": evidence})

    def click_card(self, card):
        if self.scanning_only:
            return False
        previous, previous_frame = self.last_view, self.frame
        before = self.capture()
        checks = [item.key for item in before.cards if item.selected]
        def record_precheck(reason, **details):
            self._record({"event": "card_precheck", "reason": reason, "candidate": card.key,
                          "box": card.box, "screen_count": self.last_observed_check_count,
                          "verified_ids": list(self.verified), "visible_check_ids": checks,
                          "page": before.page_signature, **details,
                          "evidence": self._save_frames("precheck", before=previous_frame,
                                                        after=self.frame)})

        if (not previous or previous.state != "inventory" or before.state != "inventory"
                or before.inventory_count != previous.inventory_count):
            record_precheck("inventory_changed")
            self.last_error = "입력 전 인벤토리 화면이나 위치가 달라 중지했습니다."
            return False
        if (before.selected_count != len(self.verified) or len(checks) != len(set(checks))
                or any(key not in self.verified for key in checks)
                or self._checked_boxes(before) != self._checked_boxes(previous)):
            record_precheck("existing_checks_changed")
            self.last_error = "입력 전 기존 체크를 대조할 수 없어 중지했습니다."
            return False
        if before.page_signature != previous.page_signature:
            record_precheck("unclicked_page_changed")
            raise SafeSelectionSkip("unclicked_candidate_unconfirmed", input_sent=False)
        at_box = [item for item in before.cards if item.box == card.box]
        if (card not in previous.cards or not card.actionable or card.selected or len(at_box) != 1
                or at_box[0].selected or card.key not in self.index.targets
                or card.key in self.verified or card.key in self.sold):
            record_precheck("candidate_state_changed")
            raise SafeSelectionSkip("unclicked_candidate_unconfirmed", input_sent=False)
        if at_box[0].key is not None and at_box[0].key != card.key:
            record_precheck("unclicked_candidate_id_changed", observed=at_box[0].key)
            raise SafeSelectionSkip("unclicked_candidate_unconfirmed", input_sent=False)
        # Anchor to the exact frame that produced the full-catalog match. A
        # page hash or a feature copied onto a later capture is not evidence.
        exact = (self.numeric_keys.get(card.box) == card.key and self.numeric_frame is not None
                 and _same_card_pixels(self.numeric_frame, self.frame, card.box))
        if not exact:
            # Keep the normal mosaic layout: changing its size measurably
            # affects number recognition. Only this candidate is being read
            # again; these readings must not replace the verified selections.
            checked_frame = self.frame
            fresh_grid = self.vision.read(checked_frame, read_numbers=True)
            target_card = next((c for c in fresh_grid["cards"] if tuple(c["box"]) == card.box
                                and not c["selected"]), None)
            features = target_card["candidate_features"] if target_card else {}
            if (fresh_grid["scene"] != "inventory" or not matches_candidate(self.index.targets[card.key], features)
                    or any(entry["id"] != card.key and matches_candidate(entry, features)
                           for entry in self._catalog_rows(features))):
                record_precheck("unclicked_candidate_unconfirmed", features=features)
                raise SafeSelectionSkip("unclicked_candidate_unconfirmed", input_sent=False)
            latest = self.capture()
            if latest != before:
                record_precheck("inventory_changed_during_read")
                raise SafeSelectionSkip("unclicked_candidate_unconfirmed", input_sent=False)
            if not (_same_card_pixels(checked_frame, self.frame, card.box)
                    or _same_card_with_portrait_glow(checked_frame, self.frame, card.box)):
                record_precheck("unclicked_candidate_print_changed")
                raise SafeSelectionSkip("unclicked_candidate_unconfirmed", input_sent=False)
        # The inventory box includes a portrait and a text column. Use the
        # portrait interior, away from the edge and neighbouring cards.
        x, y = card.box[0] + 45, card.box[1] + 48
        before_frame = self.frame
        self._selection_report("card_input", card, before, before, "select", point=(x, y))
        if not self._click(x, y):
            self.last_error = "장비 선택 입력 결과가 불확실합니다. 게임의 체크를 확인하세요."
            return False
        transition, after = self._settle_toggle(before, before_frame, card.box, True)
        self._selection_report("card_observed", card, before, after, transition,
                               evidence_frame=before_frame if transition == "unknown" else None)
        if transition == "unchanged":
            raise SafeSelectionSkip("candidate_unchanged_after_input")
        if transition != "changed":
            self.last_error = "클릭한 장비 한 개만 체크됐는지 확인할 수 없어 중지했습니다. 게임의 선택을 확인하세요."
            return False
        observed = self.last_observation
        observation = self.detail.read(self.frame, {"can_read_detail": observed["can_read_detail"]})
        match = self.index.match_detail(observation)
        dangerous = any(word in str(row.get("text", "")) for row in observation.get("ocr_records", [])
                        for word in ("장착중", "장착 중", "잠금"))
        if match.get("status") != "unique" or match.get("target_id") != card.key or dangerous:
            self._record({"event": "detail_check_failed", "candidate": card.key,
                          "reader_errors": observation.get("errors", []), "match": match,
                          "evidence": self._save_frames("rejected-detail", selected=self.frame)})
            # Only undo this exact just-verified toggle; never touch an earlier
            # selection or retry an uncertain click.
            fresh = self.capture()
            if self._selection_transition(before, fresh, card.box, True) == "changed":
                fresh_frame = self.frame
                self._selection_report("card_input", card, before, fresh, "undo", point=(x, y))
                undo_verified = False
                if self._click(x, y):
                    transition, undone = self._settle_toggle(fresh, fresh_frame, card.box, False)
                    self._selection_report("card_observed", card, fresh, undone, "undo_" + transition,
                                           evidence_frame=fresh_frame if transition != "changed" else None)
                    undo_verified = transition == "changed"
                self._record({"event": "rejected_detail", "candidate": card.key, "match": match,
                              "undo_verified": undo_verified})
                if undo_verified:
                    raise SafeSelectionSkip("detail_mismatch_selection_restored")
            self.last_error = "상세 옵션 대조 후 체크 복원을 확인하지 못했습니다. 게임의 선택을 확인하세요."
            return False
        left, top, right, bottom = card.box
        original_print = cv2.cvtColor(before_frame[top:bottom, left:right], cv2.COLOR_RGB2GRAY)
        self.verified[card.key] = {"observation": observation, "match": match,
                                   "column": left, "print": original_print, "checked_box": card.box,
                                   "checked_revision": self.revision,
                                   "checked_pixels": self.frame[top:bottom, left:right].copy()}
        self._record({"event": "detail_verified", "key": card.key,
                      "precision": match.get("enhancement_precision")})
        return True

    def scroll(self, one_row=False):
        # The runner requests a bottom probe immediately after validating a
        # stable frame. A successful probe always posts its own one-row input.
        current = self.last_view if one_row and self.last_view is not None else self.capture()
        return self._scroll_grid(current, one_row)

    def scroll_scan(self, one_row=False):
        current = self.scan_view if one_row and self.scan_view is not None else self.capture_scan()
        return self._scroll_grid(current, one_row)

    def _scroll_grid(self, current, one_row):
        if current.state != "inventory" or self.cancelled():
            return False
        # A WM_MOUSEWHEEL notch can advance about three rows. Calibrate on
        # single-notch moves before spending more than one on any page.
        measured = None
        if not one_row and self.last_wheel_notches == 1:
            measured = _grid_scroll_pixels(self.last_scroll_frame, self.frame)
            if measured is not None:
                # At the calibrated 1280x720 size rows repeat every 129 px;
                # one pixel accounts for raster rounding. Never round down a
                # larger movement or reduce the stride on a clamped last page.
                rows_per_notch = max(1, (measured - 1 + 128) // 129)
                self.wheel_rows = max(self.wheel_rows, rows_per_notch)
                self.wheel_samples += 1
        self.last_scroll_frame = self.frame
        self.last_wheel_notches = 0
        self.unstable_unchecked_box = None
        # Detector accepts complete card rectangles only. Group each horizontal
        # row with a small tolerance for per-column border detection jitter.
        row_columns = {}
        for card in sorted(current.cards, key=lambda item: item.box[1]):
            x, y = card.box[:2]
            row = next((top for top in row_columns if abs(top - y) <= 5), y)
            row_columns.setdefault(row, set()).add(x)
        complete_rows = sum(len(columns) == 4 for columns in row_columns.values())
        steps = 1 if one_row or self.wheel_samples < 2 else max(1, complete_rows // self.wheel_rows)
        self._record({"event": "scroll_request", "rows": steps, "complete_rows": complete_rows,
                      "confirming_end": one_row, "wheel_notches": steps,
                      "observed_travel_px": measured, "rows_per_notch": self.wheel_rows if self.wheel_samples else None})
        posted = 0
        try:
            for step in range(steps):
                if self.cancelled():
                    return False
                self.last_observed_check_count = None
                if not self.device.wheel_down_one(475, 385, delay=.10 if step + 1 < steps else .4):
                    raise OSError("입력 백엔드에서 휠 전송 실패를 반환했습니다.")
                posted += 1
        except OSError as error:
            self.last_error = f"게임 창에 휠 입력을 전달하지 못했습니다. {error}"
            self._record({"event": "wheel_post_failed", "detail": self.last_error, "posted": posted})
            return False
        self.last_wheel_notches = posted
        return True

    def rewind(self):
        # Historical protocol name: now deliberately NO input. The user
        # accepts misses and prioritizes avoiding wrong sales and repeat work.
        # Preserve the prepared/current viewport; never backtrack after sale.
        return self.capture().state == "inventory" and not self.cancelled()

    def open_sale(self):
        if self.scanning_only:
            return False
        view = self.capture()
        count = len(self.verified)
        if (view.state != "inventory" or not 1 <= count <= 20 or view.selected_count != count
                or self.sale_requested is not None):
            return False
        visible_checks = [card.key for card in view.cards if card.selected]
        if (len(visible_checks) != len(set(visible_checks))
                or any(key not in self.verified for key in visible_checks)):
            self.last_error = "판매 직전 화면에서 기존 체크와 일치하지 않는 장비가 확인되었습니다."
            return False
        self.sale_requested = {"count": count, "inventory": view.inventory_count,
                               "keys": list(self.verified)}
        self._record({"event": "open_sale", **self.sale_requested})
        return self._click(425, 105)

    def confirm_sale(self):
        if self.scanning_only:
            return False
        if self.sale_requested is None or self.sale_submitted:
            return False
        view = self.capture()
        if (view.state != "sale_confirm" or view.sale_count != self.sale_requested["count"]
                or not self.last_dialog or not self.last_dialog.get("confirm_box")):
            return False
        if self.output_dir:
            Image.fromarray(self.frame).save(self.output_dir / f"sale-{time.time_ns()}.png")
        box = self.last_dialog["confirm_box"]
        self._record({"event": "confirm_sale", "keys": list(self.verified),
                      "count": view.sale_count, "count_source": view.sale_count_source})
        self.sale_submitted = True
        return self._click((box[0]+box[2])/2, (box[1]+box[3])/2)
