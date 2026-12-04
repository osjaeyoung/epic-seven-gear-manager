"""Offline regression for one wheel notch moving nearly three inventory rows."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from src.gear_cleanup.live_port import LiveCleanupPort, _grid_scroll_pixels
from src.gear_cleanup.live_vision import COLUMNS
from src.gear_cleanup.runner import Card, View


class CleanupScrollTest(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(723)
        self.pattern = rng.integers(0, 2, size=(2000, 52 * 4), dtype=np.uint8) * 200
        device = SimpleNamespace(wheel_down_one=Mock(return_value=True))
        self.port = LiveCleanupPort(device, object(), detail=object(), dialogs=object(), vision=object())
        self.port.cancelled = lambda: False
        self.wheel = device.wheel_down_one
        self.view = View("inventory", tuple(Card(None, (x, y, x+174, y+122), False)
                         for x in COLUMNS for y in (145,274,403,532)))

    def frame(self, offset):
        frame = np.zeros((720, 1280, 3), np.uint8)
        for i, x in enumerate(COLUMNS):
            frame[:, x+119:x+171] = self.pattern[offset:offset+720, i*52:(i+1)*52, None]
        return frame

    def request(self, offset, probe=False):
        self.port.frame = self.frame(offset)
        self.wheel.reset_mock()
        self.assertTrue(self.port._scroll_grid(self.view, probe))
        return self.wheel.call_count

    def test_three_rows_per_notch(self):
        self.assertEqual(_grid_scroll_pixels(self.frame(0), self.frame(378)), 378)
        self.assertEqual([self.request(n) for n in (0,378,756)], [1,1,1])
        self.assertEqual(self.port.wheel_rows, 3)

    def test_one_row_per_notch(self):
        self.assertEqual([self.request(n) for n in (0,129,258)], [1,1,4])
        self.assertEqual(self.request(774, probe=True), 1)

    def test_partial_bottom_row_does_not_add_a_wheel_notch(self):
        self.assertEqual([self.request(n) for n in (0,129,258)], [1,1,4])
        self.view = View("inventory", tuple(card for card in self.view.cards
                                            if card.box[1] != 532 or card.box[0] in COLUMNS[:2]))
        self.assertEqual(self.request(774), 3)

    def test_unmeasured_or_stationary_view(self):
        self.assertEqual([self.request(0) for _ in range(3)], [1,1,1])
        self.assertEqual(self.port.wheel_samples, 0)
        blank = np.zeros((720, 1280, 3), np.uint8)
        self.assertIsNone(_grid_scroll_pixels(blank,blank))

if __name__ == "__main__":
    unittest.main()
