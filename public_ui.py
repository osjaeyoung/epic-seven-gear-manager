"""The public Windows application's grading and inventory workflow."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import NamedTemporaryFile
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser

from src.gear_cleanup.runtime_paths import DATA_ROOT
from src.gear_cleanup.completed_store import REVIEW_DIRECTORY
from src.gear_cleanup.update_policy import check_policy


FIELDS = (
    ("targetHit", "적중 세트 목표 점수", 75, 0, 150),
    ("targetCrit", "치명 세트 목표 점수", 80, 0, 150),
    ("targetOther", "기타 세트 목표 점수", 70, 0, 150),
    ("minUseful", "일반 시험 최소 유효 부옵 수", 3, 1, 4),
    ("trialPercent", "목표에 닿는 강화 방향의 최소 비율 (%)", 25, 1, 100),
)
DEFAULTS = {**{key: value for key, _, value, _, _ in FIELDS}, "allowConcentration": True}
REPORT_JSON = "장비판정.json"
REPORT_HTML = "장비판정.html"
HELP = (
    ("어떤 장비를 비교하나요?",
     "세트·부위·주옵을 함께 쓰는 PvP 역할을 찾고, 그 역할에 유효한 부옵과 실제 강화 횟수를 봅니다. "
     "예를 들어 치명 딜러에게 공격력·치명확률·치명피해가 함께 붙으면 세 부옵이 같은 목적에 기여합니다. "
     "판정표의 역할점수는 게임의 장비 점수와 계산 방식이 다릅니다. "
     "GEAR에 영웅 목록이 없거나 맞는 보유 영웅을 찾지 못하면 치명 딜러·효적 제어 등 범용 PvP 역할로 평가합니다."),
    ("강화 시험",
     "다음 강화 분기까지 투자할 후보입니다. HTML에서 장비를 누르면 어떤 줄이 올랐을 때 계속할지 볼 수 있습니다. "
     "목표 도달 비율 25%는 계산에 사용한 강화 방향 중 목표를 만족하는 비율입니다. "
     "기원의 라스에게 쓸 완성 혼신 무기가 부족하면 생명력%·치확·치피가 함께 붙은 85제 전설 무기도 +3까지 시험합니다. "
     "세 줄에 연속으로 붙으면 +6, +9까지 한 단계씩 진행하고 +9에서 다시 판정합니다."),
    ("보관 · 속도 보호 · 교체 후보",
     "보관은 현재 역할에서 착용하거나 추후 비교할 장비입니다. 속도 주옵 신발과 남은 강화·재련으로 "
     "부옵 속도 20에 닿을 수 있는 장비는 보호합니다. 향후 속도 +5 롤은 계산에서 제외합니다. "
     "교체 후보는 현재 착용 상태를 확인하고 대체품을 입힌 뒤 다시 판단하세요."),
    ("정리 추천과 판매",
     "정리 추천은 현재 기준에서 남길 근거가 약한 장비입니다. 착용·잠금·보관함·이계 등 보호 대상은 "
     "자동 정리에서 제외됩니다. 비슷한 장비를 화면에서 구분하기 어려울 때도 수동 확인 대상으로 남습니다. "
     "정리창은 한국어 Windows PC 클라이언트의 1280×720 게임 화면에서 인벤 장비 선택과 판매를 지원합니다. "
     "게임을 인벤토리 정리 화면에 두고 세트·부옵 필터를 맞춘 뒤, ‘체크만’ 모드로 대상을 확인하세요. "
     "재료 추출은 게임에서 직접 진행하세요."),
    ("판정할 때 필요한 파일",
     "Fribbels에서 내보낸 본인의 gear.txt 또는 장비 JSON을 선택하세요. 장비를 팔거나 새로 강화했다면 "
     "GEAR를 갱신해 다시 판정하세요. gear.txt 옆에 gear.영웅목표.json이 있으면 개인 목표와 실물 대체품을 함께 봅니다. "
     "결과 HTML과 JSON은 이 PC의 Windows 사용자별 결과 폴더에 저장됩니다."),
)


def report_folder(source):
    key = os.path.normcase(str(Path(source).resolve())).encode("utf-8")
    return DATA_ROOT / "reports" / sha256(key).hexdigest()[:24]


def last_source():
    try:
        value = json.loads((DATA_ROOT / "config" / "last-gear.json").read_text(encoding="utf-8"))
        if isinstance(value, str) and Path(value).is_absolute() and (
                Path(value).is_file() or (report_folder(value) / REPORT_HTML).is_file()):
            return value
    except (OSError, ValueError, TypeError):
        pass
    return ""


def remember_source(source):
    config = DATA_ROOT / "config"
    config.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=config, encoding="utf-8", delete=False) as f:
        temp = Path(f.name)
        json.dump(str(source), f, ensure_ascii=False)
    try:
        os.replace(temp, config / "last-gear.json")
    finally:
        temp.unlink(missing_ok=True)


def stamp(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, stat.st_ino


def goals_digest(source):
    from engine.public_grade import goals_path

    try:
        return sha256(goals_path(source).read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


@dataclass
class Outcome:
    source: Path
    folder: Path
    stamps: tuple
    counts: tuple
    goal_digest: str | None = None

    def is_current(self):
        return self.goal_digest == goals_digest(self.source) and self.stamps == tuple(stamp(p) for p in
                                    (self.source, self.folder / REPORT_JSON, self.folder / REPORT_HTML))


def grade(source, settings):
    from engine.public_grade import generate

    folder = report_folder(source)
    folder.mkdir(parents=True, exist_ok=True)
    if getattr(sys, "frozen", False):
        node = Path(sys._MEIPASS) / "runtime" / "node.exe"
    else:
        binary = shutil.which("node")
        if not binary:
            raise FileNotFoundError("판정 실행 환경을 찾을 수 없습니다.")
        node = Path(binary)
    generate(source, folder, settings, node=node, completed_dir=REVIEW_DIRECTORY)
    paths = (source, folder / REPORT_JSON, folder / REPORT_HTML)
    stamps = tuple(stamp(path) for path in paths)
    report = json.loads(paths[1].read_bytes())
    with source.open("rb") as handle:
        digest = file_digest(handle, "sha256").hexdigest()
    if (Path(report["source"]["path"]).resolve() != source or report["source"]["sha256"] != digest
            or report["settings"] != settings or not stamps[2][0]):
        raise ValueError("원본 GEAR 또는 판정 기준이 바뀌었습니다. 다시 판정하세요.")
    summary = report["summary"]
    imported = report["cleanupImport"]
    counts = (summary["total"], summary["decisions"].get("강화 시험", 0), imported["eligibleCount"],
              imported["requestedCount"] - imported["eligibleCount"])
    remember_source(source)
    goal_digest = report.get("heroGoals", {}).get("sha256")
    if goal_digest != goals_digest(source):
        raise ValueError("영웅 목표 파일이 바뀌었습니다. 다시 판정하세요.")
    return Outcome(source, folder, stamps, counts, goal_digest)


class EquipmentApp:
    def __init__(self, root):
        self.root = root
        self.result = self.job = self.cleanup = self.theater = self.equip = self.policy_timer = None
        self.closing = False
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.source = tk.StringVar(root)
        self.status = tk.StringVar(root, "Fribbels에서 내보낸 GEAR 파일을 선택하세요.")
        self.counts = [tk.StringVar(root, "—") for _ in range(4)]
        self.fields = {}
        self.inputs = []
        self.focused = tk.BooleanVar(root, True)
        root.title("에픽세븐 장비 관리")
        root.minsize(630, 440)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.tabs = ttk.Notebook(root)
        self.tabs.pack(fill="both", expand=True, padx=12, pady=(12, 2))
        main_tab = ttk.Frame(self.tabs)
        options = ttk.Frame(self.tabs, padding=14)
        help_tab = ttk.Frame(self.tabs, padding=14)
        for tab, label in ((main_tab, "장비 관리"), (options, "강화 기준"), (help_tab, "판정 설명")):
            self.tabs.add(tab, text=label)
        main_tab.rowconfigure(0, weight=1)
        main_tab.columnconfigure(0, weight=1)
        viewport = tk.Canvas(main_tab, highlightthickness=0, borderwidth=0,
                             background=ttk.Style(root).lookup("TFrame", "background"))
        viewport.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(main_tab, command=viewport.yview)
        bar.grid(row=0, column=1, sticky="ns")
        def update_scroll(first, last):
            bar.set(first, last)
            if float(first) == 0 and float(last) == 1:
                bar.grid_remove()
            else:
                bar.grid()
        viewport.configure(yscrollcommand=update_scroll)
        body = ttk.Frame(viewport, padding=14)
        body_window = viewport.create_window(0, 0, anchor="nw", window=body)
        viewport.bind("<Configure>", lambda e: viewport.itemconfigure(body_window, width=e.width))
        body.bind("<Configure>", lambda e: viewport.configure(scrollregion=(0, 0, e.width, e.height)))
        def scroll_main(event):
            if self.tabs.select() == str(main_tab):
                viewport.yview_scroll(-int(event.delta / 120), "units")
        root.bind("<MouseWheel>", scroll_main, add="+")
        body.columnconfigure(0, weight=1)
        ttk.Label(body, text="Fribbels 장비 파일").grid(row=0, column=0, sticky="w")
        self.source_box = ttk.Entry(body, textvariable=self.source, state="readonly", width=54)
        self.source_box.grid(row=1, column=0, sticky="ew", pady=(4, 10))
        browse = ttk.Button(body, text="파일 선택…", command=self.browse)
        browse.grid(row=1, column=1, padx=(8, 0), pady=(4, 10))
        self.inputs.append(browse)
        self.grade_button = ttk.Button(body, text="장비 판정", command=self.start)
        self.grade_button.grid(row=2, column=0, sticky="w")
        self.inputs.append(self.grade_button)
        result = ttk.LabelFrame(body, text="판정 결과", padding=12)
        result.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(18, 10))
        for i, label in enumerate(("전체 장비", "강화 시험", "자동 선택 가능", "수동 확인")):
            result.columnconfigure(i, weight=1)
            title = ttk.Label(result, text=label, anchor="center", justify="center")
            title.grid(row=0, column=i, sticky="ew", padx=4)
            title.bind("<Configure>", self.fit_label)
            ttk.Label(result, textvariable=self.counts[i], font=("맑은 고딕", 15, "bold")).grid(row=1, column=i, pady=(3, 0))
        note = ttk.Label(result, text="수동 확인 장비는 자동 선택에서 제외됩니다. 판정표에서 개별 장비를 확인하세요.",
                         anchor="w", justify="left", wraplength=400)
        note.grid(row=2, columnspan=4, sticky="ew", pady=(9, 0))
        note.bind("<Configure>", self.fit_label)
        actions = ttk.Frame(body)
        actions.grid(row=4, columnspan=2, sticky="ew")
        self.report_button = ttk.Button(actions, text="판정 이유 보기 (HTML)", command=self.open_report)
        self.clean_button = ttk.Button(actions, text="장비 정리 열기", command=self.open_cleanup)
        self.folder_button = ttk.Button(actions, text="결과 폴더", command=self.open_folder)
        buttons = (self.report_button, self.clean_button, self.folder_button)
        for i, button in enumerate(buttons):
            button.grid(row=0, column=i, padx=(0, 7), sticky="w")
        def fit_buttons(event):
            columns = len(buttons) if sum(b.winfo_reqwidth() + 7 for b in buttons) <= event.width else 1
            for i, button in enumerate(buttons):
                button.grid_configure(row=i // columns, column=i % columns)
        actions.bind("<Configure>", fit_buttons)
        status = ttk.Label(body, textvariable=self.status, anchor="w", justify="left", wraplength=500)
        status.grid(row=5, columnspan=2, sticky="ew", pady=(12, 0))
        status.bind("<Configure>", self.fit_label)

        for i, (key, label, default, low, high) in enumerate(FIELDS):
            ttk.Label(options, text=label).grid(row=i, column=0, sticky="w", pady=3, padx=(0, 15))
            value = self.fields[key] = tk.StringVar(root, str(default))
            entry = ttk.Spinbox(options, textvariable=value, from_=low, to=high, width=8)
            entry.grid(row=i, column=1, sticky="w", pady=3)
            self.inputs.append(entry)
        focus = ttk.Checkbutton(options, text="검증된 몰빵은 유효 부옵 2줄부터 강화 시험 허용", variable=self.focused)
        focus.grid(row=5, column=0, columnspan=2, sticky="w", pady=7)
        self.inputs.append(focus)
        rerun = ttk.Button(options, text="이 기준으로 판정", command=self.start)
        rerun.grid(row=6, column=0, sticky="w", pady=8)
        self.inputs.append(rerun)
        help_text = tk.Text(help_tab, wrap="word", width=72, height=17, relief="flat", padx=6, pady=4,
                            font=("맑은 고딕", 10), cursor="arrow")
        scroll = ttk.Scrollbar(help_tab, command=help_text.yview)
        help_text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        help_text.pack(side="left", fill="both", expand=True)
        help_text.tag_configure("heading", font=("맑은 고딕", 11, "bold"), spacing1=6, spacing3=3)
        for heading, content in HELP:
            help_text.insert("end", heading+"\n", "heading")
            help_text.insert("end", content+"\n\n")
        help_text.configure(state="disabled")
        tools = ttk.Frame(root, padding=(12, 3, 12, 9))
        tools.pack(side="bottom", fill="x", before=self.tabs)
        ttk.Button(tools, text="라이선스·소스", command=self.open_license).pack(side="right")
        ttk.Button(tools, text="월광극장 스킵", command=self.open_theater).pack(side="right", padx=6)
        ttk.Button(tools, text="영웅 장비 장착", command=self.open_equip).pack(side="left")
        for variable in (*self.fields.values(), self.focused):
            variable.trace_add("write", self.change_settings)
        self.reset_result()
        saved = last_source()
        if saved:
            self.choose(saved)
        self.root.after_idle(self.check_updates)

    @staticmethod
    def fit_label(event):
        label = event.widget
        width = max(1, event.width - 4)
        if str(label.cget("wraplength")) != str(width):
            label.configure(wraplength=width)

    def check_updates(self):
        if self.closing:
            return
        if self.policy_timer is not None:
            self.root.after_cancel(self.policy_timer)
            self.policy_timer = None
        policy = check_policy(cache_path=DATA_ROOT / "config" / "gear-update-cache.json")
        if not policy["start_allowed"]:
            if policy.get("download_url") and messagebox.askyesno("필수 업데이트", policy["message"]+"\n업데이트 페이지를 열까요?", parent=self.root):
                webbrowser.open(policy["download_url"])
            self.close()
            return False
        self.policy_timer = self.root.after(300000, self.check_updates)
        return True

    def reset_result(self):
        self.result = None
        for n in self.counts:
            n.set("—")
        self.clean_button.state(["disabled"])
        saved = self.saved_report_folder()
        self.report_button.configure(text="마지막 판정 보기 (HTML)" if saved else "판정 이유 보기 (HTML)")
        for button in (self.report_button, self.folder_button):
            button.state(["!disabled" if saved else "disabled"])

    def saved_report_folder(self):
        source = self.source.get()
        if source:
            folder = report_folder(source)
            if (folder / REPORT_HTML).is_file() and (folder / REPORT_JSON).is_file():
                return folder
        return None

    def change_settings(self, *_):
        self.reset_result()
        self.status.set("선택한 기준으로 장비 판정을 실행하세요.")

    def browse(self):
        current = self.source.get()
        value = filedialog.askopenfilename(parent=self.root, title="Fribbels 장비 파일 선택",
                  initialdir=str(Path(current).parent) if current else None,
                  filetypes=[("Fribbels GEAR", "*.txt *.json"), ("모든 파일", "*.*")])
        if value:
            self.choose(value)

    def choose(self, value):
        path = Path(value).resolve()
        self.source.set(str(path))
        saved = report_folder(path) / "판정설정.json"
        try:
            settings = {**DEFAULTS, **json.loads(saved.read_bytes())} if saved.is_file() else DEFAULTS
            for key, *_ in FIELDS:
                self.fields[key].set(str(settings[key]))
            self.focused.set(settings["allowConcentration"])
            from engine.public_grade import goals_path
            self.status.set("영웅 목표 파일을 찾았습니다. 장비 판정을 누르세요." if goals_path(path).is_file()
                            else "파일을 선택했습니다. 장비 판정을 누르세요.")
        except (OSError, ValueError, TypeError, tk.TclError):
            for key, _, default, *_ in FIELDS:
                self.fields[key].set(str(default))
            self.focused.set(True)
            self.status.set("저장된 기준을 읽을 수 없어 기본값을 표시했습니다. 강화 기준에서 확인하세요.")
        self.reset_result()

    def start(self):
        if self.job is not None or self.closing or not self.check_updates():
            return
        self.tabs.select(0)
        if not self.source.get():
            self.browse()
            if not self.source.get():
                return
        source = Path(self.source.get()).resolve()
        try:
            if not source.is_file():
                raise ValueError("GEAR 파일을 찾을 수 없습니다. 원본을 다시 선택하세요.")
            settings = {"allowConcentration": self.focused.get()}
            for key, label, _, lo, hi in FIELDS:
                try:
                    val = int(self.fields[key].get())
                except ValueError:
                    val = lo - 1
                if not lo <= val <= hi:
                    raise ValueError(f"‘{label}’에 {lo}~{hi} 사이의 정수를 입력하세요.")
                settings[key] = val
        except ValueError as exc:
            self.reset_result()
            self.status.set(str(exc))
            return
        self.reset_result()
        self.status.set("장비를 판정하고 정리 대상과 대조하는 중…")
        for widget in self.inputs:
            widget.state(["disabled"])
        self.job = self.executor.submit(grade, source, settings)
        self.root.after(120, self.finish)

    def finish(self):
        if not self.job.done():
            self.root.after(120, self.finish)
            return
        job, self.job = self.job, None
        if self.closing:
            return
        for widget in self.inputs:
            widget.state(["!disabled"])
        try:
            self.result = job.result()
        except Exception as error:
            self.status.set(f"판정 실패 · {error}")
            return
        for var, count in zip(self.counts, self.result.counts):
            var.set(f"{count:,}")
        self.report_button.configure(text="판정 이유 보기 (HTML)")
        for button in (self.report_button, self.clean_button, self.folder_button):
            button.state(["!disabled"])
        self.status.set(("영웅별 목표를 적용했습니다. " if self.result.goal_digest else "") +
                        "판정 HTML에서 장비별 이유와 다음 강화 조건을 확인하세요.")

    def ready(self):
        try:
            if self.result and self.result.is_current():
                return True
        except OSError:
            pass
        self.reset_result()
        self.status.set("원본이나 결과 파일이 바뀌었습니다. 장비를 다시 판정하세요.")
        return False

    def view_report_folder(self):
        if self.result and self.ready():
            return self.result.folder
        folder = self.saved_report_folder()
        if folder:
            self.status.set("마지막으로 저장한 판정을 엽니다. 현재 장비를 정리하려면 새 GEAR로 판정하세요.")
        else:
            self.reset_result()
            self.status.set("선택한 GEAR의 저장된 판정이 없습니다.")
        return folder

    def open_report(self):
        folder = self.view_report_folder()
        if folder:
            self.open_file(folder / REPORT_HTML)

    def open_folder(self):
        folder = self.view_report_folder()
        if folder:
            self.open_file(folder)

    def open_file(self, path):
        try:
            os.startfile(str(path))
        except OSError as exc:
            self.status.set(f"열기 실패 · {exc}")

    def open_cleanup(self):
        if self.equip is not None and self.equip.winfo_exists():
            self.status.set("영웅 장비 장착 창을 닫은 뒤 장비 정리를 시작하세요.")
            self.equip.lift()
            return
        if not self.ready() or not self.check_updates():
            return
        if self.cleanup is not None and self.cleanup.root.winfo_exists():
            self.cleanup.root.lift()
            if Path(self.cleanup.gear_path.get()).resolve() != self.result.source:
                self.status.set("다른 GEAR의 정리창이 열려 있습니다. 해당 창의 작업을 마치고 닫아주세요.")
            return
        from src.gear_cleanup.control_panel import CleanupPanel
        dialog = tk.Toplevel(self.root)
        try:
            self.cleanup = CleanupPanel(dialog, gear_path=self.result.source,
                decision_path=self.result.folder / REPORT_JSON, unified_folder=self.result.folder,
                allow_bucket=True, preload=True, filter_plan=True)
            dialog.after(250, self.cleanup.check_connection)
        except Exception as exc:
            dialog.destroy()
            self.status.set(f"정리창 열기 실패 · {exc}")

    def open_theater(self):
        if self.equip is not None and self.equip.winfo_exists():
            self.status.set("영웅 장비 장착 창을 닫은 뒤 스킵을 시작하세요.")
            self.equip.lift()
            return
        if not self.check_updates():
            return
        if self.theater is None or not self.theater.winfo_exists():
            from src.gear_cleanup.theater_dialog import TheaterDialog
            self.theater = TheaterDialog(self.root)
            self.theater.bind("<Destroy>", self.release_grab, add="+")
        else:
            self.theater.lift()

    def open_equip(self):
        if not self.check_updates():
            return
        if self.equip is not None and self.equip.winfo_exists():
            self.equip.lift()
            return
        if ((self.cleanup is not None and self.cleanup.root.winfo_exists()) or
                (self.theater is not None and self.theater.winfo_exists())):
            self.status.set("현재 열린 정리 또는 스킵 창을 닫은 뒤 영웅 장비 장착을 시작하세요.")
            return
        if not self.source.get():
            self.browse()
        if self.source.get():
            from src.gear_cleanup.equip_dialog import EquipDialog
            try:
                self.equip = EquipDialog(self.root, self.source.get(), self.check_updates)
            except (OSError, ValueError) as exc:
                messagebox.showerror("영웅 장비 장착", str(exc), parent=self.root)

    def release_grab(self, event):
        if not self.closing and event.widget is self.theater:
            self.root.after_idle(self.root.grab_release)

    def open_license(self):
        from distribution_info import show
        show(self.root)

    def close(self):
        if not self.closing:
            self.closing = True
            if self.policy_timer is not None:
                self.root.after_cancel(self.policy_timer)
            if self.cleanup is not None and self.cleanup.root.winfo_exists():
                self.cleanup.close()
            if self.theater is not None and self.theater.winfo_exists():
                self.theater.close()
            if self.equip is not None and self.equip.winfo_exists():
                self.equip.close()
        if self.job is not None and not self.job.done() or (self.cleanup is not None and self.cleanup.root.winfo_exists()) or (
                self.theater is not None and self.theater.winfo_exists()) or (self.equip is not None and self.equip.winfo_exists()):
            self.status.set("진행 중인 작업과 기록 저장을 마친 뒤 닫습니다.")
            self.root.after(150, self.close)
            return
        self.executor.shutdown(wait=False)
        self.root.destroy()


def main():
    if sys.platform == "win32":
        from src.finder import window_finder  # Enable the game client's physical pixel coordinates before Tk.
    root = tk.Tk()
    EquipmentApp(root)
    root.mainloop()
