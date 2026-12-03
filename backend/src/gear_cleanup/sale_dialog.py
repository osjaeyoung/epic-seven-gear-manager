"""Recognize equipment-sale confirmation, never a generic confirm dialog.

Korean text is transaction evidence here. No default confirmation coordinate
is guessed: the button must be detected in the current frame. This recognizer
needs a real in-game sale-dialog fixture before a live release is certified.
"""
from __future__ import annotations

import re
import cv2
import numpy as np

from .reader import GearDetailReader, compact


def interpret_sale_records(records: list[dict]) -> dict:
    good = [r for r in records if r.get("confidence", 0) >= .93]
    central = [r for r in good if 140 <= (r["box"][0]+r["box"][2])/2 <= 1140
               and 130 <= (r["box"][1]+r["box"][3])/2 <= 650]
    text = " ".join(compact(r["text"]) for r in central)
    result = {"recognized": False, "count": None, "confirm_box": None,
              "cancel_box": None, "evidence": central}
    # Sale must be explicitly about equipment; the inventory toolbar's 판매
    # alone is not a modal and is outside the central vertical range.
    if not ("판매" in text and "장비" in text):
        return result
    if any(word in text for word in ("추출하시", "구매하시", "판매완료", "판매되었습니다")):
        return result
    cancels = [r for r in central if compact(r["text"]) == "취소"]
    confirms = [r for r in central if compact(r["text"]) in {"확인", "판매"}]
    pairs = [(a, b) for a in cancels for b in confirms
             if a["box"][2] < b["box"][0]
             and abs((a["box"][1]+a["box"][3]-b["box"][1]-b["box"][3])/2) < 22
             and min(a["box"][1], b["box"][1]) > 300]
    if len(pairs) != 1:
        return result
    counts = set(int(n) for n in re.findall(r"(?<!\d)(\d{1,3})개", text))
    if len(counts) > 1 or any(n < 1 or n > 20 for n in counts):
        return result
    cancel, confirm = pairs[0]
    result.update(recognized=True, count=next(iter(counts), None),
                  confirm_box=confirm["box"], cancel_box=cancel["box"])
    return result


class SaleDialogReader:
    def __init__(self, reader: GearDetailReader):
        self.reader = reader

    def read(self, rgb: np.ndarray) -> dict:
        if rgb.shape != (720, 1280, 3):
            return {"recognized": False}
        rows, _ = self.reader._engine()(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), use_cls=False)
        records = []
        for points, text, confidence in rows or []:
            p = np.asarray(points)
            records.append({"text": text, "confidence": float(confidence),
                            "box": [float(p[:,0].min()), float(p[:,1].min()),
                                    float(p[:,0].max()), float(p[:,1].max())]})
        return interpret_sale_records(records)
