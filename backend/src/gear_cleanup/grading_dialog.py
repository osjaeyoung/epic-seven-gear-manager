"""Configure the local gear grader and compare two policies on one export."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, ttk

from .account_review import generate_report, open_enhancement_report, publish_report_link
from .completed_store import read_completed
from .grading_settings import default_settings, load_settings, save_settings, validate_settings
from .matching import load_export


FIELDS = (
    ("targetHit", "적중 세트", 0, 150),
    ("targetCrit", "치명 세트", 0, 150),
    ("targetOther", "다른 세트", 0, 150),
    ("keepLeft", "무기·투구·갑옷", 0, 150),
    ("keepRight", "목걸이·반지·신발", 0, 150),
    ("flatHitLimit", "깡공·깡방·깡생 추가 강화 합계", 1, 6),
    ("minUseful", "일반 시험 · 같은 빌드의 유효 비깡옵 수", 1, 4),
    ("trialPercent", "목표점 도달 방향 최소 비율 (%)", 1, 100),
)
FLAGS = (("rejectFlatMain", "우측 장비의 깡공·깡방·깡생 주옵 정리"),
         ("allowConcentration", "검증된 몰빵은 유효 비깡옵 2줄부터 허용"))


@dataclass
class GradeSnapshot:
    sha: str
    total: int
    eligible: set
    counts: dict
    records: dict


def _results(directory):
    report = json.loads((directory / "gear-review.json").read_text(encoding="utf-8-sig"))
    summary = report["summary"]
    manifest = json.loads((directory / "full-targets.json").read_text(encoding="utf-8-sig"))
    if summary["sourceSha256"] != manifest["source"]["sha256"]:
        raise ValueError("보고서와 정리 대상 명단의 원본이 다릅니다. 다시 판정하세요.")
    ids = {entry["id"] for entry in manifest["targets"]}
    actions = summary["actionCounts"]
    counts = {"인벤 미처리 정리 대상": len(ids),
              "인벤 수동 확인": summary.get("inventoryManualReview", len(manifest.get("excluded", []))),
              "보관함 정리 추천": summary["storageDiscardCandidates"],
              "강화 시험": actions.get("강화 시험", 0), "보관": actions.get("보관", 0),
              "보관 중 미보유 영웅용": sum(row.get("qualityBasis") == "future_reserve" and row["status"] == "보관"
                                     for row in report["records"]),
              "교체 후 정리": actions.get("교체 후 정리", 0), "이계 장비 전체 · 수동 처리": summary["manualChaosItems"]}
    return GradeSnapshot(summary["sourceSha256"], summary["total"], ids, counts,
                         {str(row["id"]): row for row in report["records"]})


def compare_grades(gear, current, proposed):
    before_dir = generate_report(gear, current)
    before = _results(before_dir)
    after_dir = before_dir if current == proposed else generate_report(gear, proposed)
    after = before if before_dir == after_dir else _results(after_dir)
    if before.sha != after.sha:
        raise ValueError("비교 도중 gear 파일이 바뀌었습니다. 다시 판정하세요.")
    completed = read_completed(gear, after.sha)
    old_targets, new_targets = before.eligible - completed, after.eligible - completed
    before.counts["인벤 미처리 정리 대상"] = len(old_targets)
    after.counts["인벤 미처리 정리 대상"] = len(new_targets)
    added, removed = new_targets - old_targets, old_targets - new_targets
    changed = []
    for ids, direction in ((added, "신규 포함"), (removed, "제외")):
        for key in sorted(ids, key=lambda k: (-after.records[k]["speed"], k)):
            old, new = before.records[key], after.records[key]
            changed.append({"id": key, "direction": direction, "speed": new["speed"],
                            "gear": f"{new['set']} · {new['slot']}", "label": new["findLabel"],
                            "before": old["status"], "after": new["status"], "build": new["build"] or "—",
                            "old_reason": old["reason"], "new_reason": new["reason"]})
    published = publish_report_link(gear, after_dir) if current == proposed else None
    return {"source": after.sha, "total": after.total, "before": before.counts, "after": after.counts, "published": published,
            "added": len(added), "removed": len(removed), "changes": changed, "html": after_dir / "장비판정.html"}


class GradingDialog(tk.Toplevel):
    def __init__(self, parent, gear_path, on_apply=None, *, on_close=None):
        settings = load_settings()
        super().__init__(parent)
        self.title("장비 판정 기준")
        if on_apply is not None:
            self.transient(parent)
        self.resizable(True, True)
        self.on_apply = on_apply
        self.on_close = on_close
        self.gear = tk.StringVar(self, value=str(gear_path))
        self.fields = {}
        self.inputs = []
        self.messages = queue.Queue()
        self.worker = None
        self.poll_handle = None
        self.result = None
        self.theater_dialog = None
        self.status = tk.StringVar(self, value="비교할 gear 파일과 판정 기준을 선택하세요.")
        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)
        file_row = ttk.Frame(frame)
        file_row.pack(fill="x", pady=(0, 8))
        ttk.Button(file_row, text="월광극장 스킵", command=self.open_theater).pack(side="right", padx=(8, 0))
        ttk.Label(file_row, text="gear 파일").pack(side="left", padx=(0, 8))
        source = ttk.Entry(file_row, textvariable=self.gear, width=60)
        source.pack(side="left", fill="x", expand=True)
        browse = ttk.Button(file_row, text="찾기", command=self.browse)
        browse.pack(side="left", padx=(5, 0))
        self.inputs.extend((source, browse))

        columns = ttk.Frame(frame)
        columns.pack(fill="x")
        columns.columnconfigure((0, 1), weight=1)
        target = ttk.LabelFrame(columns, text="강화 시험 목표 (빌드별 비교점수)", padding=6)
        target.grid(row=0, column=0, sticky="nsew", padx=(0, 3))
        keep = ttk.LabelFrame(columns, text="보관선 (빌드별 비교점수)", padding=6)
        keep.grid(row=0, column=1, sticky="nsew", padx=(3, 0))
        trial = ttk.LabelFrame(frame, text="정리·강화 시험 조건", padding=6)
        trial.pack(fill="x", pady=6)
        for position, (key, label, low, high) in enumerate(FIELDS):
            group = target if position < 3 else keep if position < 5 else trial
            row = position if position < 3 else position - 3 if position < 5 else position - 5
            variable = tk.StringVar(self, str(settings[key]))
            self.fields[key] = variable
            ttk.Label(group, text=label).grid(row=row, column=0, sticky="w", padx=(0, 14), pady=2)
            control = ttk.Spinbox(group, from_=low, to=high, width=5, textvariable=variable)
            control.grid(row=row, column=1, sticky="w", pady=2)
            self.inputs.append(control)
        ttk.Label(trial, text="회부터 정리 · 속도 보호 우선").grid(row=0, column=2, sticky="w", padx=6)
        ttk.Label(trial, text="통상 강화 방향 중 목표점에 도달하는 비율").grid(row=2, column=2, sticky="w", padx=6)
        for column, (key, label) in enumerate(FLAGS):
            variable = tk.BooleanVar(self, value=settings[key])
            self.fields[key] = variable
            control = ttk.Checkbutton(trial, variable=variable, text=label)
            control.grid(row=3, column=column * 2, columnspan=2, sticky="w", pady=4)
            self.inputs.append(control)
        ttk.Label(trial, wraplength=570, justify="left", text=(
            "속도 주옵 신발과 부옵 속도 20에 닿는 장비는 보호합니다. 남은 강화는 회당 최대 +4와 가능한 재련을 반영합니다.\n"
            "강화 시험은 실레나 빌드로 평가합니다. 속도 세트는 속도 주옵 또는 부옵이 있어야 시험합니다.\n"
            "미보유 영웅용으로 보관한 장비는 HTML의 세부 판정에서 영웅과 이유를 확인할 수 있습니다."
        )).grid(row=4, column=0, columnspan=4, sticky="w", pady=(2, 3))

        controls = ttk.Frame(frame)
        controls.pack(fill="x", pady=(0, 6))
        reset = ttk.Button(controls, text="기본값 복원", command=self.reset)
        reset.pack(side="left")
        preview = ttk.Button(controls, text="판정 미리보기", command=self.preview)
        preview.pack(side="left", padx=5)
        self.inputs.extend((reset, preview))
        self.html_button = ttk.Button(controls, text="장비 판정·강화 추천 HTML", command=self.open_html, state="disabled")
        self.html_button.pack(side="left")
        self.changes_button = ttk.Button(controls, text="변경된 장비 보기", command=self.show_changes, state="disabled")
        self.changes_button.pack(side="left", padx=5)

        self.table = ttk.Treeview(frame, columns=("label", "before", "after", "delta"), show="headings", height=8)
        for key, label, width in (("label", "판정", 170), ("before", "현재 기준", 98),
                                  ("after", "입력한 기준", 98), ("delta", "차이", 64)):
            self.table.heading(key, text=label)
            self.table.column(key, width=width, anchor="w" if key == "label" else "e")
        self.table.pack(fill="both", expand=True)
        ttk.Label(frame, textvariable=self.status, wraplength=590, justify="left").pack(anchor="w", pady=7)
        actions = ttk.Frame(frame)
        actions.pack(fill="x")
        apply_label = "기준 저장 · 정리 목록에 적용" if on_apply else "판정 기준 저장"
        self.apply_button = ttk.Button(actions, text=apply_label, command=self.apply, state="disabled")
        self.apply_button.pack(side="right")
        ttk.Button(actions, text="닫기", command=self.close).pack(side="right", padx=5)
        for var in (self.gear, *self.fields.values()):
            var.trace_add("write", self.invalidate)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.grab_set()

    def invalidate(self, *_):
        self.result = None
        self.table.delete(*self.table.get_children())
        self.html_button.configure(state="disabled")
        self.changes_button.configure(state="disabled")
        self.apply_button.configure(state="disabled")
        self.status.set("현재 설정으로 판정 미리보기를 실행하세요.")

    def browse(self):
        source = filedialog.askopenfilename(parent=self, title="판정할 gear 파일 선택",
                                            filetypes=[("Fribbels 장비", "*.txt *.json"), ("모든 파일", "*.*")])
        if source:
            self.gear.set(source)

    def open_theater(self):
        from .theater_dialog import TheaterDialog
        if self.theater_dialog is None or not self.theater_dialog.winfo_exists():
            self.theater_dialog = TheaterDialog(self)
        else:
            self.theater_dialog.lift()
        return self.theater_dialog

    def reset(self):
        defaults = default_settings()
        for key, var in self.fields.items():
            var.set(defaults[key])

    def values(self):
        result = default_settings()
        for key, label, low, high in FIELDS:
            value = self.fields[key].get().strip()
            if not value.isascii() or not value.isdecimal() or not low <= int(value) <= high:
                raise ValueError(f"{label} 값은 {low}~{high} 사이의 정수로 입력하세요.")
            result[key] = int(value)
        for key, _ in FLAGS:
            result[key] = self.fields[key].get()
        return validate_settings(result)

    def preview(self):
        if self.worker is not None:
            return
        self.invalidate()
        try:
            gear = Path(self.gear.get()).expanduser().resolve(strict=True)
            if not gear.is_file():
                raise ValueError("판정할 gear 파일을 선택하세요.")
            proposed, current = self.values(), load_settings()
        except (OSError, ValueError) as error:
            self.status.set(str(error))
            return
        for widget in self.inputs:
            widget.state(["disabled"])
        self.status.set("같은 장비 파일을 두 기준으로 판정하고 있습니다…")
        def run():
            try:
                comparison = compare_grades(gear, current, proposed)
                self.messages.put((gear, current, proposed, comparison, None))
            except Exception as error:
                self.messages.put((gear, current, proposed, None, str(error)))
        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()
        self.poll_handle = self.after(100, self.finish_preview)

    def finish_preview(self):
        try:
            gear, current, proposed, comparison, error = self.messages.get_nowait()
        except queue.Empty:
            self.poll_handle = self.after(100, self.finish_preview)
            return
        self.poll_handle = None
        self.worker = None
        for widget in self.inputs:
            widget.state(["!disabled"])
        if error is not None:
            self.status.set(f"판정 실패 · {error}")
            return
        self.result = gear, current, proposed, comparison
        for label, after in comparison["after"].items():
            before = comparison["before"][label]
            self.table.insert("", "end", values=(label, before, after, f"{after-before:+d}"))
        self.status.set(f"장비 {comparison['total']:,}개 · 인벤 정리 대상에 새로 포함 {comparison['added']:,}개"
                        f" · 제외 {comparison['removed']:,}개"
                        + (f" · HTML 위치 · {comparison['published']}" if comparison["published"] else ""))
        self.html_button.state(["!disabled"])
        self.apply_button.state(["!disabled"])
        if comparison["changes"]:
            self.changes_button.state(["!disabled"])

    def show_changes(self):
        if not self.result or not self.result[3]["changes"]:
            return
        changes = self.result[3]["changes"]
        window = tk.Toplevel(self)
        window.title("인벤 정리 대상에 포함되거나 제외된 장비")
        window.transient(self)
        window.geometry("850x460")
        frame = ttk.Frame(window, padding=10)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        headers = (("direction", "변경", 75), ("id", "장비 ID", 95), ("speed", "속도", 45),
                   ("gear", "세트 · 부위", 120), ("before", "이전 판정", 80), ("after", "새 판정", 80),
                   ("build", "새 기준의 추천 빌드", 220))
        grid = ttk.Treeview(frame, columns=[key for key, _, _ in headers], show="headings", selectmode="browse")
        for key, title, width in headers:
            grid.heading(key, text=title)
            grid.column(key, width=width, minwidth=40, anchor="w")
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=grid.yview)
        grid.configure(yscrollcommand=scrollbar.set)
        grid.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        detail = tk.StringVar(window)
        ttk.Label(frame, textvariable=detail, wraplength=785, justify="left").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))
        for index, entry in enumerate(changes):
            grid.insert("", "end", iid=str(index), values=tuple(entry[key] for key, _, _ in headers))

        def select(*_):
            selection = grid.selection()
            if selection:
                entry = changes[int(selection[0])]
                detail.set(f"{entry['label']}\n이전 기준 · {entry['old_reason']}\n새 기준 · {entry['new_reason']}")

        def close():
            window.destroy()
            self.grab_set()

        grid.bind("<<TreeviewSelect>>", select)
        grid.selection_set("0")
        select()
        window.protocol("WM_DELETE_WINDOW", close)
        ttk.Button(frame, text="닫기", command=close).grid(row=2, column=0, columnspan=2, sticky="e")
        window.grab_set()
        return window

    def open_html(self):
        if self.result:
            open_enhancement_report(self.result[3]["html"].parent, self.status.set, gear_path=self.result[0])

    def apply(self):
        if not self.result:
            return
        gear, current, proposed, comparison = self.result
        try:
            if load_settings() != current:
                self.invalidate()
                raise ValueError("미리보기 후 저장된 기준이 바뀌었습니다. 다시 판정하세요.")
            if load_export(gear)["sha256"] != comparison["source"]:
                self.invalidate()
                raise ValueError("미리보기 후 gear 파일이 바뀌었습니다. 다시 판정하세요.")
            save_settings(proposed)
            entry = publish_report_link(gear, comparison["html"].parent)
        except (OSError, ValueError) as error:
            self.status.set(str(error))
            return
        if self.on_apply:
            self.close()
            self.on_apply(gear)
        else:
            self.apply_button.state(["disabled"])
            self.status.set(f"판정 기준을 저장했습니다. 강화 추천 HTML 위치 · {entry}"
                            if entry else "판정 기준을 저장했습니다. 이 창에서 강화 추천 HTML을 열 수 있습니다.")

    def close(self):
        if self.poll_handle is not None:
            self.after_cancel(self.poll_handle)
        self.destroy()
        if self.on_close:
            self.on_close()
