"""Read the floating item card in the Korean hero equipment management screen."""

from __future__ import annotations

from dataclasses import dataclass
import re

import cv2
import numpy as np

from .matching import INITIAL_SUBSTATS, _identity
from .reader import GearDetailReader, RARITIES, SETS, SLOTS, STAT_TYPES, compact, parse_stat


@dataclass(frozen=True)
class _Word:
    text: str
    score: float
    x: float
    y: float
    width: float
    height: float

    @property
    def cy(self):
        return self.y + self.height / 2

    @property
    def right(self):
        return self.x + self.width


def _tooltip_boxes(rgb):
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, 20, 40)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, 80, minLineLength=170, maxLineGap=6)
    if lines is None:
        return []
    borders = [(int((a+c)//2), int(min(b, d)), int(max(b, d))) for a, b, c, d in lines[:, 0]
               if abs(int(c)-int(a)) <= 1 and abs(int(d)-int(b)) > 275]
    boxes = []
    for left, top, bottom in borders:
        for right, top2, bottom2 in borders:
            if (313 <= right-left <= 325 and abs(bottom-bottom2) < 50
                    and abs(top-top2) < 65 and min(bottom,bottom2)-max(top,top2) > 300):
                boxes.append((max(0, left-2), max(0, min(top,top2)-6),
                              min(rgb.shape[1], right+3), min(rgb.shape[0], max(bottom,bottom2)+6)))
    # Hough detects both edges of the same one-pixel frame. Combine their bounds.
    distinct = []
    for box in sorted(boxes):
        for i, (l, t, r, b) in enumerate(distinct):
            if abs(l-box[0]) < 8 and abs(r-box[2]) < 8 and min(b,box[3])-max(t,box[1]) > 290:
                distinct[i] = (min(l, box[0]), min(t, box[1]), max(r,box[2]), max(b,box[3]))
                break
        else:
            distinct.append(box)
    return distinct


def _one(words, field):
    if len(words) != 1:
        raise ValueError(f"{field} 항목을 한 개로 특정할 수 없습니다")
    return words[0]


class EquipTooltipReader:
    """RGB client image to an exact-match observation. Never guesses missing fields."""

    def __init__(self, ocr=None):
        self.ocr = ocr if ocr is not None else GearDetailReader()

    def _engine(self):
        return self.ocr._engine() if isinstance(self.ocr, GearDetailReader) else self.ocr

    def _reread_value(self, panel, word):
        x, y = max(0, int(word.x)-1), max(0, int(word.y)-1)
        right = int(np.ceil(word.right))+1
        bottom = int(np.ceil(word.y+word.height))+1
        # A detector can drop the first digit or a trailing percent sign. The
        # whole numeric column must be clear on both sides of the detected box.
        row = cv2.cvtColor(panel[y+3:bottom-2, 178:313], cv2.COLOR_BGR2GRAY)
        if (row[:, :max(0, x-178)].max(initial=0) > 115
                or row[:, max(0, right-178):].max(initial=0) > 115):
            raise ValueError("수치 영역 바깥에 숫자나 단위가 남아 있습니다")
        crop = panel[y:bottom, x:right]
        if not crop.size:
            raise ValueError("수치 영역을 확인할 수 없습니다")
        view = cv2.resize(crop, None, fx=2.5, fy=2.5)
        rows, _ = self._engine()(view, use_det=False, use_cls=False)
        if len(rows or []) == 1 and rows[0][1] >= .97:
            if compact(rows[0][0]) == word.text:
                return word.text
            raise ValueError(f"수치 재판독 불일치 · {word.text} / {compact(rows[0][0])}")
        # On the unequipped +12 weapon, the detector box hugs "360" and
        # the tight reread gives only 0.94 despite correctly reading 360.
        # Leave room around the ink and require both new crops to agree with
        # the full-panel read. Do not override a confident contradiction.
        for px,py in ((5,3),(8,3)):
            padded = panel[max(0,y-py):bottom+py,max(0,x-px):right+px]
            enlarged = cv2.resize(padded, None, fx=2.5, fy=2.5)
            check, _ = self._engine()(enlarged, use_det=False, use_cls=False)
            if len(check or []) != 1 or check[0][1] < .97 or compact(check[0][0]) != word.text:
                raise ValueError(f"수치 재판독 미확인 · {word.text}")
        return word.text

    def _parse(self, panel, words, expected_slot):
        headers = {r+s: (rarity,slot) for r,rarity in RARITIES.items() for s,slot in SLOTS.items()}
        header = _one([w for w in words if w.text in headers and w.score >= .95 and 105 < w.x < 165], "장비 등급·부위")
        rarity, slot = headers[header.text]
        if expected_slot is not None and slot != expected_slot:
            raise ValueError("장비 부위가 다릅니다")
        level = _one([w for w in words if re.fullmatch(r"[1-9]\d?", w.text) and w.score >= .98
                      and 12 < w.x < 52 and abs(header.cy-w.cy) <= 30], "장비 레벨")
        enhance = _one([w for w in words if re.fullmatch(r"\+(?:[0-9]|1[0-5])", w.text)
                        and w.score >= .95 and 60 < w.x < 125 and abs(header.cy-w.cy) <= 45], "강화 단계")
        score_label = _one([w for w in words if w.text == "장비점수" and w.score >= .95 and 15 < w.x < 49], "장비 점수")
        set_words = [(w, s) for w in words for name,s in SETS.items()
                     if re.fullmatch(re.escape(name) + r"(?:\(?\d+/\d+\)?)?", w.text)
                     and w.score >= .94 and w.cy > score_label.cy + 20 and 45 < w.x < 100]
        set_word, item_set = _one(set_words, "장비 세트")
        labels = sorted([w for w in words if w.text in STAT_TYPES and w.score >= .95
                         and 15 < w.x < 82 and header.cy+60 < w.cy < score_label.cy], key=lambda w: w.cy)
        count = max(INITIAL_SUBSTATS[rarity], min(4, int(enhance.text)//3))
        if len(labels) != count+1 or not 43 <= labels[0].x <= 82:
            raise ValueError("주 능력치 또는 부옵 수가 맞지 않습니다")
        stats = []
        for i, label in enumerate(labels):
            if i:
                gap = label.cy - labels[i-1].cy
                if not (14 < label.x < 52 and (33 <= gap <= 62 if i == 1 else 21 <= gap <= 31)):
                    raise ValueError("장비 능력치 행 배열이 다릅니다")
            numbers = [w for w in words if 277 <= w.right <= 309 and w.score >= .95
                       and re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)%?", w.text)
                       and abs(w.cy-label.cy) <= 6]
            number = self._reread_value(panel, _one(numbers, label.text))
            stats.append(parse_stat(label.text, number))
        score = _one([w for w in words if 277 <= w.right <= 309 and
                      abs(w.cy-score_label.cy) <= 6 and w.score >= .95 and w.text.isdecimal()], "장비 점수 수치")
        owner_label = [w for w in words if re.fullmatch(r"[가-힣·]+", w.text) and w.score >= .95
                       and set_word.cy + 140 < w.cy < set_word.cy + 190 and 85 < w.x < 145]
        result = {"complete": True, "errors": [], "slot": slot, "rarity": rarity, "set": item_set,
                  "level": int(level.text), "enhance": int(enhance.text), "main": stats[0],
                  "substats": stats[1:], "gearScore": int(score.text),
                  "ownerName": owner_label[0].text if len(owner_label) == 1 else None}
        _, errors = _identity(result, observation=True)
        if errors:
            raise ValueError(", ".join(errors))
        return result

    def read(self, frame, expected_slot=None):
        rgb = np.asarray(frame)
        if rgb.shape[:2] == (752, 1282):
            rgb = rgb[31:751, 1:1281]
        if rgb.shape != (720, 1280, 3) or rgb.dtype != np.uint8:
            return {"complete": False, "errors": ["지원하지 않는 장비 화면 크기"]}
        boxes = _tooltip_boxes(rgb)
        if len(boxes) != 1:
            return {"complete": False, "errors": ["장비 상세창을 특정할 수 없습니다"]}
        left, top, right, bottom = boxes[0]
        panel = cv2.cvtColor(rgb[top:bottom, left:right], cv2.COLOR_RGB2BGR)
        view = cv2.resize(panel, None, fx=1.5, fy=1.5)
        rows, _ = self._engine()(view, use_cls=False)
        words = []
        for polygon, text, confidence in rows or []:
            coords = np.asarray(polygon, dtype=float)/1.5
            x,y = coords.min(axis=0)
            w,h = coords.max(axis=0) - (x,y)
            words.append(_Word(compact(text), float(confidence), x,y,w,h))
        try:
            result = self._parse(panel, words, expected_slot)
        except ValueError as error:
            result = {"complete": False, "errors": [str(error)]}
        result["tooltipBox"] = [left, top, right, bottom]
        return result

    observe = read
