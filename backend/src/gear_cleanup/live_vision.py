"""Inventory observations for a streaming gear runner, without game inputs.

The UI calibration is 1280x720. Unlike the original snapshot probe, rows may
be at any vertical offset and the final page may contain fewer than 16 cards.
Typed card features are used only to locate a prospective match. They never prove an item's ID,
lock/ownership status, or permission to dispose of it.
"""
from __future__ import annotations

from collections import Counter
from functools import lru_cache
from hashlib import sha256
import json
import re

import cv2
import numpy as np
from PIL import Image

from .calibration import TEMPLATE_DIR, _rgb, _score, _template
from .reader import GearDetailReader


GRID = (140, 143, 835, 720)
COLUMNS = (142, 314, 485, 657)
CARD_SIZE = (174, 122)
VALUE_CENTERS = (21, 44, 65, 86, 107)


def _checkmark(rgb, gray, x, y):
    score = _score(gray, "selected_check", x + 76, y + 45, padding=5)
    patch = rgb[y + 40:y + 77, x + 71:x + 112].astype(float)
    red, green, blue = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
    green_pixels = (green > 100) & (green > red * 1.25) & (green > blue * 1.35)
    return bool(score >= .86 and np.count_nonzero(green_pixels) >= 35)


def _has_framed_item(rgb, gray, x, y):
    """Recognize an occupied slot even when its equipment art is unfamiliar."""
    art = gray[y+27:y+60, x+12:x+67]
    if art.std() < 12 or _read_set(rgb, x, y) is None:
        return False
    # The left edge can reflect the next card's selection glow. The inner
    # corner must match at the row height independently of that glow.
    corner = _template("card_corner")[:, 1:]
    height, width = corner.shape
    area = gray[y+92:y+95+height, x+3:x+20]
    _, score, _, (dx, dy) = cv2.minMaxLoc(cv2.matchTemplate(area, corner, cv2.TM_CCOEFF_NORMED))
    patch = area[dy:dy+height, dx:dx+width]
    return score >= .94 and cv2.norm(patch, corner, cv2.NORM_L1) / corner.size <= 6


def _detect_cards(rgb, gray):
    """Find bottom-left card corners independently in each known column."""
    candidates = []
    for column, x in enumerate(COLUMNS):
        hits = []
        for name in ("card_corner", "card_corner_alt", "live_selected_corner"):
            template = _template(name)
            search = gray[GRID[1]:GRID[3], x + 1:x + 19]
            matrix = cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED)
            ys, xs = np.where(matrix >= .90)
            for sy, sx in zip(ys.tolist(), xs.tolist()):
                patch = search[sy:sy + template.shape[0], sx:sx + template.shape[1]]
                if np.mean(np.abs(patch.astype(float) - template.astype(float))) > 23:
                    continue
                y = sy + GRID[1] - 93
                if y < GRID[1] or y + CARD_SIZE[1] > GRID[3]:
                    continue
                hits.append((float(matrix[sy, sx]), y))
        # Non-maximum suppression of neighbouring pixel alignments, not items.
        picked = []
        for score, y in sorted(hits, reverse=True):
            if all(abs(y - other) > 70 for other in picked):
                picked.append(y)
        # A checked card's outer glow covers up to three pixels of its
        # neighbour. Verify the unoccluded corner at the known row height.
        if column:
            corner = _template("card_corner")[:, 1:]
            for neighbour in candidates:
                left, y = neighbour["box"][:2]
                if (left != COLUMNS[column - 1] or not neighbour["selected"]
                        or any(abs(y - top) <= 5 for top in picked)):
                    continue
                row = gray[y+93:y+93+corner.shape[0], x+3:x+20]
                scores = cv2.matchTemplate(row, corner, cv2.TM_CCOEFF_NORMED)
                _, score, _, (offset, _) = cv2.minMaxLoc(scores)
                patch = row[:, offset:offset+corner.shape[1]]
                if score >= .94 and cv2.norm(patch, corner, cv2.NORM_L1) / corner.size <= 10:
                    picked.append(y)
        for y in picked:
            candidates.append({"box": [x, y, x + CARD_SIZE[0], y + CARD_SIZE[1]],
                               "selected": _checkmark(rgb, gray, x, y)})
    # A bright background can wash out a card's translucent bottom corner.
    # Recover a missing cell only on an observed row, with independent evidence
    # from its artwork or framed set emblem, and its printed score.
    rows = {}
    for card in sorted(candidates, key=lambda c: c["box"][1]):
        x, y = card["box"][:2]
        top = next((top for top in rows if abs(y - top) <= 4), y)
        rows.setdefault(top, {})[x] = y
    for columns in rows.values():
        if len(columns) < 2:
            continue
        y = int(np.median(list(columns.values())))
        for x in COLUMNS:
            if x in columns or not (_read_slot(rgb, x, y) or _has_framed_item(rgb, gray, x, y)):
                continue
            card = {"box": [x, y, x + CARD_SIZE[0], y + CARD_SIZE[1]],
                    "selected": _checkmark(rgb, gray, x, y)}
            if _align_score_label(rgb, card):
                candidates.append(card)
    candidates.sort(key=lambda card: (round(card["box"][1] / 5), card["box"][0]))
    return candidates


def _visual_key(rgb, box):
    """Brightness-insensitive perceptual token, not a unique gear identity.

    The checkmark and card border are excluded. Identical-looking copies
    deliberately share this token; callers must still keep each occurrence.
    """
    x, y, _, _ = box
    crop = cv2.cvtColor(rgb[y + 17:y + 113, x + 10:x + 165], cv2.COLOR_RGB2GRAY)
    crop = crop.copy()
    crop[23:62, 61:105] = 0
    reduced = cv2.resize(crop, (33, 24), interpolation=cv2.INTER_AREA)
    bits = reduced[:, 1:] > reduced[:, :-1]
    return np.packbits(bits).tobytes().hex()


def _align_score_label(rgb, card):
    """Anchor a complete card to its printed score when the corner is one pixel off."""
    x, y, right, bottom = card["box"]
    # Selecting a card halves the RGB values. Both renderings retain the same
    # gold numerals, even when the highlighted corner template shifts a pixel.
    area = rgb[y + 90:y + 114, x + 20:x + 70].astype(np.int16)
    if card["selected"]:
        area *= 2
    r, g, b = cv2.split(area)
    gold = ((r > 140) & (g > 110) & (r - b > 70) & (g - b > 60)).astype(np.uint8)
    parts = cv2.connectedComponentsWithStats(gold)[2][1:]
    glyphs = [top for _, top, width, height, size in parts
              if 2 <= width <= 12 and 11 <= height <= 15 and 10 <= size <= 130]
    if 1 <= len(glyphs) <= 3:
        dy = int(min(glyphs)) - 4  # glyphs start 94 pixels below the card top
        if abs(dy) <= 1 and GRID[1] <= y + dy and bottom + dy <= GRID[3]:
            card["box"] = [x, y + dy, right, bottom + dy]
            return True
    return False


def visual_distance(first, second):
    """Number of changed perceptual bits (0..768); for motion detection only."""
    if not isinstance(first, str) or not isinstance(second, str):
        return 768
    try:
        a, b = bytes.fromhex(first), bytes.fromhex(second)
    except ValueError:
        return 768
    if len(a) != 96 or len(b) != 96:
        return 768
    return sum((x ^ y).bit_count() for x, y in zip(a, b))


def same_visible_page(first, second, tolerance=12):
    """Conservative no-motion check for two observations, including duplicates.

    Unknown scenes/counters and empty grids never establish the end of a list.
    This ignores the selected flags, which change without a scroll.
    """
    if first.get("scene") != "inventory" or second.get("scene") != "inventory":
        return False
    cards1, cards2 = first.get("cards", []), second.get("cards", [])
    if not cards1 or len(cards1) != len(cards2):
        return False
    if first.get("inventory_count") is None or first.get("inventory_count") != second.get("inventory_count"):
        return False
    for a, b in zip(cards1, cards2):
        if max(abs(x - y) for x, y in zip(a["box"], b["box"])) > 2:
            return False
        # The selected-card scrim changes near-equal grayscale ranks after
        # quantization. Its observed checkmark gives an explicit reason for
        # allowing a slightly larger perceptual difference on that card only.
        allowed = max(tolerance, 40) if a["selected"] != b["selected"] else tolerance
        if visual_distance(a["visual_key"], b["visual_key"]) > allowed:
            return False
    return True


def _parse_numeric(text):
    text = re.sub(r"\s+", "", text)
    if not re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)%?", text):
        return None
    value = int(text.rstrip("%").replace(",", ""))
    percent = text.endswith("%")
    if value <= 0 or value > (200 if percent else 10000):
        return None
    return {"value": value, "percent": percent}


# Native-size artwork and emblems from the calibrated inventory. Unrepresented
# artwork is deliberately skipped. Reference strips are ordered by these labels.
SET_LABELS = ("AttackSet", "DefenseSet", "HealthSet", "SpeedSet", "CriticalSet",
              "DestructionSet", "HitSet", "ResistSet", "LifestealSet", "CounterSet",
              "UnitySet", "ImmunitySet", "RageSet", "PenetrationSet", "RevengeSet", "InjurySet",
              "FervorSet", "ResistSet", "WeakeningSet", "RiposteSet", "WarfareSet", "PenetrationSet",
              "PursuitSet", "DestructionSet", "ReversalSet", "TorrentSet", "ProtectionSet")
SLOT_LABELS = ("Weapon", "Armor", "Helmet", "Weapon", "Armor", "Helmet",
               "Weapon", "Armor", "Ring", "Boots", "Necklace", "Helmet",
               "Necklace", "Helmet", "Ring", "Necklace", "Ring", "Helmet",
               "Necklace", "Ring", "Necklace", "Helmet",
               "Necklace", "Weapon", "Weapon", "Necklace", "Ring",
               "Armor", "Armor", "Armor", "Ring", "Helmet", "Necklace", "Weapon",
              "Armor", "Ring", "Ring", "Armor", "Necklace", "Weapon", "Armor", "Necklace", "Boots")
EXTRA_SLOT_LABELS = ("Armor", "Weapon", "Necklace", "Helmet", "Ring",
                     "Boots", "Boots", "Boots", "Boots", "Boots")
EXTRA_SET_LABELS = ("DefenseSet", "UnitySet")
STAT_LABELS = ("Attack", "Health", "Defense", "Speed", "CriticalHitChancePercent",
               "CriticalHitDamagePercent", "EffectivenessPercent", "EffectResistancePercent")


@lru_cache(maxsize=None)
def _reference_strip(name, count, mode="RGB"):
    with Image.open(TEMPLATE_DIR / (name + ".png")) as image:
        strip = np.asarray(image.convert(mode))
    return np.hsplit(strip, count)


def _unique_icon(region, templates, labels, minimum, margin):
    # Consider distinct labels, since several weapon/armor families share a slot.
    scores = {}
    for label, template in zip(labels, templates):
        score = cv2.minMaxLoc(cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED))[1]
        scores[label] = max(scores.get(label, -1), score)
    best, second = sorted(scores, key=scores.get, reverse=True)[:2]
    if scores[best] >= minimum and scores[best] - scores[second] >= margin:
        return best
    return None


def _stat_shape(region):
    gray = cv2.cvtColor(region, cv2.COLOR_RGB2GRAY) if region.ndim == 3 else region
    low, high = np.percentile(gray, (12, 96))
    if high - low < 22:
        return None
    mask = np.uint8(gray > low + .43 * (high - low)) * 255
    # Adjacent digits and the next row can contribute a tiny clipped stroke.
    # Keep detached parts of the actual icon (e.g. the center of a shield).
    _, labels, parts, _ = cv2.connectedComponentsWithStats(mask)
    height, width = mask.shape
    for index, (x, y, w, h, area) in enumerate(parts[1:], start=1):
        if area <= 3 and (x == 0 or y == 0 or x + w == width or y + h == height):
            mask[labels == index] = 0
    ys, xs = np.where(mask)
    if not xs.size:
        return None
    cut = mask[ys.min():ys.max()+1, xs.min():xs.max()+1]
    if min(cut.shape) < 8 or cut.shape[0] > 22 or cut.shape[1] > 20:
        return None
    return cv2.resize(cut, (24, 24), interpolation=cv2.INTER_AREA).astype(np.float32)


@lru_cache(maxsize=1)
def _stat_bank():
    bank = np.stack([g[:, :, 0].flatten() for g in _reference_strip("inventory_stat_glyphs", 8)]).astype(np.float32)
    return bank / np.linalg.norm(bank, axis=1, keepdims=True)


def _coarse_stat_glyph(rgb, x, y):
    region = rgb[y-12:y+12, x+98:x+120]
    shape = _stat_shape(region)
    if shape is None:
        return None
    scores = _stat_bank() @ (shape.flatten() / np.linalg.norm(shape))
    first, second = np.argsort(scores)[-2:][::-1]
    if scores[first] < .86 or scores[first] - scores[second] < .085:
        # Glyph strokes are neutral gray. The weakest RGB channel suppresses
        # coloured light behind a cell without moving or redrawing its strokes.
        # Both views must identify the same symbol; require a distinct, strong
        # match in this second view before using an uncertain luminance reading.
        neutral = _stat_shape(region.min(axis=2))
        if neutral is None:
            return None
        neutral_scores = _stat_bank() @ (neutral.flatten() / np.linalg.norm(neutral))
        best, runner_up = np.argsort(neutral_scores)[-2:][::-1]
        if best != first:
            return None
        if neutral_scores[best] < .91 or neutral_scores[best] - neutral_scores[runner_up] < .085:
            # Binary outlines can include the clipped edge of the next row or
            # lose a fine antialiased stroke. Verify the intact grayscale glyph
            # at half-pixel offsets against all eight independent references.
            strokes = cv2.resize(region.min(axis=2), None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
            references = _reference_strip("inventory_stat_strokes_2x", len(STAT_LABELS), "L")
            if _unique_icon(strokes, references, STAT_LABELS, .975, .15) != STAT_LABELS[first]:
                return None
    return STAT_LABELS[first]


def _edges(gray):
    gray = gray.astype(np.float32)
    return gray - cv2.GaussianBlur(gray, (0, 0), 1.3)


@lru_cache(maxsize=1)
def _stat_edges():
    return [_edges(t) for t in _reference_strip("inventory_stat_strokes_2x", len(STAT_LABELS), "L")]


def _stat_glyph(rgb, x, y):
    glyph = _coarse_stat_glyph(rgb, x, y)
    if glyph is not None:
        return glyph
    # Adjacent rows can leave a bright stroke in the outer border of the
    # normal binary crop. Identify the central shape, then verify both the
    # complete glyph and its high-frequency strokes against all eight icons.
    # Keep the native alignment when it is legible. If the crop clips a
    # stroke, try the two neighboring offsets and reject competing readings.
    outlines = {}
    for offset in (0, -2, 2):
        center = rgb[y-9+offset:y+9+offset, x+98:x+120].min(axis=2)
        shape = _stat_shape(center)
        if shape is None:
            continue
        scores = _stat_bank() @ (shape.flatten() / np.linalg.norm(shape))
        best, second = np.argsort(scores)[-2:][::-1]
        if scores[best] >= .82 and scores[best] - scores[second] >= .15:
            name = STAT_LABELS[best]
            outlines[name] = max(scores[best], outlines.get(name, 0))
            if offset == 0:
                break
    if len(outlines) != 1:
        return None
    label, shape_score = next(iter(outlines.items()))
    region = rgb[y-15:y+15, x+96:x+122].min(axis=2)
    templates = _reference_strip("inventory_stat_strokes_2x", len(STAT_LABELS), "L")
    for scale in (2.0, 1.8):  # Substat and larger main-stat glyphs.
        scaled = cv2.resize(region, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        if (_unique_icon(scaled, templates, STAT_LABELS, .955, .30) == label
                and _unique_icon(_edges(scaled), _stat_edges(), STAT_LABELS, .88, .34) == label):
            return label
        # Resistance and defense have similar silhouettes. A bright backdrop
        # can narrow their grayscale margin even when the inner strokes agree.
        if (label == "EffectResistancePercent" and shape_score >= .95
                and _unique_icon(scaled, templates, STAT_LABELS, .99, .25) == label
                and _unique_icon(_edges(scaled), _stat_edges(), STAT_LABELS, .96, .45) == label):
            return label
        if scale == 2.0:
            # A scrolled row can render at a quarter-pixel vertical offset.
            # Check that phase at the same size, requiring stronger matches.
            shifted = cv2.warpAffine(scaled, np.float32([[1, 0, 0], [0, 1, .5]]),
                                     (scaled.shape[1], scaled.shape[0]),
                                     flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
            if (_unique_icon(shifted, templates, STAT_LABELS, .97, .35) == label
                    and _unique_icon(_edges(shifted), _stat_edges(), STAT_LABELS, .94, .45) == label):
                return label
    return None


def _typed_stat(rgb, x, y, number):
    if number is None:
        return None
    kind = _stat_glyph(rgb, x, y)
    if kind is None:
        return None
    if number["percent"] and kind in ("Attack", "Health", "Defense"):
        kind += "Percent"
    if number["percent"] != kind.endswith("Percent"):
        return None
    return {**number, "type": kind}


def _read_slot(rgb, x, y):
    art = rgb[y+27:y+60, x+12:x+67]
    templates = _reference_strip("inventory_slot_art", len(SLOT_LABELS))
    slot = _unique_icon(art, templates, SLOT_LABELS, .91, .08)
    if slot is not None:
        return slot
    # These level-85 families share item art across sets. Compare their portrait
    # interior against all slots, without using the set emblem or the target list.
    extra = _reference_strip("inventory_slot_art_extra", len(EXTRA_SLOT_LABELS))
    return _unique_icon(art, templates + extra, SLOT_LABELS + EXTRA_SLOT_LABELS, .94, .10)


@lru_cache(maxsize=1)
def _set_glyphs_2x():
    return [cv2.resize(icon, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
            for icon in _reference_strip("inventory_set_glyphs", len(SET_LABELS))]


def _read_set(rgb, x, y):
    badge = rgb[y+57:y+91, x+61:x+95]
    name = _unique_icon(badge, _reference_strip("inventory_set_glyphs", len(SET_LABELS)),
                        SET_LABELS, .84, .12)
    if name is not None:
        return name
    # The same glyph can move by half a pixel after scrolling. Compare the
    # entire emblem at those offsets and require a clear lead over other sets.
    enlarged = cv2.resize(badge, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    name = _unique_icon(enlarged, _set_glyphs_2x(), SET_LABELS, .93, .20)
    if name is not None:
        return name
    templates = _reference_strip("inventory_set_glyphs", len(SET_LABELS))
    extra = _reference_strip("inventory_set_glyphs_extra", len(EXTRA_SET_LABELS))
    return _unique_icon(badge, templates + extra, SET_LABELS + EXTRA_SET_LABELS, .95, .12)


def _read_card_icons(rgb, card):
    x, y = card["box"][:2]
    obs = card["candidate_features"]
    obs["set"] = _read_set(rgb, x, y)
    obs["slot"] = _read_slot(rgb, x, y)
    lines = [_typed_stat(rgb, x, y + center, number)
             for center, number in zip(VALUE_CENTERS, [obs["main"], *obs["substats"]])]
    obs["main"], obs["substats"] = lines[0], lines[1:]


def matches_candidate(item, features):
    """Require identified slot, set, main and every printed substat before clicking."""
    if not isinstance(item, dict) or not isinstance(features, dict):
        return False
    item = item.get("identity", item)
    if features.get("slot") is None or features["slot"] != item.get("slot", item.get("gear")):
        return False
    if features.get("set") is None or features["set"] != item.get("set"):
        return False
    if features.get("level") is not None and features["level"] != item.get("level"):
        return False
    main = features.get("main")
    saved_main = item.get("main", {})
    if not main or not main.get("type") or main["type"] != item.get("main_type", saved_main.get("type")):
        return False
    bounds = item.get("main_value_range")
    if bounds is not None:
        if not bounds[0] <= main["value"] <= bounds[1]:
            return False
    elif main["value"] != saved_main.get("value"):
        return False
    observed = features.get("substats", [])
    three_lines = (len(observed) == 3 and features.get("empty_fourth_row") is True
                   and item.get("rarity", item.get("rank")) == "Heroic")
    if (len(observed) != 4 and not three_lines) or any(not stat or not stat.get("type") for stat in observed):
        return False
    if len({stat["type"] for stat in observed}) != len(observed):
        return False
    expected = item.get("substats", [])
    return Counter((s["type"], s["value"]) for s in observed) == Counter(
        (s.get("type"), s.get("value")) for s in expected if isinstance(s, dict))


class LiveInventoryReader:
    """Read dynamic rows and counters; local OCR, no device APIs or input."""

    def __init__(self, detail_reader=None, *, numeric_threshold=.97):
        self.detail_reader = detail_reader or GearDetailReader()
        self.numeric_threshold = numeric_threshold

    def _ocr(self, image):
        records, _ = self.detail_reader._engine()(cv2.cvtColor(image, cv2.COLOR_RGB2BGR), use_cls=False)
        return [{"text": text, "confidence": float(confidence),
                 "center": np.mean(np.asarray(polygon), axis=0).tolist()}
                for polygon, text, confidence in records or []]

    def _read_number_line(self, rgb, x, y, *, expected=None):
        # A detector can miss an isolated digit in the dense mosaic. Read its
        # entire numeric cell (including any percent sign) in both forms.
        cell = rgb[y-9:y+10, x+118:x+171]
        gray = cv2.cvtColor(cell, cv2.COLOR_RGB2GRAY)
        if int(gray.max()) - int(gray.min()) < 22:
            return None
        _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
        def recognize(source):
            padded = cv2.copyMakeBorder(source, 3, 3, 3, 3, cv2.BORDER_CONSTANT)
            enlarged = cv2.resize(padded, None, fx=3, fy=3)
            records, _ = self.detail_reader._engine()(enlarged, use_det=False, use_cls=False)
            if len(records or []) != 1:
                return None, 0
            return _parse_numeric(records[0][0]), records[0][1]

        value, confidence = recognize(cv2.cvtColor(cell, cv2.COLOR_RGB2BGR))
        check_percent = expected is not None and expected["percent"]
        if not check_percent and (not value or confidence < self.numeric_threshold):
            return None
        mask = cv2.cvtColor(binary, cv2.COLOR_GRAY2BGR)
        mask_value, mask_confidence = recognize(mask)
        if (value and value == mask_value
                and min(confidence, mask_confidence) >= self.numeric_threshold):
            return value
        if check_percent:
            # A confident disagreement with the mosaic vetoes a retry.
            for reading, certainty in ((value, confidence), (mask_value, mask_confidence)):
                if certainty >= self.numeric_threshold and reading != expected:
                    return None
            if self._confirm_percent_parts(gray, binary, expected["value"]):
                return expected
        if not value or confidence < self.numeric_threshold or value != mask_value:
            return None
        # Empty margins can make the recognizer uncertain about a % suffix.
        # Retry only agreeing full-cell readings. Keep the entire printed
        # line as a unit, and require clear margins around all foreground.
        left, top, width, height = cv2.boundingRect(binary)
        if (not value["percent"] or not 1 <= left <= 7 or top < 1
                or not 10 <= height <= 16 or left + width >= cell.shape[1]
                or top + height >= cell.shape[0]):
            return None
        ink = np.s_[top:top+height, left:left+width]
        contrast = cv2.normalize(gray, None, 0, 255, cv2.NORM_MINMAX)
        for source in (mask[ink], cv2.cvtColor(contrast[ink], cv2.COLOR_GRAY2BGR)):
            cropped_value, confidence = recognize(source)
            if cropped_value != value or confidence < self.numeric_threshold:
                return None
        return value

    def _confirm_percent_parts(self, gray, mask, expected):
        """Verify both the numeral and the percent sign from their own pixels."""
        parts = sorted(cv2.connectedComponentsWithStats(mask)[2][1:].tolist())
        text = str(expected)
        if not 1 <= len(text) <= 2 or len(parts) != len(text) + 3:
            return False
        digits, sign = parts[:-3], parts[-3:]
        if not (1 <= digits[0][0] <= 7 and
                all(3 <= w <= 12 and 10 <= h <= 15 for _, _, w, h, _ in digits) and
                digits[-1][0] + digits[-1][2] <= sign[0][0]):
            return False
        for marks, wanted in ((digits, text), (sign, "%")):
            left = min(x for x, y, w, h, size in marks)
            top = min(y for x, y, w, h, size in marks)
            right = max(x+w for x, y, w, h, size in marks)
            bottom = max(y+h for x, y, w, h, size in marks)
            if top < 1 or bottom >= gray.shape[0] or right >= gray.shape[1]:
                return False
            for source in (gray, mask):
                ink = cv2.normalize(source[top:bottom, left:right], None, 0, 255, cv2.NORM_MINMAX)
                padded = cv2.copyMakeBorder(ink, 3, 3, 3, 3, cv2.BORDER_CONSTANT)
                scaled = cv2.resize(padded, None, fx=3, fy=3)
                rows, _ = self.detail_reader._engine()(cv2.cvtColor(scaled, cv2.COLOR_GRAY2BGR),
                                                       use_det=False, use_cls=False)
                if len(rows or []) != 1 or rows[0][0] != wanted or rows[0][1] < self.numeric_threshold:
                    return False
        return True

    def _read_speed_digits(self, rgb, x, y):
        """Read a complete one- or two-digit speed value in two renderings."""
        cell = rgb[y-10:y+11, x+118:x+169]
        gray = cv2.cvtColor(cell, cv2.COLOR_RGB2GRAY)
        _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
        _, _, parts, _ = cv2.connectedComponentsWithStats(mask)
        digits = parts[1:]
        if len(digits) not in (1, 2):
            return None
        if any(not (1 <= top <= 5 and 3 <= w <= 12 and 11 <= h <= 15 and area >= 12)
               for _, top, w, h, area in digits):
            return None
        left, top, width, height = cv2.boundingRect(mask)
        if not 1 <= left <= 6 or width > 23:
            return None
        # A dim trailing digit can fall below the threshold used for the crop.
        # Check the rest of the original cell for strokes before trusting it.
        strokes = gray.astype(np.int16) - cv2.GaussianBlur(gray, (5, 5), 1.1)
        if strokes[top:top+height, left+width+1:].max() > 8:
            return None
        text = None
        for source, pad in ((cv2.cvtColor(cell, cv2.COLOR_RGB2BGR), 2),
                            (cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR), 5)):
            crop = source[top:top+height, left:left+width]
            padded = cv2.copyMakeBorder(crop, pad, pad, pad, pad, cv2.BORDER_CONSTANT)
            records, _ = self.detail_reader._engine()(cv2.resize(padded, None, fx=3, fy=3),
                                                      use_det=False, use_cls=False)
            if len(records or []) != 1:
                return None
            reading, confidence = records[0]
            if (confidence < max(.99, self.numeric_threshold) or not re.fullmatch(r"[1-9][0-9]?", reading)
                    or len(reading) != len(digits) or text is not None and text != reading):
                return None
            text = reading
        return int(text)

    def _outside_target_speeds(self, rgb, cards, target_speeds):
        """Discard a page only when each card independently excludes all target speeds."""
        if not cards or not target_speeds or any(card["selected"] for card in cards):
            return False
        # Test both ends early. On a descending page either end often identifies
        # an eligible card, avoiding extra work. No unseen value is inferred.
        for card in (cards[0], *reversed(cards[1:])):
            x, y = card["box"][:2]
            glyphs = [_stat_glyph(rgb, x, y + center) for center in VALUE_CENTERS[1:]]
            if "Speed" not in glyphs:
                if None in glyphs or 0 in target_speeds:
                    return False
                continue
            if glyphs.count("Speed") != 1:
                return False
            if target_speeds == {0}:
                continue
            center = VALUE_CENTERS[1 + glyphs.index("Speed")]
            speed = self._read_speed_digits(rgb, x, y + center)
            if speed is None or speed in target_speeds:
                return False
        return True

    def _read_selected_digits(self, cell):
        """Read intact gold digits between the gray brackets of the check counter."""
        channels = cell.astype(np.int16)
        red, green, blue = cv2.split(channels)
        gold = np.uint8((red > 180) & (green > 140) & (blue < 160) & (green - blue > 47)) * 255
        gray = np.uint8((channels.min(axis=2) > 99) & (np.ptp(channels, axis=2) < 35))
        _, _, marks, _ = cv2.connectedComponentsWithStats(gray)
        brackets = sorted((x, x+w) for x, y, w, h, area in marks[1:]
                          if 6 <= y <= 8 and 3 <= w <= 6 and 18 <= h <= 20 and area >= 20)
        _, _, pieces, _ = cv2.connectedComponentsWithStats(gold)
        digits = sorted(pieces[1:].tolist())
        if (len(brackets) != 2 or not digits
                or brackets[0][0] == 0 or brackets[1][1] == cell.shape[1]):
            return None
        if any(not (6 <= y <= 8 and 5 <= w <= 16 and 18 <= h <= 21 and area >= 40)
               for x, y, w, h, area in digits):
            return None
        x, y, w, h = cv2.boundingRect(gold)
        if not (2 <= x - brackets[0][1] <= 8 and 2 <= brackets[1][0] - (x+w) <= 8):
            return None
        if any(not 1 <= right[0] - (left[0]+left[2]) <= 9 for left, right in zip(digits, digits[1:])):
            return None

        # A whole-line recognizer can collapse repeated digits in long counts.
        # Verify each intact component in both its original and binary form.
        number = ""
        for x, y, w, h, _ in digits:
            color = cv2.cvtColor(cell[y:y+h, x:x+w], cv2.COLOR_RGB2BGR)
            mask = cv2.cvtColor(gold[y:y+h, x:x+w], cv2.COLOR_GRAY2BGR)
            readings = []
            for source in (color, mask):
                padded = cv2.copyMakeBorder(source, 4, 4, 4, 4, cv2.BORDER_CONSTANT)
                rows, _ = self.detail_reader._engine()(cv2.resize(padded, None, fx=3, fy=3),
                                                       use_det=False, use_cls=False)
                if len(rows or []) != 1:
                    return None
                text, confidence = rows[0]
                if confidence < self.numeric_threshold or not re.fullmatch(r"[0-9]", text):
                    return None
                readings.append(text)
            if readings[0] != readings[1]:
                return None
            number += readings[0]
        if len(number) > 1 and number.startswith("0"):
            return None
        return int(number)

    def _read_counters(self, rgb):
        # These are tightly calibrated single text lines. Detection splits the
        # inventory fraction into overlapping fragments, so recognize its
        # bounded line directly. Unlike the detail's wide blank fields, there
        # is no icon and little empty space inside these crops.
        patch = cv2.resize(rgb[96:119, 1015:1120], None, fx=3, fy=3)
        records, _ = self.detail_reader._engine()(
            cv2.cvtColor(patch, cv2.COLOR_RGB2BGR), use_det=False, use_cls=False)
        count = capacity = None
        if len(records or []) == 1 and records[0][1] >= .94:
            match = re.fullmatch(r"([0-9]{1,5})/([0-9]{1,5})", re.sub(r"\s+", "", records[0][0]))
            if match:
                parsed, limit = map(int, match.groups())
                if parsed <= 10000 and limit > 0:
                    count, capacity = parsed, limit
        # The right bracket stays at x=774. The left bracket moves toward the
        # extract button as the count grows. Read the entire space between controls.
        total = self._read_selected_digits(rgb[88:125, 650:792])
        if total is not None and count is not None and total > count:
            return None, None, None
        return total, count, capacity

    def _read_cards(self, rgb, cards):
        if not cards:
            return
        # Place only the numeric value columns in a mosaic. Icon strokes
        # resemble 1/2/4 and must not be fed to numeric OCR as leading digits.
        tile_w, tile_h, columns = 142, 240, 4
        canvas = np.zeros((((len(cards) + columns - 1) // columns) * tile_h,
                           columns * tile_w, 3), dtype=np.uint8)
        for index, card in enumerate(cards):
            x, y, _, _ = card["box"]
            values = rgb[y + 8:y + 118, x + 119:x + 173]
            patch = cv2.resize(values, None, fx=2, fy=2)
            tx, ty = (index % columns) * tile_w + 12, (index // columns) * tile_h + 10
            canvas[ty:ty + patch.shape[0], tx:tx + patch.shape[1]] = patch
            card["candidate_features"] = {"main": None, "substats": [None] * 4,
                                           "prefilter_only": True}
        rows = self._ocr(canvas)
        readings = {}
        for row in rows:
            cx, cy = row["center"]
            column, line = int(cx // tile_w), int(cy // tile_h)
            index = line * columns + column
            if index >= len(cards):
                continue
            value = _parse_numeric(row["text"])
            relative_y = ((cy % tile_h) - 10) / 2 + 8
            slot = min(range(5), key=lambda p: abs(relative_y - VALUE_CENTERS[p]))
            if abs(relative_y - VALUE_CENTERS[slot]) > 7:
                continue
            readings.setdefault((index, slot), []).append((value, row["confidence"]))
        for index, card in enumerate(cards):
            x, y = card["box"][:2]
            features = card["candidate_features"]
            for slot, center in enumerate(VALUE_CENTERS):
                records = readings.get((index, slot), [])
                if len(records) > 1:
                    continue
                value, confidence = records[0] if records else (None, 0)
                if confidence < self.numeric_threshold or not value:
                    reread = self._read_number_line(rgb, x, y + center, expected=value)
                    if reread is None and slot and (not records or value) and _stat_glyph(rgb, x, y + center) == "Speed":
                        # An omitted or faint speed digit can still be legible.
                        # Independently read its intact strokes in color and binary.
                        speed = self._read_speed_digits(rgb, x, y + center)
                        if speed is not None:
                            reread = {"value": speed, "percent": False}
                    if value and value != reread:
                        continue
                    value = reread
                if slot == 0:
                    features["main"] = value
                else:
                    features["substats"][slot - 1] = value
            _read_card_icons(rgb, card)
            # Heroic gear can genuinely have three lines. A failed glyph or OCR
            # by itself cannot distinguish that from a damaged fourth reading.
            if ((index, 4) not in readings and features["substats"][3] is None
                    and all(features["substats"][:3]) and features["main"]):
                center = y + VALUE_CENTERS[4]
                strip = cv2.cvtColor(rgb[center-10:center+11, x+98:x+169], cv2.COLOR_RGB2GRAY)
                if (strip.shape == (21, 71) and 8 < int(strip.min()) <= int(strip.max()) < 95
                        and 0 < int(np.ptp(strip, axis=0).max()) <= 18):
                    features["substats"].pop()
                    features["empty_fourth_row"] = True

    def _recover_aligned_crit_chance(self, rgb, card):
        # Call only when the printed score corrected the border by one pixel.
        # A weak hit on a neighbouring row cannot overwrite a known reading.
        original = card["candidate_features"]
        missing = [i for i, stat in enumerate(original["substats"]) if stat is None]
        if (card["selected"] or len(missing) != 1 or not original["main"]
                or not original.get("slot") or not original.get("set")):
            return
        idx = missing[0]
        x, y = card["box"][:2]
        if _stat_glyph(rgb, x, y + VALUE_CENTERS[idx + 1]) != "CriticalHitChancePercent":
            return
        reread = dict(card)
        self._read_cards(rgb, [reread])
        fresh = reread["candidate_features"]
        if len(fresh["substats"]) != len(original["substats"]):
            return
        value = fresh["substats"][idx]
        if (value and value["type"] == "CriticalHitChancePercent"
                and all(fresh[key] == original[key] for key in ("main", "slot", "set"))
                and all(prior == fresh["substats"][i] for i, prior in enumerate(original["substats"]) if i != idx)):
            original["substats"][idx] = value

    def read(self, client_rgb, *, read_numbers=True, for_scan=False, target_speeds=None):
        """Read the grid. Optional target speeds are substats, with zero for absent speed."""
        rgb = _rgb(client_rgb)
        if rgb.shape[:2] != (720, 1280):
            raise ValueError("LiveInventoryReader requires a 1280x720 RGB client")
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        result = {"scene": "unknown", "cards": [], "total_selected": None,
                  "inventory_count": None, "inventory_capacity": None,
                  "signature": None, "can_read_detail": False, "errors": []}
        gear_tab = _score(gray, "inventory_tab", 27, 169) >= .88
        management = _score(gray, "settings", 282, 83) >= .88
        if not gear_tab or not management:
            if (gear_tab and _score(gray, "browse_weapon_tab", 247, 103) >= .92
                    and _score(gray, "browse_armor_tab", 403, 102) >= .92):
                result["scene"] = "inventory_browse"
                result["errors"].append("inventory_management_closed")
                return result
            result["errors"].append("inventory_anchors_missing_or_dimmed")
            return result
        if (_score(gray, "filter_top_corner", 263, 140) >= .88
                or _score(gray, "filter_bottom_corner", 263, 680) >= .88):
            result["scene"] = "filter"
            result["errors"].append("filter_overlay_open")
            return result
        # Right panel establishes normal inventory, including scroll positions
        # with fewer than 16 cards. Unknown modal overlays must not pass this.
        empty = _score(gray, "empty_detail_icon", 1036, 400) >= .88
        detail = (_score(gray, "detail_top_corner", 850, 132) >= .88
                  and _score(gray, "detail_top_ornament", 967, 127) >= .88)
        if not (empty or detail):
            result["errors"].append("inventory_right_panel_unverified")
            return result
        cards = _detect_cards(rgb, gray)
        total, count, capacity = self._read_counters(rgb)
        result.update(total_selected=total, inventory_count=count, inventory_capacity=capacity)
        if total is None or count is None:
            result["errors"].append("counters_unreadable")
            if not for_scan:
                return result
        if total is not None and sum(card["selected"] for card in cards) > total:
            result["errors"].append("visible_selection_exceeds_total")
            if not for_scan:
                return result
            result["total_selected"] = None
        # No cards is not automatically "finished": a shifted layout or a
        # transient blank frame must not cause a premature partial sale.
        if not cards:
            result["errors"].append("no_complete_cards_detected")
            return result
        for card in cards:
            card["candidate_features"] = {"main": None, "substats": [None] * 4, "prefilter_only": True}
        if read_numbers:
            skip = False
            if target_speeds is not None:
                skip = self._outside_target_speeds(rgb, cards, target_speeds)
                result["speed_page_skipped"] = skip
            if not skip:
                self._read_cards(rgb, cards)
        for card in cards:
            old_top = card["box"][1]
            _align_score_label(rgb, card)
            if read_numbers and card["box"][1] != old_top:
                self._recover_aligned_crit_chance(rgb, card)
            card["visual_key"] = _visual_key(rgb, card["box"])
        cards.sort(key=lambda card: (round(card["box"][1] / 5), card["box"][0]))
        payload = [(card["box"], card["visual_key"]) for card in cards]
        result.update(scene="inventory", cards=cards, can_read_detail=detail,
                      signature=sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest())
        return result
