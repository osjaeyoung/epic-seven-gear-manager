"""Send timed Space bursts to one verified Epic Seven PC window until stopped."""
import ctypes
from ctypes import wintypes
import math
import threading
import time


KEY_HOLD_SECONDS = 0.030
VK_SPACE = 0x20


def validate_timing(cycle_seconds, interval_seconds, presses_per_cycle):
    """Times are measured between starts. The last key must fit in its cycle."""
    if isinstance(presses_per_cycle, bool) or not isinstance(presses_per_cycle, int) or presses_per_cycle < 1:
        raise ValueError("회당 입력 횟수는 1 이상의 정수로 입력하세요.")
    for value in (cycle_seconds, interval_seconds):
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not 0 < value <= threading.TIMEOUT_MAX or not math.isfinite(value)):
            raise ValueError("반복 주기와 스페이스 간격은 양의 시간으로 입력하세요.")
    if presses_per_cycle > 1 and interval_seconds < KEY_HOLD_SECONDS:
        raise ValueError("스페이스 간격은 30ms 이상으로 입력하세요.")
    # Compare the count, rather than multiplying an unbounded user integer by a float.
    if cycle_seconds < KEY_HOLD_SECONDS or presses_per_cycle - 1 > (
            cycle_seconds - KEY_HOLD_SECONDS + 1e-9) / interval_seconds:
        raise ValueError("한 묶음의 스페이스 입력이 모두 끝나도록 반복 주기를 늘려 주세요.")


def _game_window(window):
    return (window is not None and bool(window.hwnd) and bool(window.pid)
            and window.class_name == "GLFW30"
            and window.process_name.lower() in {"epicseven.exe", "epic7.exe"}
            and window.client_size[0] >= 320 and window.client_size[1] >= 180)


class _SpaceTarget:
    def __init__(self, window, finder, visible, post, scan):
        self.window = window
        self.finder = finder
        self.visible = visible
        self.post = post
        self.down_flags = 1 | (scan << 16)

    def send(self, release=False):
        from ..backend.input.win32 import WM_KEYDOWN, WM_KEYUP

        current = self.finder.get_window_info(self.window.hwnd)
        if (current is None or current.hwnd != self.window.hwnd or current.pid != self.window.pid
                or current.class_name != self.window.class_name
                or current.process_name.lower() != self.window.process_name.lower()):
            raise ValueError("연결한 에픽세븐 창이 닫히거나 바뀌어 스페이스 반복을 중지했습니다.")
        if not release and (current.is_minimized or not self.visible(current.hwnd)):
            raise ValueError("에픽세븐 창이 최소화되거나 숨겨져 스페이스 반복을 중지했습니다.")
        message = WM_KEYUP if release else WM_KEYDOWN
        flags = self.down_flags | (0xC0000000 if release else 0)
        if not self.post(current.hwnd, message, VK_SPACE, flags):
            code = ctypes.get_last_error()
            raise OSError(f"게임 창으로 스페이스 입력을 보내지 못했습니다. Windows 오류 {code}.")


def _open_target():
    from ..finder.window_finder import WindowFinder
    from .windows_access import _api

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    visible = _api(user32, "IsWindowVisible", [wintypes.HWND], wintypes.BOOL)
    windows = [w for w in WindowFinder.find_all_windows() if _game_window(w)
               and w.title in WindowFinder.DEFAULT_TARGET_TITLES and not w.is_minimized and visible(w.hwnd)]
    if len(windows) != 1:
        raise ValueError("에픽세븐 PC 게임 창 하나를 최소화하지 않은 상태로 열어 주세요.")
    post = _api(user32, "PostMessageW", [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM],
                wintypes.BOOL)
    map_key = _api(user32, "MapVirtualKeyW", [wintypes.UINT, wintypes.UINT], wintypes.UINT)
    return _SpaceTarget(windows[0], WindowFinder, visible, post, map_key(VK_SPACE, 0))


def run_theater_skip(stop_event, *, cycle_seconds=1.0, interval_seconds=0.15, presses_per_cycle=5,
                     on_press=None):
    """Run in a worker; on_press receives the total pairs sent, not scenes cleared."""
    validate_timing(cycle_seconds, interval_seconds, presses_per_cycle)
    if stop_event.is_set():
        return 0
    target = _open_target()
    total = 0
    gap_after_last = cycle_seconds - (presses_per_cycle - 1) * interval_seconds
    while not stop_event.is_set():
        for index in range(presses_per_cycle):
            if stop_event.is_set():
                return total
            started = time.monotonic()
            target.send()
            try:
                stop_event.wait(KEY_HOLD_SECONDS)
            finally:
                target.send(release=True)
            total += 1
            if on_press is not None:
                on_press(total)
            gap = gap_after_last if index == presses_per_cycle - 1 else interval_seconds
            # Start the next delay from the actual tap; do not queue missed bursts after a stall.
            if stop_event.wait(max(0.0, started + gap - time.monotonic())):
                return total
    return total
