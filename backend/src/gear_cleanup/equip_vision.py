"""Calibrated RGB reader for the Korean Epic Seven hero equipment screen.

All output positions use 1280x720 client coordinates. Screen recognition uses
icons, borders and control states. Only the displayed hero name uses text OCR.
"""
from functools import lru_cache
from hashlib import blake2s
import re

import cv2
import numpy as np
from PIL import Image

from .calibration import TEMPLATE_DIR, normalize_frame
from .live_vision import _read_set
from .reader import GearDetailReader


SLOT_CENTERS = dict(zip(
    ("Weapon", "Helmet", "Armor", "Necklace", "Ring", "Boots"),
    ((764, 107), (824, 107), (884, 107), (944, 107), (1002, 107), (1061, 107)),
))
CURRENT_SLOT_CENTERS = dict(zip(SLOT_CENTERS, (
    (95, 181), (194, 181), (291, 181), (95, 275), (194, 275), (291, 275),
)))
RESET_CENTER = (415, 669)
CHANGE_CENTER = (1115, 670)
_COLUMN_X = (739, 840, 941, 1042, 1143)
_GRID_TOP, _GRID_END = 246, 629
_POPUPS = {
    "sort_filter": ((6, (958, 133, 979, 151)), (7, (1210, 490, 1239, 507))),
    "set_filter": ((8, (95, 131, 113, 149)), (9, (701, 638, 715, 651))),
    "stat_filter": ((10, (627, 241, 648, 261)), (11, (1219, 517, 1239, 538))),
}


@lru_cache(maxsize=1)
def _atlas():
    with Image.open(TEMPLATE_DIR / "equip_anchors.png") as image:
        return np.asarray(image.convert("RGB"))


def _anchor(index, width, height):
    return _atlas()[index * 32:index * 32 + height, :width]


def _match(rgb, index, box):
    x, y, right, bottom = box
    template = _anchor(index, right - x, bottom - y)
    # Corners are partially translucent. Their strong edges survive changes
    # in the game art behind them. A dimmed whole screen must still fail.
    observed = rgb[y:bottom, x:right]
    expected = template.max(2) > 105
    if expected.sum() < 8:
        expected = np.ones(template.shape[:2], dtype=bool)
    err = np.abs(observed.astype(np.int16) - template)
    return float(err[expected].mean()) < 22 and float(err.mean()) < 28


def _slot(rgb):
    active = []
    for n, (slot, (x, _)) in enumerate(SLOT_CENTERS.items()):
        icon = rgb[91:121, x-14:x+14].min(2) > 175
        expected = _anchor(n, 28, 30).min(2) > 175
        # Slot glyphs keep their white silhouette on the highlighted tab.
        if (icon & expected).sum() < .72 * (icon | expected).sum():
            return None
        red, green, blue = np.median(rgb[128:131, x-4:x+5], axis=(0, 1))
        if green > 135 and blue > 175 and green - red > 55:
            active.append(slot)
    return active[0] if len(active) == 1 else None


def _popup(rgb):
    for state, corners in _POPUPS.items():
        corner_hits = [_match(rgb, n, box) for n, box in corners]
        if not all(corner_hits):
            if state != "stat_filter":
                continue
            if not corner_hits[1]:
                # The opposite corner can change too if the last row gets
                # selected. The two side rails stay visible in both themes.
                borders = (rgb[280:505,626:628].min(2),rgb[280:505,1239:1241].min(2))
                if not all((rail > 150).mean() > .9 for rail in borders):
                    continue
            # The top-left template overlaps the "All" row and changes
            # brightness once a specific stat is selected. Require the
            # unique highlighted stat and the aligned popup grid instead.
            from .equip_filters_ui import _selected_stat
            if _selected_stat(rgb) is None:
                continue
        if state != "stat_filter":
            return state
        # Main and substat share their menu. The opening control is white.
        fields = ((890, 213), (1064, 167), (1064, 212), (1223, 167), (1223, 212))
        highlighted = [i for i, (x, y) in enumerate(fields)
                       if rgb[y-2:y+3, x-2:x+3].min() > 208]
        if len(highlighted) != 1:
            return "unknown"
        return "main_filter" if highlighted == [0] else "sub_filter"
    return None


def _pending(rgb):
    dirty = []
    for name, (x, y) in zip(SLOT_CENTERS, ((392, 142), (490, 142), (589, 142),
                                            (392, 233), (490, 233), (589, 233))):
        tile = rgb[y:y+78, x:x+82]
        bright = (tile.max(2) > 135).mean()
        if bright > .085:
            dirty.append(name)
        elif bright > .025:
            # Transitional frame or an overlay on top of the staging area.
            return None
    return dirty


def _digest(data):
    return blake2s(data, digest_size=12).hexdigest()


def _red_enhancement_badge(rgb, x, y):
    """The +15 badge is red; use it solely to order inspection of a visible page."""
    badge = rgb[y-7:y+10, x+59:x+88]
    hsv = cv2.cvtColor(badge, cv2.COLOR_RGB2HSV)
    hue, saturation, value = cv2.split(hsv)
    red = ((hue <= 4) | (hue >= 176)) & (saturation > 140) & (value > 125)
    return bool(red.mean() >= .27)


def _cards(rgb):
    cards = []
    template = _anchor(12, 29, 2).astype(np.int16)
    for x in _COLUMN_X:
        strip = rgb[_GRID_TOP:_GRID_END, x+21:x+50].astype(np.int16)
        distances = (np.abs(strip[:-1] - template[0]).mean(axis=(1, 2))
                     + np.abs(strip[1:] - template[1]).mean(axis=(1, 2))) / 2
        # Locate each actual tile edge; the row may be between scroll stops.
        ys = np.flatnonzero(distances < 7)
        for group in np.split(ys, np.flatnonzero(np.diff(ys) > 2) + 1):
            if not len(group):
                continue
            y = int(group[np.argmin(distances[group])] + _GRID_TOP)
            if y + 88 > _GRID_END:
                continue
            art = rgb[y+14:y+80, x+12:x+80]
            # A horizontal edge alone can occur on a blank screen/popup.
            if np.percentile(art.max(2), 95) - np.percentile(art.max(2), 10) < 52:
                continue
            glow = rgb[y-5:y-2, x+13:x+48].astype(np.int16)
            yellow = (glow[:, :, 0] > 185) & (glow[:, :, 1] > 180)
            yellow &= glow[:, :, 0] - glow[:, :, 2] > 16
            # Hash the central item art (including its wearer if present).
            # The selection outline and animated margins are outside this box.
            key = _digest(cv2.resize(art, (22, 24), interpolation=cv2.INTER_AREA).tobytes())
            cards.append({"box": (x, y, x+90, min(y+114, _GRID_END)),
                          "center": (x+43, y+43), "key": key,
                          "enhance15_hint": _red_enhancement_badge(rgb, x, y),
                          "selected": bool(yellow.mean(axis=1).max() > .78),
                          "set": _read_set(rgb, x-2, y-4)})
    return sorted(cards, key=lambda c: (c["center"][1], c["center"][0]))


class EquipmentScreenReader:
    def __init__(self, detail_reader=None):
        self.detail_reader = detail_reader or GearDetailReader()
        self._last_name_crop = self._last_name = None

    def _name(self, rgb):
        header = rgb[85:117, 92:503]
        red, green, blue = header.transpose(2, 0, 1)
        stars = (red > 190) & (green > 90) & (blue < 85)
        positions = np.flatnonzero(stars.sum(0) >= 4)
        if not len(positions) or positions[0] < 10:
            return None
        name = header[:, :max(1, int(positions[0])-2)]
        key = _digest(name.tobytes())
        if key != self._last_name_crop:
            crop = cv2.resize(name, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
            crop = cv2.copyMakeBorder(crop, 4, 4, 8, 8, cv2.BORDER_REPLICATE)
            rows, _ = self.detail_reader._engine()(
                cv2.cvtColor(crop, cv2.COLOR_RGB2BGR), use_cls=False, use_det=False)
            self._last_name = None
            if rows and len(rows) == 1 and rows[0][1] >= .93:
                text = str(rows[0][0]).strip()
                if re.fullmatch(r"[가-힣A-Za-z0-9·]+(?: [가-힣A-Za-z0-9·]+)*", text):
                    self._last_name = text
            self._last_name_crop = key
        return self._last_name

    def read(self, frame):
        result = dict(state="unknown", hero=None, slot=None, cards=[],
                      dirty_slots=[], change_active=False, page_key=None)
        try:
            rgb, _ = normalize_frame(np.asarray(frame))
        except ValueError:
            return result
        slot = _slot(rgb)
        if not slot:
            return result
        result.update(slot=slot, hero=self._name(rgb))
        modal = _popup(rgb)
        if modal:
            result["state"] = modal
            return result
        green = np.median(rgb[681:687, 1050:1066], axis=(0, 1))
        change = bool(green[1] > 62 and green[1] - green[0] > 30)
        reset = (389, 651, 408, 678)
        pending = _pending(rgb)
        if pending is None or bool(pending) != change or not _match(rgb, 14 if change else 13, reset):
            return result
        cards = _cards(rgb)
        page = "|".join(f"{c['center']}:{c['key']}" for c in cards).encode()
        result.update(state="preview" if change else "ready", cards=cards, dirty_slots=pending,
                      change_active=change, page_key=_digest(page))
        return result
