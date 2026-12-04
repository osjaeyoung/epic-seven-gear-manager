"""Read a visible Korean gear detail panel, without any game input.

This is a calibrated screenshot prototype, not a disposal authorizer. OCR
confidence is a model score, not a measured probability of correct reading.
"""
from __future__ import annotations

import re
from pathlib import Path

import cv2
import numpy as np

from .matching import INITIAL_SUBSTATS
from .runtime_paths import ASSET_ROOT as ROOT

DETAIL_ROI = (870, 150, 1230, 610)
STAT_TYPES = {
    "공격력": ("Attack", "AttackPercent"),
    "방어력": ("Defense", "DefensePercent"),
    "생명력": ("Health", "HealthPercent"),
    "속도": ("Speed", None),
    "치명확률": (None, "CriticalHitChancePercent"),
    "치명피해": (None, "CriticalHitDamagePercent"),
    "효과적중": (None, "EffectivenessPercent"),
    "효과저항": (None, "EffectResistancePercent"),
}
SLOTS = {"무기": "Weapon", "갑옷": "Armor", "투구": "Helmet",
         "목걸이": "Necklace", "반지": "Ring", "신발": "Boots"}
RARITIES = {"전설": "Epic", "영웅": "Heroic", "희귀": "Rare",
            "고급": "Good", "일반": "Normal"}
SETS = {
    "공격의세트": "AttackSet", "방어의세트": "DefenseSet",
    "체력의세트": "HealthSet", "속도의세트": "SpeedSet",
    "치명의세트": "CriticalSet", "파멸의세트": "DestructionSet",
    "적중의세트": "HitSet", "저항의세트": "ResistSet",
    "흡혈의세트": "LifestealSet", "반격의세트": "CounterSet",
    "협공의세트": "UnitySet", "면역의세트": "ImmunitySet",
    "분노의세트": "RageSet", "관통의세트": "PenetrationSet",
    "복수의세트": "RevengeSet", "상처의세트": "InjurySet",
    "수호의세트": "ProtectionSet", "격류의세트": "TorrentSet",
    "역습의세트": "ReversalSet", "응수의세트": "RiposteSet",
    "추격의세트": "PursuitSet", "개전의세트": "WarfareSet",
    "약화의세트": "WeakeningSet", "혼신의세트": "FervorSet",
}


def compact(text: str) -> str:
    return re.sub(r"\s+", "", text)


def parse_stat(label: str, number: str) -> dict:
    label, number = compact(label), compact(number)
    if label not in STAT_TYPES:
        raise ValueError("unknown_stat_label")
    # Accept grouping commas only in a valid thousands grouping.
    if not re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)%?", number):
        raise ValueError("invalid_numeric_text")
    percentage = number.endswith("%")
    stat_type = STAT_TYPES[label][int(percentage)]
    if stat_type is None:
        raise ValueError("stat_unit_mismatch")
    value = int(number.rstrip("%").replace(",", ""))
    if value <= 0 or value > (200 if percentage else 10000):
        raise ValueError("stat_value_out_of_range")
    return {"type": stat_type, "value": value}


class GearDetailReader:
    """Lazy, local ONNX OCR. No HTTP, device or input backend is imported."""

    def __init__(self, model_path: str | Path | None = None, threshold: float = .90):
        self.model_path = Path(model_path or ROOT / "assets/ocr/korean_PP-OCRv4_rec_mobile.onnx")
        self.threshold = threshold
        self._ocr = None

    def _engine(self):
        if self._ocr is None:
            if not self.model_path.is_file():
                raise FileNotFoundError(self.model_path)
            import onnxruntime as ort
            ort.disable_telemetry_events()
            from rapidocr_onnxruntime import RapidOCR
            self._ocr = RapidOCR(rec_model_path=str(self.model_path),
                                 intra_op_num_threads=2, inter_op_num_threads=2)
        return self._ocr

    def _read_level_badge(self, rgb):
        """Read two complete gold digits in the calibrated detail icon."""
        x, y, width, height = 891, 182, 18, 13
        patch = rgb[y:y + height, x:x + width]
        red, green, blue = cv2.split(patch.astype(np.int16))
        mask = np.uint8((red > 160) & (green > 130) & (blue < 185) & (green - blue > 45)) * 255
        _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
        glyphs = sorted(stats[1:].tolist())
        if len(glyphs) != 2:
            return None
        for left, top, w, h, area in glyphs:
            if not (top == 1 and h == 11 and 3 <= w <= 8 and area >= 18):
                return None
        if glyphs[0][0] > 3 or not 9 <= glyphs[1][0] <= 12 or glyphs[0][0] + glyphs[0][2] >= glyphs[1][0]:
            return None
        readings = []
        for source in (cv2.cvtColor(patch, cv2.COLOR_RGB2BGR), cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)):
            padded = cv2.copyMakeBorder(source, 3, 3, 3, 3, cv2.BORDER_CONSTANT)
            rows, _ = self._engine()(cv2.resize(padded, None, fx=3, fy=3), use_det=False, use_cls=False)
            if len(rows or []) != 1:
                return None
            text, confidence = rows[0]
            if confidence < max(.99, self.threshold) or not re.fullmatch(r"[1-9][0-9]", text):
                return None
            readings.append((text, float(confidence)))
        if readings[0][0] != readings[1][0]:
            return None
        return {"text": readings[0][0], "confidence": min(score for _, score in readings),
                "box": [x, y, x + width, y + height], "source": "numeric_badge_consensus"}

    def _reread_stat_value(self, rgb, record):
        expected = compact(record["text"])
        if not re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)%?", expected):
            return None
        x, y, right, bottom = [int(c) for c in record["box"]]
        if not (1120 <= x < right <= 1227 and 325 <= y < bottom <= 464
                and 8 <= bottom - y <= 32):
            return None
        # Reject a detector box that cuts off a leading digit or percent sign.
        row = cv2.cvtColor(rgb[y+3:bottom-2, 1120:1228], cv2.COLOR_RGB2GRAY)
        if not (row.max() > 150 and row[:, :x-1120].max(initial=0) < 100
                and row[:, right-1120+1:].max(initial=0) < 100):
            return None
        crop = rgb[y:bottom+1, x:right+1]
        color = cv2.cvtColor(crop, cv2.COLOR_RGB2BGR)
        mask = np.uint8(cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY) > 100) * 255
        # Zero is not a legal stat value. A single intact printed digit can
        # resolve that specific detector error; keep other numeric conflicts.
        if expected == "0":
            parts = cv2.connectedComponentsWithStats(mask)[2][1:]
            if len(parts) != 1:
                return None
            left, top, w, h, _ = parts[0]
            if not (left > 0 and top > 0 and left+w < mask.shape[1] and top+h < mask.shape[0]
                    and 10 <= h <= 20):
                return None
        scores = []
        for view in (color, cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)):
            rows, _ = self._engine()(cv2.resize(view, None, fx=3, fy=3), use_det=False, use_cls=False)
            if len(rows or []) != 1:
                return None
            text, score = rows[0]
            if not scores and expected == "0":
                if not re.fullmatch(r"[1-9]", text):
                    return None
                expected = text
            if text != expected or score < max(.99, self.threshold):
                return None
            scores.append(float(score))
        return {**record, "text": expected, "confidence": min(scores), "source": "stat_value_consensus"}

    def _anchored_digits(self, rgb, box, expected=None):
        """Read intact right-aligned digits from one stat row, independent of the detector box."""
        left, top, right, bottom = box
        cell = rgb[top:bottom, left:right]
        gray = cv2.cvtColor(cell, cv2.COLOR_RGB2GRAY)
        mask = np.uint8(gray > 100) * 255
        parts = cv2.connectedComponentsWithStats(mask)[2][1:]
        digits = len(expected) if expected else 1
        if len(parts) != digits:
            return None
        x, y, w, h = cv2.boundingRect(mask)
        if not (1215 <= left + x + w - 1 <= 1218 and 14 <= h <= 17
                and 2 <= y and y+h+2 <= gray.shape[0] and gray.max() >= 180
                and all(4 <= dw <= 12 and 14 <= dh <= 17 and area >= 30
                        for _, _, dw, dh, area in parts)):
            return None
        # Guard the entire value column against a faint leading digit or suffix.
        if max(gray[:, :x-2].max(initial=0), gray[:, x+w+2:].max(initial=0)) >= 65:
            return None
        readings = []
        for view in (cv2.cvtColor(cell, cv2.COLOR_RGB2BGR), cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)):
            crop = view[y-2:y+h+2, x-2:x+w+2]
            rows, _ = self._engine()(cv2.resize(crop, None, fx=3, fy=3), use_det=False, use_cls=False)
            if len(rows or []) != 1:
                return None
            text, confidence = rows[0]
            if ((text != expected if expected else not re.fullmatch(r"[1-9]", text))
                    or confidence < max(.99, self.threshold)):
                return None
            readings.append((text, float(confidence)))
        if readings[0][0] != readings[1][0]:
            return None
        return {"text": readings[0][0], "confidence": min(score for _, score in readings),
                "box": [left+x, top+y, left+x+w, top+y+h], "source": "stat_value_consensus",
                "method": "anchored_stat_digits" if expected else "anchored_single_speed_digit"}

    def _reread_enhance(self, rgb, record):
        expected = compact(record["text"])
        # A faint plus can look like the leading 1 of an impossible badge
        # such as "17". Verify the plus's two crossing strokes below.
        if re.fullmatch(r"1[6-9]", expected):
            expected = "+" + expected[1]
        if not re.fullmatch(r"\+(?:[0-9]|1[0-5])", expected):
            return None
        # The white plus and digits sit on a colored badge. Keep neutral ink
        # across the full badge, and independently read its thresholded print.
        gray = rgb[169:190, 938:968].min(axis=2)
        mask = np.uint8(gray > 185) * 255
        parts = sorted(cv2.connectedComponentsWithStats(mask)[2][1:].tolist())
        if len(parts) != len(expected):
            return None
        left, top, w, h = cv2.boundingRect(mask)
        if left < 1 or top < 1 or left+w >= gray.shape[1] or top+h >= gray.shape[0]:
            return None
        if not (4 <= parts[0][2] <= 8 and 4 <= parts[0][3] <= 8
                and all(3 <= dw <= 9 and 10 <= dh <= 14 for _, _, dw, dh, _ in parts[1:])):
            return None
        px, py, pw, ph, _ = parts[0]
        cross = mask[py:py+ph, px:px+pw].astype(bool)
        if not (cross.any(axis=0).all() and cross.any(axis=1).all()
                and cross.sum(axis=0).max() >= ph - 1 and cross.sum(axis=1).max() >= pw - 1
                and not cross[0,0] and not cross[-1,-1]):
            return None
        ink = np.maximum(0, gray.astype(np.int16) - 100).astype(np.uint8)
        gray_ink = cv2.normalize(ink, None, 0, 255, cv2.NORM_MINMAX)
        scores = []
        for patch in (gray_ink[top:top+h, left:left+w], mask[top:top+h, left:left+w]):
            padded = cv2.copyMakeBorder(patch, 3, 3, 3, 3, cv2.BORDER_CONSTANT)
            view = cv2.cvtColor(cv2.resize(padded, None, fx=3, fy=3), cv2.COLOR_GRAY2BGR)
            rows, _ = self._engine()(view, use_det=False, use_cls=False)
            if len(rows or []) != 1 or rows[0][0] != expected or rows[0][1] < max(.99, self.threshold):
                return None
            scores.append(float(rows[0][1]))
        return {**record, "text": expected, "confidence": min(scores), "source": "enhancement_badge_consensus"}

    @staticmethod
    def _has_unbadged_corner(rgb):
        """A +0 detail shows the intact top and right frame edges underneath the upgrade badge."""
        from .live_vision import _reference_strip

        reference, = _reference_strip("unbadged_detail_corner", 1)
        # The black area in the reference omits the item-specific artwork.
        frame = reference.any(axis=2)
        observed = rgb[169:192, 938:968, :3]
        delta = np.abs(observed[frame].astype(np.int16) - reference[frame])
        return float(delta.mean()) <= 3 and int(delta.max()) <= 16

    def _set_from_badge_and_text(self, rgb, record):
        """The adjacent equipped-piece count can spoil the set line's OCR score."""
        from .live_vision import SET_LABELS, _reference_strip, _unique_icon

        text = compact(record["text"])
        names = [key for key in SETS if text.startswith(key)]
        if len(names) != 1:
            return None
        tail = text[len(names[0]):]
        # In this font OCR sometimes joins "(0" into the single glyph "이".
        # Permit only a count suffix after the complete set name.
        if tail and not re.fullmatch(r"[\[(]?(?:[0-6]|이)/[246][\])}]?", tail):
            return None
        x, y, right, bottom = record["box"]
        if not (913 <= x <= 923 and 550 <= y <= 562 and x + 65 <= right <= 1226 and 572 <= bottom <= 583):
            return None
        # The detail emblem renders slightly smaller than the inventory badge.
        badge = cv2.resize(rgb[546:587, 877:916], None, fx=1.1, fy=1.1)
        observed = _unique_icon(badge, _reference_strip("inventory_set_glyphs", len(SET_LABELS)),
                                SET_LABELS, .93, .18)
        name = names[0]
        if observed == SETS[name]:
            return name
        # Some scaled emblems differ slightly from the inventory icon.
        # Require its independently identified class AND read the full printed
        # name on its own, shielding the OCR from the adjacent piece count.
        if observed is not None or _unique_icon(badge, _reference_strip("inventory_set_glyphs", len(SET_LABELS)),
                                                SET_LABELS, .89, .25) != SETS[name]:
            return None
        name_rgb = rgb[552:580, 916:916+16*len(name)+5]
        ink = np.uint8(name_rgb.min(axis=2) > 150) * 255
        for view in (cv2.cvtColor(name_rgb, cv2.COLOR_RGB2BGR), cv2.cvtColor(ink, cv2.COLOR_GRAY2BGR)):
            rows, _ = self._engine()(cv2.resize(view, None, fx=3, fy=3), use_det=False, use_cls=False)
            if len(rows or []) != 1 or compact(rows[0][0]) != name or rows[0][1] < max(.99, self.threshold):
                return None
        return name

    def read(self, client_rgb: np.ndarray, scene: dict) -> dict:
        result = {"complete": False, "errors": [], "warnings": [], "substats": [], "evidence": {},
                  "lock_state": "unverified", "equipped_state": "unverified",
                  "modification_state": "unverified", "execution_allowed": False}
        if not scene.get("can_read_detail"):
            result["errors"].append("detail_panel_not_available")
            return result
        if client_rgb.shape[:2] != (720, 1280):
            result["errors"].append("unsupported_client_size")
            return result
        x1, y1, x2, y2 = DETAIL_ROI
        image = cv2.cvtColor(client_rgb[y1:y2, x1:x2], cv2.COLOR_RGB2BGR)
        # Detection first avoids hallucinated leading digits in wide empty crops.
        rows, _ = self._engine()(cv2.resize(image, None, fx=2, fy=2), use_cls=False)
        records = []
        for polygon, text, confidence in rows or []:
            p = np.asarray(polygon, dtype=float) / 2 + np.array([x1, y1])
            records.append({"text": text, "confidence": float(confidence),
                            "box": [float(p[:, 0].min()), float(p[:, 1].min()),
                                    float(p[:, 0].max()), float(p[:, 1].max())]})
        result["ocr_records"] = records

        def within(box):
            bx1, by1, bx2, by2 = box
            return [r for r in records if bx1 <= (r["box"][0]+r["box"][2])/2 <= bx2
                    and by1 <= (r["box"][1]+r["box"][3])/2 <= by2]

        def take(name, box, minimum=None, single_speed=False):
            candidates = within(box)
            if single_speed and len(candidates) <= 1:
                digit = self._anchored_digits(client_rgb, box)
                if digit:
                    detected = compact(candidates[0]["text"]) if candidates else ""
                    # A detected zero cannot be a stat. Preserve all plausible
                    # conflicting detector readings instead of guessing which won.
                    if detected not in ("", "0", "<", digit["text"]):
                        result["errors"].append(name + "_conflicting_speed_readings")
                        return None
                    result["evidence"][name] = digit
                    return digit["text"]
            if len(candidates) != 1:
                result["errors"].append(name + "_missing_or_ambiguous")
                return None
            record = candidates[0]
            result["evidence"][name] = record
            if record["confidence"] < (self.threshold if minimum is None else minimum):
                if name == "set":
                    set_name = self._set_from_badge_and_text(client_rgb, record)
                    if set_name:
                        result["evidence"][name] = {**record, "source": "set_badge_and_text"}
                        return set_name
                if name.endswith("_value"):
                    reread = self._reread_stat_value(client_rgb, record)
                    expected = compact(record["text"])
                    if not reread and name.startswith("sub") and re.fullmatch(r"[1-9][0-9]", expected):
                        reread = self._anchored_digits(client_rgb, box, expected)
                    if reread:
                        result["evidence"][name] = reread
                        return compact(reread["text"])
                if name == "enhance":
                    reread = self._reread_enhance(client_rgb, record)
                    if reread:
                        result["evidence"][name] = reread
                        return compact(reread["text"])
                result["errors"].append(name + "_low_confidence")
                return None
            return compact(record["text"])

        header_box = (970, 178, 1225, 209)
        header_parts = sorted(within(header_box), key=lambda r: r["box"][1])
        # Otherworld equipment shows its tier above its slot on separate lines.
        # Require the whole observed tier and slot, at their respective anchors.
        if (len(header_parts) == 2 and compact(header_parts[0]["text"]) == "이계전설"
                and compact(header_parts[1]["text"]) in SLOTS
                and all(r["confidence"] >= self.threshold and 969 <= r["box"][0] <= 977 for r in header_parts)
                and 168 <= header_parts[0]["box"][1] <= 177 and 188 <= header_parts[1]["box"][1] <= 195):
            header = "전설" + compact(header_parts[1]["text"])
            result["evidence"]["header"] = {"text": header, "parts": header_parts}
        else:
            header = take("header", header_box)
        if header:
            headers = [(r, s) for rk, r in RARITIES.items() for sk, s in SLOTS.items()
                       if header == rk + sk]
            if len(headers) == 1:
                result["rarity"], result["slot"] = headers[0]
            else:
                result["errors"].append("unrecognized_grade_or_slot")

        level_box = (878, 175, 923, 207)
        level_rows = within(level_box)
        # A merged icon/text record can sit outside the detector box. Keep
        # multiple detections and contradictory numeric readings ambiguous.
        level = None
        raw_level = compact(level_rows[0]["text"]) if len(level_rows) == 1 else ""
        if len(level_rows) <= 1 and (not re.fullmatch(r"[0-9]{1,2}", raw_level)
                                     or level_rows[0]["confidence"] < self.threshold):
            badge = self._read_level_badge(client_rgb)
            # The detector can append part of the item art after the two
            # digits. Verify the full badge, its prefix and the overwide box.
            merged_art = (badge and len(raw_level) > 2 and raw_level.isdecimal()
                          and raw_level.startswith(badge["text"]) and level_rows[0]["box"][2] > 923)
            if badge and (not raw_level.isdecimal() or badge["text"] == raw_level or merged_art):
                result["evidence"]["level"] = badge
                level = badge["text"]
        if level is None:
            level = take("level", level_box)
        enhance_box = (932, 160, 978, 191)
        if self._has_unbadged_corner(client_rgb):
            # Also reject a merged text box whose center lies outside enhance_box
            # but whose contents overlap the expected print.
            overlaps_print = any(left < 960 and right > 946 and top < 183 and bottom > 173
                                 for left, top, right, bottom in (r["box"] for r in records))
            if within(enhance_box) or overlaps_print:
                enhance = None
                result["errors"].append("unbadged_corner_conflicts_with_text")
            else:
                enhance = "+0"
                result["evidence"]["enhance"] = {"text": enhance, "source": "unbadged_zero",
                                                 "box": [938, 169, 968, 192]}
        else:
            enhance = take("enhance", enhance_box)
        for field, text, pattern, lo, hi in [
            ("level", level, r"\d{1,2}", 1, 99),
            ("enhance", enhance, r"\+\d{1,2}", 0, 15),
        ]:
            if text and re.fullmatch(pattern, text) and lo <= int(text) <= hi:
                result[field] = int(text)
            elif text:
                result["errors"].append(field + "_invalid")

        set_text = take("set", (912, 550, 1225, 589))
        if set_text:
            matches = [value for label, value in SETS.items() if set_text.startswith(label)]
            if len(matches) == 1:
                result["set"] = matches[0]
            else:
                result["errors"].append("unknown_set")

        expected_substats = None
        if result.get("rarity") in INITIAL_SUBSTATS and "enhance" in result:
            expected_substats = max(INITIAL_SUBSTATS[result["rarity"]], min(4, result["enhance"] // 3))
        row_boxes = [(325, 360), (370, 394), (393, 416), (415, 439), (438, 462)]
        # Read exactly the expected number of lines, but also count visible
        # stat labels independently. A wrong rarity/upgrade OCR must not hide
        # an extra fourth line and accidentally match a three-stat target.
        visible_labels = [r for r in records
                          if compact(r["text"]) in STAT_TYPES
                          and 878 <= (r["box"][0]+r["box"][2])/2 <= 1090
                          and 360 < (r["box"][1]+r["box"][3])/2 < 535]
        if expected_substats is not None and len(visible_labels) != expected_substats:
            result["errors"].append("visible_substat_count_mismatch")
        for index, (top, bottom) in enumerate(row_boxes[:1 + (expected_substats if expected_substats is not None else 4)]):
            field = "main" if index == 0 else "sub" + str(index)
            label = take(field + "_label", (878, top, 1090, bottom))
            value = take(field + "_value", (1120, top, 1227, bottom),
                         single_speed=index > 0 and STAT_TYPES.get(label) == ("Speed", None))
            if label and value:
                try:
                    stat = parse_stat(label, value)
                    if index == 0:
                        result["main"] = stat
                    else:
                        result["substats"].append(stat)
                except ValueError as error:
                    result["errors"].append(field + "_" + str(error))
        # Gear score is display-only, not part of identity. Locate it by its
        # labelled line rather than guessing a new vertical coordinate for
        # lower-rarity cards, and do not reject an otherwise complete identity
        # merely because this optional value is missing or low confidence.
        score_labels = [r for r in records if compact(r["text"]) == "장비점수"
                        and 878 <= (r["box"][0]+r["box"][2])/2 <= 1090
                        and 360 <= (r["box"][1]+r["box"][3])/2 <= 535
                        and r["confidence"] >= self.threshold]
        score_rows = []
        if len(score_labels) == 1:
            score_y = (score_labels[0]["box"][1] + score_labels[0]["box"][3]) / 2
            score_rows = [r for r in records
                          if 1120 <= (r["box"][0]+r["box"][2])/2 <= 1227
                          and abs((r["box"][1]+r["box"][3])/2 - score_y) <= 12
                          and r["confidence"] >= self.threshold
                          and compact(r["text"]).isdecimal()]
        if len(score_rows) == 1:
            result["equipment_score"] = int(compact(score_rows[0]["text"]))
            result["evidence"]["equipment_score"] = score_rows[0]
        else:
            result["warnings"].append("optional_equipment_score_unreadable")
        if len({s["type"] for s in result["substats"]}) != len(result["substats"]):
            result["errors"].append("duplicate_substat_type")
        required = {"rarity", "slot", "level", "enhance", "set", "main"}
        result["complete"] = (not result["errors"] and required.issubset(result)
                              and expected_substats is not None
                              and len(result["substats"]) == expected_substats)
        return result
