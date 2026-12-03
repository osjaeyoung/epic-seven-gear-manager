"""Offline, fail-closed calibration for the supplied 1280 x 720 inventory UI.

Input arrays are RGB/RGBA uint8 (as produced by PIL), never BGR. Coordinates
are client-relative, half-open (left, top, right, bottom) boxes. This is a
single calibrated layout: no guessed scaling, live capture, or input actions.
"""

from functools import lru_cache

import cv2
import numpy as np
from PIL import Image
from .runtime_paths import ASSET_ROOT


CLIENT_SIZE = (1280, 720)
CALIBRATION_ID = "supplied-inventory-1280x720-v1"
TEMPLATE_DIR = ASSET_ROOT / "images" / "gear_cleanup"
_COLUMN_OFFSETS = (0, 172, 343, 515)
_ROW_OFFSETS = (0, 129, 258, 387)


def _rgb(frame):
    if not isinstance(frame, np.ndarray):
        raise ValueError("frame must be an RGB uint8 numpy array")
    if frame.dtype != np.uint8 or frame.ndim != 3 or frame.shape[2] not in (3, 4):
        raise ValueError("frame must have uint8 RGB or opaque RGBA pixels")
    if frame.shape[2] == 4 and not np.all(frame[:, :, 3] == 255):
        raise ValueError("transparent frames are not supported")
    return frame[:, :, :3]


def normalize_frame(frame: np.ndarray):
    """Return a copied 1280x720 RGB client and JSON-compatible crop metadata.

    A 1282x752 capture is accepted only with the light Windows title bar and
    its horizontal client boundary observed in the supplied screenshots.
    Other decorations, DPI scales, and resolutions need a new calibration.
    """
    rgb = _rgb(frame)
    height, width = rgb.shape[:2]
    if (width, height) == CLIENT_SIZE:
        box = (0, 0, width, height)
        profile = "client_1280x720"
    elif (width, height) == (1282, 752):
        title = rgb[1:31, 100:1100].astype(np.float32)
        title_color = np.median(title, axis=(0, 1))
        title_uniform = np.mean(np.max(np.abs(title - title_color), axis=2) < 8) > 0.98
        light_title = np.all(title_color > 215) and np.ptp(title_color) < 25
        # At this exact y-coordinate the light title bar gives way to the
        # dark game header. This prevents accepting arbitrary equal-size images.
        header = rgb[31:37, 100:600].mean(axis=2)
        boundary = float(np.mean(header < 110)) > 0.85
        if not (title_uniform and light_title and boundary):
            raise ValueError("1282x752 image does not match the calibrated Windows decoration")
        box = (1, 31, 1281, 751)
        profile = "windows_light_title_1282x752"
    else:
        raise ValueError(
            f"Unsupported frame size {width}x{height}; expected 1280x720 client "
            "or calibrated 1282x752 Windows capture; resizing is disabled"
        )
    left, top, right, bottom = box
    client = np.ascontiguousarray(rgb[top:bottom, left:right]).copy()
    return client, {
        "calibration_id": CALIBRATION_ID,
        "profile": profile,
        "source_size": [width, height],
        "client_size": list(CLIENT_SIZE),
        "client_box": list(box),
        "resized": False,
        "color_order": "RGB",
    }


@lru_cache(maxsize=None)
def _template(name):
    with Image.open(TEMPLATE_DIR / f"{name}.png") as source:
        return cv2.cvtColor(np.asarray(source.convert("RGB")), cv2.COLOR_RGB2GRAY)


def _score(gray, name, x, y, padding=2):
    template = _template(name)
    height, width = template.shape
    search = gray[max(0, y - padding):y + height + padding,
                  max(0, x - padding):x + width + padding]
    if search.shape[0] < height or search.shape[1] < width or np.std(search) < 1:
        return 0.0
    _, score, _, location = cv2.minMaxLoc(cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED))
    left, top = location
    matched = search[top:top + height, left:left + width]
    # Correlation alone is unchanged by a dark modal scrim. Require comparable
    # appearance as well so a dimmed underlying inventory is not readable.
    absolute_error = np.mean(np.abs(matched.astype(np.float32) - template.astype(np.float32)))
    if absolute_error > 20:
        return 0.0
    return float(score) if np.isfinite(score) else 0.0


def _selected(rgb, gray, dx, dy):
    score = _score(gray, "selected_check", 218 + dx, 193 + dy, padding=5)
    patch = rgb[188 + dy:222 + dy, 213 + dx:251 + dx].astype(np.float32)
    red, green, blue = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
    green_pixels = (green > 100) & (green > red * 1.25) & (green > blue * 1.35)
    return score >= 0.86 and int(np.count_nonzero(green_pixels)) >= 35


def observe_screen(client: np.ndarray) -> dict:
    """Recognize the calibrated screen without OCR or language-specific text.

    State is inventory, selected_detail, filters, set_filter, stat_filter, or
    unknown. The supplied main/sub-stat popup screenshots have the same icon
    layout; a white trigger can be mouse hover, so they deliberately share
    stat_filter. Filter/unknown scenes never expose readable detail or boxes.

    Sixteen fully visible cards are supported. The clipped fifth row and
    empty/scrolled/differently arranged inventories require more calibration.
    Recognition proves these anchors, not every possible game modal.
    """
    rgb = _rgb(client)
    if (rgb.shape[1], rgb.shape[0]) != CLIENT_SIZE:
        raise ValueError("observe_screen requires a normalized 1280x720 client")
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    scores = {}
    result = {
        "state": "unknown", "can_read_detail": False,
        "grid_boxes": [], "selected_boxes": [],
        "reason": "The calibrated inventory anchors were not found.",
        "calibration_id": CALIBRATION_ID, "match_scores": scores,
    }

    def match(name, x, y, threshold=0.88):
        value = _score(gray, name, x, y)
        scores[name] = round(value, 4)
        return value >= threshold

    tab = match("inventory_tab", 27, 169)
    settings = match("settings", 282, 83)
    if not (tab and settings):
        return result

    # Overlay evidence takes precedence over detail visible behind a popup.
    panel_top = match("filter_top_corner", 263, 140)
    panel_bottom = match("filter_bottom_corner", 263, 680)
    if panel_top or panel_bottom:
        result["reason"] = "A filter panel is present or partially occluded; detail is blocked."
        if not (panel_top and panel_bottom):
            return result
        set_attack = match("set_attack_icon", 690, 202)
        set_health = match("set_health_icon", 690, 255)
        stat_attack = match("stat_attack_icon", 707, 421)
        stat_defense = match("stat_defense_icon", 707, 471)
        if set_attack and set_health:
            result["state"] = "set_filter"
        elif stat_attack and stat_defense:
            result["state"] = "stat_filter"
            result["reason"] = "Stat filter popup; main/sub origin cannot be established from hover styling."
        elif set_attack or set_health or stat_attack or stat_defense:
            # A partially visible popup is not safe to interpret as its parent.
            return result
        else:
            result["state"] = "filters"
        return result

    boxes, selected, corner_scores = [], [], []
    for dy in _ROW_OFFSETS:
        for dx in _COLUMN_OFFSETS:
            box = [142 + dx, 148 + dy, 316 + dx, 270 + dy]
            checked = _selected(rgb, gray, dx, dy)
            corner = max(_score(gray, "card_corner", 146 + dx, 241 + dy),
                         _score(gray, "card_corner_alt", 146 + dx, 241 + dy))
            corner_scores.append(round(corner, 4))
            if checked:
                selected.append(box)
            if not checked and corner < 0.85:
                result["reason"] = "A full visible card is missing or occluded in the calibrated grid."
                scores["card_corners"] = corner_scores
                return result
            boxes.append(box)
    scores["card_corners"] = corner_scores

    detail_corner = match("detail_top_corner", 850, 132)
    detail_ornament = match("detail_top_ornament", 967, 127)
    empty_detail = match("empty_detail_icon", 1036, 400)
    if selected and detail_corner and detail_ornament and not empty_detail:
        result.update(state="selected_detail", can_read_detail=True,
                      grid_boxes=boxes, selected_boxes=selected,
                      reason="Visible selection checkmark, full grid, and detail-panel border recognized.")
    elif not selected and empty_detail and not detail_corner:
        result.update(state="inventory", grid_boxes=boxes,
                      reason="Full grid and empty-detail icon recognized; no detail is readable.")
    else:
        result["reason"] = "Grid is present, but selection and detail-panel evidence are incomplete."
    return result
