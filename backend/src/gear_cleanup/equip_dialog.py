"""Hero-specific equipment scan and equip controls for the Windows app."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .equip_plan import MODES, SLOT_LABELS, read_plan, resolve_slots
from .equip_filter_plan import choose_filters, describe_filters
from .equip_run import run_equip
from .matching import load_export
from .runtime_paths import DATA_ROOT


class EquipDialog(tk.Toplevel):
    def __init__(self, master, source, check_policy):
        export = load_export(source)
        super().__init__(master)
        self.title("영웅 장비 장착")
        self.geometry("825x690")
        self.minsize(725, 620)
        self.check_policy = check_policy
        self.source = Path(source)
        self.export = export
        self.builds = {}
        self.plan_hash = None
        self.job = None
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.stop_requested = Event()
        self.messages = SimpleQueue()
        self.closing = False
        self.log_file = None
        self.ids, self.enabled, self.notes = {}, {}, {}
        self.filter_notes = {}
        self.current_filters = tk.BooleanVar(value=False)
        self.controls = []
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(13, weight=1)
        self.headline = tk.StringVar(value=f"GEAR · {self.source.name} · {self.export['item_count']:,}개")
        ttk.Label(body, textvariable=self.headline, wraplength=700).grid(row=0, columnspan=4, sticky="w")
        ttk.Label(body, text="영웅").grid(row=1, column=0, sticky="w", pady=8)
        self.hero = tk.StringVar()
        self.combo = ttk.Combobox(body, textvariable=self.hero)
        self.combo.grid(row=1, column=1, sticky="ew", padx=(4, 8))
        self.combo.bind("<<ComboboxSelected>>", lambda _: self.populate())
        self.combo.bind("<Return>", lambda _: self.populate())
        self.controls.append(self.combo)
        self.add_button(body, "배분표 열기", self.browse, 1, 2)
        self.add_button(body, "직접 입력", self.manual, 1, 3)
        ttk.Label(body, text="게임에서 해당 영웅의 장비 관리를 열고 미리보기를 해제하세요. 다른 영웅의 장비를 찾으려면 ‘착용 장비 숨기기’를 끄세요. 동명 영웅은 원하는 개체를 직접 여세요.",
                  wraplength=690).grid(row=2, columnspan=4, sticky="w", pady=(0, 6))
        self.mode = tk.StringVar()
        ttk.Label(body, textvariable=self.mode, wraplength=690).grid(row=3, columnspan=4, sticky="w")
        for i, (slot, label) in enumerate(SLOT_LABELS.items(), 4):
            enabled, identifier, note = tk.BooleanVar(), tk.StringVar(), tk.StringVar()
            self.ids[slot], self.enabled[slot], self.notes[slot] = identifier, enabled, note
            check = ttk.Checkbutton(body, text=label, variable=enabled)
            check.grid(row=i, column=0, sticky="w")
            entry = ttk.Entry(body, textvariable=identifier, width=19)
            entry.grid(row=i, column=1, sticky="ew", padx=(4, 8), pady=2)
            self.controls.extend((check, entry))
            ttk.Label(body, textvariable=note, width=44, wraplength=345, justify="left").grid(row=i, column=2, columnspan=2, sticky="w")
            identifier.trace_add("write", lambda *_, s=slot: self.refresh_note(s))
        bar = ttk.Frame(body)
        bar.grid(row=10, columnspan=4, sticky="ew", pady=8)
        for label, commit in (("장비 찾기 연습", False), ("장착 실행", True)):
            btn = ttk.Button(bar, text=label, command=lambda c=commit: self.start(c))
            btn.pack(side="left", padx=(0, 6))
            self.controls.append(btn)
        self.stop = ttk.Button(bar, text="중지", command=self.stop_requested.set, state="disabled")
        self.stop.pack(side="left")
        resize = ttk.Button(bar, text="1280×720 맞추기", command=self.resize_client)
        resize.pack(side="left", padx=6)
        self.controls.append(resize)
        manual = ttk.Checkbutton(bar, text="현재 게임 필터 그대로 사용", variable=self.current_filters,
                                 command=self.refresh_filter_notes)
        manual.pack(side="right")
        self.controls.append(manual)
        self.status = tk.StringVar(value="영웅과 부위를 선택하세요.")
        ttk.Label(body, textvariable=self.status, wraplength=690).grid(row=11, columnspan=4, sticky="w")
        ttk.Label(body, text="진행 기록").grid(row=12, columnspan=4, sticky="w", pady=(6, 1))
        self.history = tk.Text(body, height=8, wrap="word", state="disabled")
        self.history.grid(row=13, columnspan=4, sticky="nsew")
        self.protocol("WM_DELETE_WINDOW", self.close)
        default = self.source.parent / "장비관리" / "영웅별_장비배분.json"
        if default.is_file():
            self.load(default)
        else:
            self.manual()

    def add_button(self, body, label, command, row, column):
        button = ttk.Button(body, text=label, command=command)
        button.grid(row=row, column=column, padx=2)
        self.controls.append(button)

    def browse(self):
        path = filedialog.askopenfilename(parent=self, title="영웅별 장비 배분표", filetypes=[("배분표", "*.json")],
                                          initialdir=str(self.source.parent))
        if path:
            self.load(Path(path))

    def load(self, path):
        try:
            digest, builds = read_plan(path)
            if not builds:
                raise ValueError("배분표에 영웅이 없습니다.")
        except (ValueError, OSError) as exc:
            messagebox.showerror("배분표 열기 실패", str(exc), parent=self)
            return
        self.plan_hash, self.builds = digest, builds
        self.combo.configure(values=list(builds))
        self.hero.set(next(iter(builds)))
        update = " · 다른 시점의 GEAR" if digest and digest != self.export["sha256"] else ""
        self.headline.set(f"{self.source.name} · 장비 {self.export['item_count']:,}개　|　{path.name} · 영웅 {len(builds)}명{update}")
        self.populate()

    def manual(self):
        self.hero.set("")
        self.populate()
        self.combo.focus_set()

    def populate(self):
        name = self.hero.get().strip()
        build = self.builds.get(name, {})
        justified = build.get("mode") not in {"held", "open", "unowned"}
        items = build.get("items", [])
        indexed = {piece["gear"]: piece for piece in items}
        available = {slot: (item, note) for slot, item, note in resolve_slots(self.export, items)}
        self.displayed_name = name
        self.stale_plan = bool(build and self.plan_hash and self.plan_hash != self.export["sha256"])
        self.mode.set(f"{MODES.get(build.get('mode'), '직접 입력')} · 부위별 실물 장비 ID를 입력하거나 진행할 부위를 체크하세요.")
        if self.stale_plan:
            self.mode.set("배분표와 GEAR의 기준 시점이 다릅니다. 최신 배분표를 열거나 ‘직접 입력’에서 실물 ID를 지정하세요.")
        for slot in SLOT_LABELS:
            piece = indexed.get(slot)
            item, note = available.get(slot, (None, ""))
            identifier = str(piece["id"]) if piece and piece.get("id") is not None else ""
            summary = describe_filters(choose_filters(item, self.export)) if item else ""
            self.filter_notes[slot] = (identifier, note, summary)
            self.ids[slot].set(identifier)
            self.enabled[slot].set(bool(item and justified and not self.stale_plan))

    def refresh_note(self, slot):
        identifier, note, summary = self.filter_notes.get(slot, ("", "", ""))
        if self.ids[slot].get().strip() != identifier:
            text = ""
            if self.ids[slot].get().strip():
                text = "현재 게임 필터로 탐색" if self.current_filters.get() else "직접 입력 · 실행 시 필터 계산"
        elif not summary:
            text = note
        elif self.current_filters.get():
            text = "현재 게임 필터로 탐색"
        else:
            text = summary
        if identifier and self.ids[slot].get().strip() == identifier and "별도" in note:
            text += "\n" + note
        self.notes[slot].set(text)

    def refresh_filter_notes(self):
        for slot in SLOT_LABELS:
            self.refresh_note(slot)

    def append(self, line):
        self.history.configure(state="normal")
        self.history.insert("end", str(line) + "\n")
        self.history.see("end")
        self.history.configure(state="disabled")
        if self.log_file:
            try:
                with self.log_file.open("a", encoding="utf-8") as stream:
                    stream.write(f"{datetime.now():%H:%M:%S} {line}\n")
            except OSError:
                self.log_file = None

    def notify(self, message):
        self.status.set(message)
        self.append(message)

    def new_log(self):
        folder = DATA_ROOT / "outputs" / "gear-equip-runs"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            self.log_file = folder / f"{datetime.now():%Y%m%d-%H%M%S-%f}.log"
            self.append(f"실행 기록 · {self.log_file}")
        except OSError:
            self.log_file = None

    def resize_client(self):
        if self.job or self.closing:
            return
        self.new_log()
        self.notify("게임 창을 1280×720으로 맞추고 연결을 확인합니다.")
        self.update_idletasks()
        from .control_panel import verified_client
        device, message, _ = verified_client(resize=True)
        if device is not None:
            device.close()
        self.notify(message)

    def start(self, commit):
        if self.job or self.closing:
            return
        self.new_log()
        self.notify("장착 실행 준비 중" if commit else "장비 찾기 연습 준비 중")
        self.update_idletasks()
        if not self.check_policy():
            if self.winfo_exists():
                self.notify("업데이트 정책 확인으로 실행이 중단되었습니다.")
            return
        name = self.hero.get().strip()
        if not name:
            self.notify("게임에 표시되는 영웅 이름을 입력하세요.")
            return
        if self.displayed_name and self.displayed_name != name:
            self.populate()
            if name not in self.builds:
                self.notify("새로 입력한 영웅의 실물 장비 ID와 진행할 부위를 지정하세요.")
                return
        if self.stale_plan:
            self.notify("최신 GEAR와 일치하는 배분표를 열거나 ‘직접 입력’을 선택하세요.")
            return
        pieces = [{"gear": s, "id": self.ids[s].get().strip()} for s in SLOT_LABELS if self.enabled[s].get()]
        if not pieces:
            self.notify("선택된 부위가 없습니다. 예약·수동 장비는 진행할 부위 왼쪽을 체크하세요.")
            return
        try:
            export = load_export(self.source)
        except (ValueError, OSError) as exc:
            self.notify(f"GEAR 읽기 실패 · {exc}")
            return
        if export["sha256"] != self.export["sha256"]:
            self.export = export
            self.populate()
            self.notify("GEAR가 갱신되어 대상 목록을 다시 읽었습니다. 확인 후 실행하세요.")
            return
        resolved = resolve_slots(export, pieces)
        invalid = [f"{SLOT_LABELS[s]} · {note}" for s, item, note in resolved if item is None]
        if invalid:
            self.notify("건너뛴 부위 · " + " / ".join(invalid))
        targets = [item for _, item, _ in resolved if item is not None]
        if not targets:
            return
        self.stop_requested.clear()
        for control in self.controls:
            control.configure(state="disabled")
        self.stop.configure(state="normal")
        action = "장착" if commit else "찾기 연습"
        self.status.set(f"{name} · {action} 진행 중")
        self.append(f"{name} · {action} · " + ", ".join(SLOT_LABELS[item["gear"]] for item in targets))
        self.job = self.executor.submit(run_equip, name, targets, export, commit=commit, auto_filters=not self.current_filters.get(),
                                        log=self.messages.put, cancelled=self.stop_requested.is_set)
        self.after(150, self.poll)

    def poll(self):
        while True:
            try:
                line = self.messages.get_nowait()
                self.append(line)
                if not self.closing:
                    self.status.set(line)
            except Empty:
                break
        if not self.job.done():
            self.after(150, self.poll)
            return
        try:
            result = self.job.result()
            self.notify(result["message"])
            for slot in result["slots"]:
                self.append(f"{SLOT_LABELS.get(slot['slot'], slot['slot'])} · {slot['message'] or '진행 전'}")
            self.append(f"검증 {result['verified']}개 · 이번에 장착 확인 {result['applied']}개 · 남은 부위 {result['pending']}개")
        except Exception as exc:
            self.notify(f"장착 작업 중지 · {type(exc).__name__} · {exc}")
        self.job = None
        if self.closing:
            self.close()
            return
        for control in self.controls:
            control.configure(state="normal")
        self.stop.configure(state="disabled")

    def close(self):
        self.closing = True
        if self.job:
            self.stop_requested.set()
            self.status.set("현재 화면 확인을 마치고 닫습니다.")
            return
        self.executor.shutdown(wait=False)
        self.destroy()
