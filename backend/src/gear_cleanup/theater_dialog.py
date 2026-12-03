"""Manual controls for Space key repeats in the Epic Seven PC client."""
import json
import os
from pathlib import Path
import queue
from tempfile import NamedTemporaryFile
import threading
import tkinter as tk
from tkinter import ttk

from .theater_skip import run_theater_skip, validate_timing
from .runtime_paths import DATA_ROOT


SETTINGS_PATH = DATA_ROOT / "config" / "gear-theater.json"
DEFAULT_TIMING = {"cycle_seconds": 1.0, "interval_seconds": 0.15, "presses_per_cycle": 5}


def _load_timing():
    try:
        stored = json.loads(SETTINGS_PATH.read_text(encoding="utf-8-sig"))
        timing = {key: stored[key] for key in DEFAULT_TIMING}
        validate_timing(**timing)
        return timing
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return DEFAULT_TIMING.copy()


def _save_timing(timing):
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=SETTINGS_PATH.parent, delete=False) as f:
        temporary = Path(f.name)
    try:
        temporary.write_text(json.dumps(timing, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, SETTINGS_PATH)
    finally:
        temporary.unlink(missing_ok=True)


class TheaterDialog(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.title("월광극장 스킵")
        self.transient(parent)
        self.resizable(False, False)
        timing = _load_timing()
        self.cycle_var = tk.StringVar(self, value=str(timing["cycle_seconds"]))
        self.interval_var = tk.StringVar(self, value=str(timing["interval_seconds"]))
        self.count_var = tk.StringVar(self, value=str(timing["presses_per_cycle"]))
        self.status = tk.StringVar(self, value="월광극장 대화를 열고 시작하세요.")
        self.worker = None
        self.stop_event = threading.Event()
        self.messages = queue.SimpleQueue()
        self.timer = None
        self.closing = False
        self.sent = 0

        box = ttk.Frame(self, padding=14)
        box.pack(fill="both", expand=True)
        self.entries = []
        for row, (label, var) in enumerate((
            ("반복 주기 (초)", self.cycle_var),
            ("스페이스 입력 간격 (초)", self.interval_var),
            ("한 번에 누를 횟수", self.count_var),
        )):
            ttk.Label(box, text=label).grid(row=row, column=0, sticky="w", padx=(0, 20), pady=3)
            entry = ttk.Entry(box, textvariable=var, width=10)
            entry.grid(row=row, column=1, sticky="w", pady=3)
            self.entries.append(entry)
        ttk.Label(box, text="반복 주기는 한 묶음의 첫 입력부터 다음 묶음의 첫 입력까지입니다.",
                  wraplength=350).grid(row=3, columnspan=2, sticky="w", pady=(6, 2))
        ttk.Label(box, textvariable=self.status, wraplength=350).grid(row=4, columnspan=2, sticky="w", pady=5)
        actions = ttk.Frame(box)
        actions.grid(row=5, columnspan=2, sticky="ew", pady=(4, 0))
        self.start_button = ttk.Button(actions, text="시작", command=self.start)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(actions, text="정지", command=self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=5)
        ttk.Button(actions, text="닫기", command=self.close).pack(side="right")
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Destroy>", self._destroyed, add="+")
        self.grab_set()

    def start(self):
        if self.worker is not None or self.closing:
            return
        try:
            timing = {"cycle_seconds": float(self.cycle_var.get()), "interval_seconds": float(self.interval_var.get()),
                      "presses_per_cycle": int(self.count_var.get())}
        except (ValueError, OverflowError):
            self.status.set("주기와 간격은 초 단위 숫자, 횟수는 정수로 입력하세요.")
            return
        try:
            validate_timing(**timing)
            _save_timing(timing)
        except (ValueError, OSError, OverflowError) as exc:
            self.status.set(str(exc))
            return
        self.sent = 0
        self.stop_event = threading.Event()
        self.status.set("에픽세븐 창을 확인하는 중…")
        self.start_button.state(["disabled"])
        self.stop_button.state(["!disabled"])
        for entry in self.entries:
            entry.state(["disabled"])

        messages = self.messages
        stop_event = self.stop_event

        def run():
            try:
                sent = run_theater_skip(stop_event, **timing, on_press=lambda n: messages.put(("sent", n)))
                messages.put(("stopped", sent))
            except Exception as exc:
                messages.put(("error", str(exc)))

        # Let the worker release any key already down when the main window exits.
        self.worker = threading.Thread(target=run, name="moonlight-space", daemon=False)
        self.worker.start()
        self.timer = self.after(80, self._poll)

    def _poll(self):
        self.timer = None
        while True:
            try:
                event, value = self.messages.get_nowait()
            except queue.Empty:
                break
            if event == "sent":
                self.sent = value
                continue
            self.worker = None
            if self.closing:
                self.close()
                return
            if event == "stopped":
                self.status.set(f"정지됨 · 스페이스 {value}회 전송")
            else:
                self.status.set(f"중지됨 · {value} (전송 {self.sent}회)")
            self.stop_button.state(["disabled"])
            self.start_button.state(["!disabled"])
            for entry in self.entries:
                entry.state(["!disabled"])
            return
        if self.sent and not self.stop_event.is_set():
            self.status.set(f"반복 중 · 스페이스 {self.sent}회 전송")
        self.timer = self.after(80, self._poll)

    def stop(self):
        if self.worker is not None:
            self.stop_event.set()
            self.stop_button.state(["disabled"])
            self.status.set("정지 중…")

    def close(self):
        self.closing = True
        if self.worker is not None:
            self.stop()
            return
        self.destroy()
        if self.master.winfo_exists():
            self.master.grab_set()

    def _destroyed(self, event):
        if event.widget is self:
            self.stop_event.set()
            if self.timer is not None:
                self.after_cancel(self.timer)
                self.timer = None
