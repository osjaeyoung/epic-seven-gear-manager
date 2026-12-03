"""Local control panel for the user's manually filtered equipment inventory."""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, ttk, messagebox
import webbrowser

from .matching import load_export, _identifier, _unique_json_keys
from .grading_settings import require_active_policy
from .__main__ import TYPE_LABELS, VALUE_LABELS
from .reader import SETS
from .result_notice import ResultNotice
from .targets import TargetIndex, build_manifest, load_manifest, manifest_from_review, validate_manifest
from .runner import CleanupRunner, RunConfig
from .runtime_paths import DATA_ROOT as ROOT

DEFAULT_GEAR = Path.home() / "Documents/FribbelsOptimizerSaves/gear.txt"
SET_LABELS = {key: label.replace("의세트", "의 세트") for label, key in SETS.items()}
FILTER_ALL = "전체 (All)"
INDEPENDENT_REVIEW = "account-pvp-independent-gear-review"
SLOT_ORDER = ("Weapon", "Armor", "Helmet", "Necklace", "Ring", "Boots")


def preview_rows(targets, items):
    """Order by the game's current substat, using the observed tie order."""
    sources = {str(_identifier(item)): item for item in items}
    entries = []
    for row in targets:
        source = sources.get(row["id"], {})
        stats = source.get("substats") or row["substats"]
        speed = next((s["value"] for s in stats if s["type"] == "Speed"), 0)
        entries.append((row, stats, speed))
    # Equal speed and slot follow descending equipment code, enhancement XP, ID.
    def tie(entry):
        row = entry[0]
        source = sources.get(row["id"], {})
        xp = source.get("e")
        return (source.get("code") or "", xp if type(xp) is int else 0,
                int(row["id"]) if row["id"].isdecimal() else 0)
    entries.sort(key=tie, reverse=True)
    entries.sort(key=lambda entry: (-entry[2], SLOT_ORDER.index(entry[0]["slot"])))
    return entries


def verified_client(*, resize=False):
    from .live_port import connect_stove, resize_stove_window
    from .windows_access import read_client_access
    device = None
    mismatch = None
    access_note = ""
    try:
        hwnd = resize_stove_window() if resize else None
        device = connect_stove(hwnd)
        hwnd = device.capture_backend.hwnd
        mismatch = read_client_access(hwnd)["lower_integrity"]
        if mismatch:
            access_note = " · 프로그램 권한이 게임보다 낮음"
        ok, message = device.test_connection()
        if not ok:
            raise RuntimeError(message)
        width, height = device.capture_backend.get_raw_size()
        if (width, height) != (1280, 720):
            raise RuntimeError(f"게임 화면 {width}×{height} · 필요한 크기 1280×720")
        return device, f"STOVE 연결됨 · 화면 캡처 성공 {width}×{height} · HWND 0x{hwnd:X}{access_note}", mismatch
    except Exception as error:
        if device is not None:
            device.close()
        return None, f"연결 확인 실패 · {error}{access_note}", mismatch


RUN_REASONS = {
    "filtered_list_exhausted": "필터 목록 끝까지 판독 완료",
    "end_of_list_remainder": "목록 끝 · 선택한 장비 확인 가능",
    "end_of_list_selection_unconfirmed": "목록 끝 확인 · 체크 결과 확인 필요",
    "all_targets_sold": "대상 판매 완료",
    "cancelled": "사용자가 중지함",
    "inventory_not_visible": "인벤토리 정리 화면을 인식하지 못함",
    "global_selection_count_mismatch": "화면 선택 수와 프로그램 기록 불일치",
    "global_selection_count_unreadable": "게임의 선택 개수를 읽을 수 없어 중지했습니다.",
    "unexpected_visible_selection": "화면의 체크를 이전에 확인한 장비와 대조할 수 없어 중지했습니다.",
    "click_card_failed": "후보 장비 클릭 단계에서 중지했습니다.",
    "selection_not_verified": "체크된 장비와 대상 장비가 일치하는지 확인할 수 없어 중지했습니다.",
    "skip_undo_not_verified": "후보 장비의 체크 해제를 확인할 수 없어 중지했습니다.",
    "page_changed_before_selection": "장비 위치가 바뀌어 선택하기 전에 중지했습니다.",
    "scroll_not_verified": "스크롤 뒤 인벤토리 화면 확인 실패",
    "scan_inventory_unavailable": "남은 목록을 읽던 중 인벤토리 화면을 확인할 수 없음",
    "scroll_failed": "스크롤 입력 실패",
    "scroll_no_movement": "스크롤 후 화면 이동이 확인되지 않아 중지",
    "scroll_not_moved": "스크롤 후 화면 이동이 확인되지 않아 중지",
    "all_targets_selected": "대상 장비 모두 선택 완료",
}


def trial_filters(targets):
    if not targets:
        return "장비 정리 · 대상 0개", "현재 필터에 맞출 대상이 없습니다."
    single_sets = {item["set"] for item in targets}
    labels = {key: name.removesuffix("의세트") for name, key in SETS.items()}
    label = labels.get(next(iter(single_sets))) if len(single_sets) == 1 else None
    set_filter = f"{label}의 세트" if label else "All"
    common = set.intersection(*({s["type"] for s in item["substats"]} for item in targets))
    stat = next((s for s in ("Health", "Attack", "Defense", *TYPE_LABELS) if s in common), None)
    sub_filter = TYPE_LABELS.get(stat, "All")
    if stat == "Health":
        sub_filter += " (깡생)"
    hide_max = "끄기" if any(item["enhance_range"][1] >= 15 for item in targets) else "켜기"
    title = f"장비 정리 · {label or '대상'} {len(targets)}개"
    guide = (f"게임 필터   세트 {set_filter}  ·  주 능력치 All  ·  보조 능력치 {sub_filter}  ·  다음 중 포함 1\n"
             f"표시 형식 상세  ·  사용 중인 장비 숨김 켜기  ·  Max 강화 장비 숨김 {hide_max}\n"
             "필터를 닫고 선택 수 [0]에서 시작하세요.")
    return title, guide


def _independent_plan(export, data, path, content, allow_bucket):
    """Bind the independent report's executable list to its full per-item decisions."""
    if data["schemaVersion"] != 1:
        raise ValueError("지원하지 않는 독립 판정 버전입니다.")
    digest = export["sha256"]
    if data.get("source", {}).get("sha256") != digest or data.get("summary", {}).get("sourceSha256") != digest:
        raise ValueError("독립 판정과 gear 파일이 다릅니다. 같은 gear 파일로 만든 판정을 선택하세요.")
    items, records = data.get("items"), data.get("records")
    if not isinstance(items, list) or not isinstance(records, list):
        raise ValueError("독립 판정의 상세 장비 또는 실행 목록이 없습니다.")
    source_ids = {str(_identifier(item)) for item in export["items"]}
    if (len(items) != export["item_count"] or len(source_ids) != len(items)
            or {row["id"] for row in items} != source_ids):
        raise ValueError("독립 판정의 상세 장비 ID가 gear 파일과 다릅니다.")
    expected = {}
    protection_fields = ("completed", "speedProtected", "locked", "storage", "otherworld",
                         "equipped", "plannedFor", "conversion")
    for row in items:
        if row.get("actionable") is not True:
            continue
        if row.get("decision") != "정리 추천" or any(row[key] for key in protection_fields):
            raise ValueError(f"독립 판정의 정리 대상과 보호 조건이 다릅니다. 장비 {row['id']}")
        expected[row["id"]] = row["decision"]
    if len(records) != len(expected) or {r["id"]: r["status"] for r in records} != expected:
        raise ValueError("독립 판정의 정리 목록과 상세 판정이 다릅니다.")
    return build_manifest(export, [row["id"] for row in records], allow_bucket_identity=allow_bucket,
                          provenance={"kind": INDEPENDENT_REVIEW, "review_kind": INDEPENDENT_REVIEW,
                                      "path": str(path.resolve()), "sha256": sha256(content).hexdigest(),
                                      "report_date": data["summary"].get("reportDate")})


def read_plan(gear_path, decision_path, *, allow_bucket=False, follow_report_source=False):
    path = Path(decision_path)
    content = path.read_bytes()
    data = json.loads(content.decode("utf-8-sig"), object_pairs_hook=_unique_json_keys)
    if follow_report_source and data.get("kind") == INDEPENDENT_REVIEW:
        reported_path = data.get("source", {}).get("path")
        if reported_path is not None:
            if not isinstance(reported_path, str) or not Path(reported_path).is_absolute():
                raise ValueError("통합 판정의 원본 gear 경로를 확인할 수 없습니다.")
            gear_path = reported_path
    export = load_export(gear_path)
    if data.get("kind") == "gear_cleanup_targets":
        plan = validate_manifest(data, export, allow_archived=True)
        if plan["policy"]["allow_bucket_identity"] and not allow_bucket:
            raise ValueError("이 명단은 강화 구간 대조를 사용합니다. 해당 옵션을 선택해 주세요.")
    elif data.get("kind") == INDEPENDENT_REVIEW and "schemaVersion" in data:
        plan = _independent_plan(export, data, path, content, allow_bucket)
    elif isinstance(data.get("records"), list):
        plan = manifest_from_review(export, path, allow_bucket_identity=allow_bucket)
        summary = data.get("summary", {})
        grading_fields = ("gradingSettings", "rulesSha256", "qualityCounts", "actionCounts",
                          "basisCounts", "inventorySellTargets", "readyToPrune", "conditionalPrune")
        if any(key in summary for key in grading_fields):
            origin = plan["provenance"]
            origin.update(grading_settings=summary.get("gradingSettings"), rules_sha256=summary.get("rulesSha256"))
            require_active_policy(plan)
            # The report includes storage and audit exclusions that are absent from executable targets.
            sibling = path.with_name("full-targets.json")
            if not sibling.is_file():
                raise ValueError("이 판정표의 실행 명단이 없습니다. 판정 기준 폴더에서 장비 목록을 불러오세요.")
            canonical = load_manifest(sibling, export)
            if canonical["provenance"].get("rules_sha256") != origin["rules_sha256"]:
                raise ValueError("판정표와 실행 명단의 기준이 다릅니다. 장비 목록을 다시 불러오세요.")
            require_active_policy(canonical)
            eligible = {row["id"] for row in canonical["targets"]}
            plan = build_manifest(export, [key for key in plan["requested_ids"] if key in eligible],
                                  allow_bucket_identity=allow_bucket, provenance=origin)
        else:
            plan["provenance"]["manual_review"] = True
            if data.get("kind") == INDEPENDENT_REVIEW and path.suffix.lower() == ".json":
                plan["provenance"]["review_kind"] = INDEPENDENT_REVIEW
    else:
        raise ValueError("장비 판정 JSON 또는 대상 명단 JSON을 선택하세요. gear.txt 자체에는 판매 판정이 없습니다.")
    require_active_policy(plan)
    return export, plan


def accept_plan(plan):
    result = deepcopy(plan)
    result["archived_preview"] = False
    result["provenance"]["archived_preview"] = False
    result["provenance"]["accepted_at"] = datetime.now().astimezone().isoformat()
    result["provenance"]["accepted_via"] = "local_target_list_button"
    return result


def _check_independent_report(manifest):
    origin = manifest["provenance"]
    if INDEPENDENT_REVIEW not in (origin.get("kind"), origin.get("review_kind")):
        return
    path = origin.get("path")
    if not isinstance(path, str) or not path:
        raise ValueError("독립 판정 JSON의 경로를 확인할 수 없습니다. 대상 목록을 다시 불러오세요.")
    try:
        current_digest = sha256(Path(path).read_bytes()).hexdigest()
    except OSError as error:
        raise ValueError("독립 판정 JSON을 읽을 수 없습니다. 대상 목록을 다시 불러오세요.") from error
    if current_digest != origin.get("sha256"):
        raise ValueError("불러온 뒤 독립 판정 JSON이 변경되었습니다. 대상 목록을 다시 불러오세요.")


class CleanupPanel:
    def __init__(self, root, *, check_updates=True, gear_path=None, decision_path=None,
                 allow_bucket=False, preload=False, trial_ready=False, filter_plan=False,
                 set_key=None, substat=None, unified_folder=None, hide_max=True):
        self.root = root
        self.panel_title = "장비 정리"
        self.root.title("대기 · " + self.panel_title)
        self.root.geometry("890x730")
        self.queue = queue.Queue()
        self.stop_event = threading.Event()
        self.worker = None
        self.probe_number = 0
        self.probing = False
        self.resizing = False
        self.lower_access = False
        self.closing = False
        self.notice = None
        self.notified = False
        self.verified_counts = (0, 0)
        self.run_started = None
        self.phase = ""
        self.page_signature = None
        self.confirmed_moves = 0
        self.scroll_requests = 0
        self.client_status = tk.StringVar(value="클라이언트 연결 미확인")
        self.plan = self.export = self.accepted = None
        self.loaded_paths = None
        self.update_required = False
        self.trial_ready = trial_ready
        self.filter_plan = filter_plan
        self.unified_folder = Path(unified_folder).resolve() if unified_folder else None
        self.unified_version = None
        self.unified_loading = None
        self.verified_view = False
        self.hide_max = tk.BooleanVar(value=hide_max)
        self.speed_sorted = tk.BooleanVar(value=filter_plan)
        self.filter_set = tk.StringVar(value=SET_LABELS[set_key] if set_key else FILTER_ALL)
        self.filter_stat = tk.StringVar(value=TYPE_LABELS[substat] if substat else FILTER_ALL)
        self.load_generation = 0
        self.load_queued = False
        self.queued_load = (False, None, False)
        self.history_ids = []
        self.pending_manual_sales = {}
        self.run_filter = None
        self.transfer_baseline = None
        self.filter_guide = tk.StringVar()
        self.gear_path = tk.StringVar(value=str(gear_path or DEFAULT_GEAR))
        if decision_path is None and self.unified_folder:
            decision_path = self.unified_folder / "장비판정.json"
        self.decision_path = tk.StringVar(value=str(decision_path or ""))
        self.bucket = tk.BooleanVar(value=allow_bucket)
        self.mode = tk.StringVar(value="select_only")
        self.status = tk.StringVar(value="파일을 불러오면 판매 대상으로 판정된 장비를 표시합니다.")
        self.update_status = tk.StringVar(value="개발판 · 실제 게임 판매 흐름은 아직 현장 검증 전")
        self._build()
        self.hide_max.trace_add("write", self._max_filter_changed)
        if self.filter_plan:
            for field in (self.gear_path, self.decision_path, self.bucket, self.filter_set, self.filter_stat):
                field.trace_add("write", self._filter_changed)
            self.gear_path.trace_add("write", self._transfer_path_changed)
            self._transfer_path_changed()
        if self.trial_ready:
            self.sell_radio.configure(state="disabled")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(100, self.drain)
        if self.unified_folder:
            self.root.after(1000, self._watch_unified_report)
        if check_updates:
            self.check_updates()
        if preload:
            self.root.after_idle(self.load)

    def _build(self):
        box = ttk.Frame(self.root, padding=14)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text="인벤토리 장비 정리", font=("맑은 고딕", 15, "bold")).pack(anchor="w")
        ttk.Label(box, text="게임에서 필터·정렬을 맞추고 기존 선택을 해제하세요. 다른 게임 자동화가 실행 중이면 먼저 멈추세요.",
                  wraplength=840).pack(anchor="w", pady=(7,10))
        ttk.Label(box, textvariable=self.update_status, wraplength=840).pack(anchor="w")
        connection = ttk.Frame(box)
        connection.pack(fill="x", pady=4)
        self.connect_button = ttk.Button(connection, text="클라이언트 연결 확인", command=self.check_connection)
        self.connect_button.pack(side="left")
        self.resize_button = ttk.Button(connection, text="1280×720으로 맞추기",
                                        command=lambda: self.check_connection(resize=True))
        self.resize_button.pack(side="left", padx=(5, 0))
        self.admin_button = ttk.Button(connection, text="관리자 권한으로 다시 열기",
                                       command=self.reopen_as_admin, state="disabled")
        self.admin_button.pack(side="right")
        ttk.Label(connection, textvariable=self.client_status, wraplength=380).pack(side="left", padx=8)
        self.file_controls = []
        decision_label = "판정 기준 폴더 / 판정 JSON" if self.filter_plan else "정리 판정 / 대상 명단 JSON"
        if self.unified_folder:
            decision_label = "통합 장비판정 JSON"
        for title, value in (("gear 파일", self.gear_path), (decision_label, self.decision_path)):
            row = ttk.Frame(box); row.pack(fill="x", pady=5)
            ttk.Label(row, text=title, width=25).pack(side="left")
            entry = ttk.Entry(row, textvariable=value); entry.pack(side="left", fill="x", expand=True)
            button = ttk.Button(row, text="찾기", command=lambda v=value:self.browse(v)); button.pack(side="left", padx=(5,0))
            self.file_controls.extend((entry,button))
            if self.filter_plan and value is self.decision_path:
                if not self.unified_folder:
                    button = ttk.Button(row, text="기준 폴더", command=self.browse_rules)
                    button.pack(side="left", padx=(5,0))
                    self.file_controls.append(button)
                label = "통합 기준으로 재판정" if self.unified_folder else "판정 기준 · 재판정"
                self.grading_button = ttk.Button(row, text=label, command=self.edit_grading)
                self.grading_button.pack(side="left", padx=(5, 0))
                self.file_controls.append(self.grading_button)
        enhancement = ttk.Frame(box)
        enhancement.pack(fill="x", pady=5)
        self.bucket_check = ttk.Checkbutton(enhancement, variable=self.bucket,
            text="+15 미만 장비의 강화 구간 대조 허용 (부옵은 정확 비교, 주옵 수치는 범위 비교)")
        self.bucket_check.pack(side="left")
        self.hide_max_box = ttk.Checkbutton(enhancement, variable=self.hide_max, text="+15 장비 숨기기 (직접 확인)")
        self.hide_max_box.pack(side="left", padx=16)
        self.file_controls.append(self.hide_max_box)
        if self.filter_plan:
            filters = ttk.Frame(box)
            filters.pack(fill="x", pady=5)
            ttk.Label(filters, text="세트").pack(side="left")
            self.set_box = ttk.Combobox(filters, textvariable=self.filter_set, state="readonly",
                                        values=(FILTER_ALL, *SET_LABELS.values()), width=17)
            self.set_box.pack(side="left", padx=(5,16))
            ttk.Label(filters, text="보조 능력치 1개").pack(side="left")
            self.stat_box = ttk.Combobox(filters, textvariable=self.filter_stat, state="readonly",
                                         values=(FILTER_ALL, *TYPE_LABELS.values()), width=16)
            self.stat_box.pack(side="left", padx=5)
            self.speed_box = ttk.Checkbutton(filters, text="속도 내림차순 빠른 탐색",
                                             variable=self.speed_sorted)
            self.speed_box.pack(side="left", padx=8)
            self.file_controls.append(self.speed_box)
            transfer = ttk.Frame(box)
            transfer.pack(fill="x", pady=2)
            self.transfer_button = ttk.Button(transfer, text="보관함 이동 준비", command=self.storage_transfer)
            self.transfer_button.pack(side="left")
            self.file_controls.append(self.transfer_button)
            self.end_transfer_button = ttk.Button(transfer, text="전체 인벤으로", command=self.end_storage_transfer)
            self.file_controls.append(self.end_transfer_button)
            self.transfer_status = tk.StringVar()
            ttk.Label(transfer, textvariable=self.transfer_status, wraplength=600).pack(side="right")
            self.history_box = ttk.Combobox(transfer, state="readonly", width=32)
            self.history_box.bind("<<ComboboxSelected>>", self._choose_history)
        row = ttk.Frame(box); row.pack(fill="x", pady=5)
        self.load_button = ttk.Button(row, text="대상 목록 불러오기", command=self.load); self.load_button.pack(side="left")
        self.accept_button = ttk.Button(row, text="이 목록 사용", command=self.accept, state="disabled")
        if not self.filter_plan:
            self.accept_button.pack(side="left", padx=7)
        if self.filter_plan:
            self.previous_button = ttk.Button(row, text="지난 검증분만 불러오기",
                                              command=lambda: self.load(verified_only=True))
            self.previous_button.pack(side="left", padx=7)
            self.file_controls.append(self.previous_button)
            self.report_button = ttk.Button(row, text="장비 판정·강화 추천 HTML", state="disabled")
            self.report_button.pack(side="left")
            self.manual_button = ttk.Button(row, text="게임에서 판매한 장비 반영",
                                           command=self._record_manual_sale, state="disabled")
            self.manual_button.pack(side="right")
        ttk.Label(box, textvariable=self.status, wraplength=840).pack(anchor="w", pady=7)
        if self.trial_ready or self.filter_plan:
            ttk.Label(box,textvariable=self.filter_guide,wraplength=840,justify="left").pack(anchor="w",pady=(0,6))
        self.table = ttk.Treeview(box, columns=("speed","id","gear","set","enhance","subs"), show="headings", height=8)
        for name, title, width in (("speed","속도 ↓",60),("id","장비 ID",90),("gear","부위",80),("set","세트",110),
                                   ("enhance","강화 대조",85),("subs","부옵",390)):
            self.table.heading(name,text=title); self.table.column(name,width=width)
        self.table.pack(fill="both",expand=True)
        if self.filter_plan:
            self.table.bind("<<TreeviewSelect>>", lambda _: self._show_manual_button())
        choices = ttk.Frame(box); choices.pack(fill="x",pady=10)
        self.select_radio = ttk.Radiobutton(choices,text="선택만 · 목록 끝까지 확인된 장비 모두 체크",value="select_only",variable=self.mode)
        self.select_radio.pack(side="left")
        self.sell_radio = ttk.Radiobutton(choices,text=f"자동 판매 · {RunConfig.batch_size}개씩 나누어 판매",value="sell",variable=self.mode)
        self.sell_radio.pack(side="left",padx=15)
        row = ttk.Frame(box); row.pack(fill="x")
        self.start_button = ttk.Button(row,text="시작",command=self.start,state="disabled"); self.start_button.pack(side="left")
        self.stop_button = ttk.Button(row,text="중지 (F8)",command=self.stop); self.stop_button.pack(side="left",padx=8)
        ttk.Label(row,text="체크 미확정 시 남은 목록은 판독만 진행").pack(side="left",padx=5)
        self.logbox = tk.Text(box,height=8,wrap="word",state="disabled")
        self.logbox.pack(fill="both",pady=(10,0))

    def browse(self, variable):
        path = filedialog.askopenfilename(filetypes=[("장비/판정 파일","*.txt *.json"),("모든 파일","*.*")])
        if path: variable.set(path)

    def browse_rules(self):
        path = filedialog.askdirectory(title="계정 장비 판정 기준 폴더 선택")
        if path:
            self.decision_path.set(path)

    def edit_grading(self):
        if self.run_started is not None:
            return
        if self.unified_folder:
            self.decision_path.set(str(self.unified_folder / "장비판정.json"))
            self.load(regenerate=True)
            return
        from .grading_dialog import GradingDialog
        try:
            GradingDialog(self.root, self.gear_path.get(), self._apply_grading)
        except (OSError, ValueError) as error:
            self.status.set(f"판정 기준을 열 수 없습니다. {error}")

    def _apply_grading(self, gear):
        from .account_review import ACCOUNT_RULES_DIR
        self.gear_path.set(str(gear))
        self.decision_path.set(str(ACCOUNT_RULES_DIR))
        self.bucket.set(True)
        self.append("저장한 판정 기준으로 현재 필터의 대상 목록을 불러옵니다.")
        self.load()

    def append(self, message):
        self.logbox.configure(state="normal"); self.logbox.insert("end",str(message)+"\n")
        self.logbox.see("end"); self.logbox.configure(state="disabled")

    def busy(self):
        return self.worker is not None and self.worker.is_alive()

    def _load_settings(self):
        paths = (self.gear_path.get(), self.decision_path.get(), self.bucket.get())
        if not self.filter_plan:
            return (*paths, self.hide_max.get())
        set_key = next((key for key, label in SET_LABELS.items() if label == self.filter_set.get()), None)
        substat = next((key for key, label in TYPE_LABELS.items() if label == self.filter_stat.get()), None)
        if (set_key is None and self.filter_set.get() != FILTER_ALL
                or substat is None and self.filter_stat.get() != FILTER_ALL):
            raise ValueError("목록에서 세트와 보조 능력치를 선택하세요.")
        return (*paths, set_key, substat, self.hide_max.get())

    def _transfer_path_changed(self, *_):
        from .storage_transfer import read_transfer
        try:
            self.transfer_baseline = read_transfer(self.gear_path.get()) if self.gear_path.get() else None
        except Exception as error:
            self.transfer_status.set(f"보관함 이동 기록을 읽을 수 없습니다. {error}")
            return
        self.transfer_button.configure(text="이동분 불러오기" if self.transfer_baseline else "보관함 이동 준비")
        if self.transfer_baseline:
            self.end_transfer_button.pack(side="left", padx=5)
            self.transfer_status.set(f"이동 전 일반 장비 {len(self.transfer_baseline['ids'])}개 · "
                                     "게임에서 꺼낸 뒤 gear.txt를 다시 내보내세요.")
        else:
            self.end_transfer_button.pack_forget()
            self.transfer_status.set("")

    def storage_transfer(self):
        from .storage_transfer import read_transfer, save_transfer, transfer_before_move
        if self.busy() or self.run_started is not None:
            return
        path = self.gear_path.get()
        try:
            if read_transfer(path) is None:
                save_transfer(path, transfer_before_move(load_export(path)))
                self.pending_manual_sales.clear()
                self._filter_changed()
                self._transfer_path_changed()
                self.status.set("게임에서 일반 장비를 인벤으로 옮기고 gear.txt를 같은 경로에 다시 내보낸 뒤 ‘이동분 불러오기’를 누르세요.")
                return
        except Exception as error:
            self.status.set(f"보관함 이동 준비 실패 · {error}")
            return
        self._transfer_path_changed()
        self.load()

    def end_storage_transfer(self):
        from .storage_transfer import save_transfer
        if self.busy() or self.run_started is not None:
            return
        try:
            save_transfer(self.gear_path.get(), None)
        except Exception as error:
            self.status.set(f"보관함 이동 기록 변경 실패 · {error}")
            return
        self.pending_manual_sales.clear()
        self._transfer_path_changed()
        self._filter_changed()
        self.load()

    def _max_filter_changed(self, *_):
        verified_only = self.verified_view
        run_id = self.plan["provenance"].get("verified_run_id") if self.plan else None
        self._filter_changed()
        if self.gear_path.get() and self.decision_path.get():
            self.load(verified_only=verified_only, verified_run_id=run_id)

    def _filter_changed(self, *_):
        self.load_generation += 1
        self.load_queued = False
        self.unified_loading = None
        self.verified_view = False
        self.plan = self.export = self.accepted = self.loaded_paths = None
        self.accept_button.configure(state="disabled")
        self.start_button.configure(state="disabled")
        if self.filter_plan:
            self.report_button.configure(state="disabled")
            self.history_box.pack_forget()
        self.filter_guide.set("")
        self.table.delete(*self.table.get_children())
        self.status.set("현재 필터로 대상 목록을 불러오세요.")
        self.panel_title = "장비 정리"
        self.root.title("대기 · " + self.panel_title)
        self._show_manual_button()

    def _load_when_ready(self):
        if not self.load_queued or self.closing:
            return
        if self.busy():
            self.root.after(100, self._load_when_ready)
        else:
            self.load_queued = False
            verified_only, run_id, regenerate = self.queued_load
            self.load(verified_only=verified_only, verified_run_id=run_id, regenerate=regenerate)

    def _unified_file_version(self):
        try:
            stat = (self.unified_folder / "장비판정.json").stat()
        except OSError:
            return None
        return stat.st_mtime_ns, stat.st_size, stat.st_ino

    def _watch_unified_report(self):
        if self.closing:
            return
        self.root.after(1000, self._watch_unified_report)
        if (self.busy() or self.run_started is not None or self.load_queued or self.verified_view
                or self.unified_loading == self.load_generation):
            return
        if Path(self.decision_path.get()) != self.unified_folder / "장비판정.json":
            return
        if self.pending_manual_sales.get(self._load_settings()):
            return
        if self._unified_file_version() != self.unified_version:
            self.load()

    def _choose_history(self, _event):
        index = self.history_box.current()
        if self.run_started is None and 0 <= index < len(self.history_ids):
            self.load(verified_only=True, verified_run_id=self.history_ids[index])

    def _manual_sale_keys(self, batch):
        if self.plan and self.plan["provenance"].get("previous_verified_only"):
            selection = self.table.selection()
            if selection:
                selected_ids = {str(self.table.set(row, "id")) for row in selection}
                return tuple(key for key in batch[1] if key in selected_ids)
        return batch[1]

    def _show_manual_button(self):
        if not self.filter_plan:
            return
        batch = self.pending_manual_sales.get(self._load_settings())
        count = len(self._manual_sale_keys(batch)) if batch else 0
        partial = batch and 0 < count < len(batch[1])
        label = f"선택한 {count}개 판매 반영" if partial else f"게임에서 판매한 {count}개 반영"
        self.manual_button.configure(text=label if count else "게임에서 판매한 장비 반영",
                                     state="normal" if count and not self.run_started else "disabled")

    def _record_manual_sale(self):
        from .completed_store import record_and_publish
        if self.busy() or self.run_started is not None:
            return
        settings = self._load_settings()
        batch = self.pending_manual_sales.get(settings)
        if not batch:
            return
        sha, _, transfer_source = batch
        keys = self._manual_sale_keys(batch)
        if not keys:
            return
        try:
            warning = record_and_publish(settings[0], sha, keys, transfer_before_sha=transfer_source)
        except Exception as error:
            self.status.set(f"판매 기록 저장 실패 · {error}")
            return
        del self.pending_manual_sales[settings]
        self.append(warning or f"게임에서 판매한 {len(keys)}개를 HTML에 처리완료로 반영했습니다.")
        self._filter_changed()
        self.load()

    def check_connection(self, *, resize=False):
        if self.probing or self.run_started is not None or self.closing:
            return
        self.probing = True
        self.resizing = resize
        self.probe_number += 1
        number = self.probe_number
        self.client_status.set("게임 화면을 1280×720으로 맞추는 중…" if resize else "STOVE 창과 화면 캡처 확인 중…")
        self.connect_button.configure(state="disabled")
        self.resize_button.configure(state="disabled")
        if resize:
            self.start_button.configure(state="disabled")

        def task():
            try:
                device, message, mismatch = verified_client(resize=resize)
                if device is not None:
                    device.close()
            except Exception as error:
                message = "연결 확인 실패 · " + str(error)
                mismatch = None
            self.queue.put(("probe", (number, message, mismatch)))
        threading.Thread(target=task, daemon=True).start()

    def set_client_status(self, message, mismatch):
        self.client_status.set(message)
        self.lower_access = bool(mismatch)
        self.admin_button.configure(state="normal" if self.lower_access and self.run_started is None else "disabled")

    def reopen_as_admin(self):
        if self.busy() or self.run_started is not None or not self.lower_access:
            return
        from .windows_access import restart_as_admin
        args = ["--mode", "select_only" if self.trial_ready else self.mode.get()]
        if self.gear_path.get():
            args.extend(("--gear", str(Path(self.gear_path.get()).resolve())))
        if self.decision_path.get():
            args.extend(("--decision", str(Path(self.decision_path.get()).resolve()), "--preload"))
        if self.bucket.get():
            args.append("--allow-bucket")
        if self.trial_ready:
            args.append("--trial-ready")
        if not self.hide_max.get():
            args.append("--show-max-enhanced")
        if self.filter_plan:
            args.append("--filter-plan")
            if self.unified_folder:
                args.extend(("--unified-folder", str(self.unified_folder)))
            if not self.speed_sorted.get():
                args.append("--no-speed-prefilter")
            set_key, substat = self._load_settings()[3:5]
            if set_key:
                args.extend(("--set", set_key))
            if substat:
                args.extend(("--substat", substat))
        try:
            if restart_as_admin(args):
                self.close()
            else:
                self.append("관리자 권한 실행이 취소되었습니다. 현재 창에서 계속할 수 있습니다.")
        except OSError as error:
            self.append(f"관리자 권한 실행 실패 · {error}")

    def announce(self, heading, reason, counts):
        if self.closing or self.notified:
            return
        self.notified = True
        self.root.title(f"{heading} · {self.panel_title}")
        self.root.bell()
        try:
            self.notice = ResultNotice(f"장비 정리 {heading}", counts + "\r\n\r\n" + reason)
        except OSError as error:
            self.append(f"결과 안내창 표시 실패 · {error}")

    def run_event(self, data):
        kind = data.get("event")
        selected = data.get("selected", 0)
        if "selected" in data and "sold" in data:
            self.verified_counts = (selected, data["sold"])
        if kind == "page":
            if self.page_signature is None or data.get("position") == "preserved":
                self.phase = f"현재 화면 판독 · 선택 {selected}개"
            elif data.get("moved", self.page_signature != data["signature"]):
                self.confirmed_moves += 1
                self.phase = f"목록 이동 확인 {self.confirmed_moves}회 · 선택 {selected}개"
            else:
                self.phase = f"스크롤 후 같은 화면 · 이동 확인 {self.confirmed_moves}회 · 선택 {selected}개"
            self.page_signature = data["signature"]
        elif kind == "action":
            action = data.get("name")
            if action in ("scroll", "scroll_scan"):
                self.scroll_requests += 1
                self.phase = f"아래로 스크롤 요청 {self.scroll_requests}회 · 이동 확인 중"
            else:
                self.phase = {"rewind":"현재 위치에서 판독 시작", "click_card":"후보 장비 상세 대조 중",
                              "open_sale":"판매 창 확인 중", "confirm_sale":"판매 결과 확인 중"}.get(action, action or "")
        elif kind == "selected":
            self.phase = f"상세 일치 · {selected}개 선택"
        elif kind == "scan_only":
            self.phase = "체크 미확정 · 남은 장비를 목록 끝까지 판독하는 중"
        elif kind == "unchecked_cell_omitted":
            self.phase = "체크되지 않은 한 칸만 판독 제외 · 다른 장비 계속 확인"
        elif kind == "scroll_request":
            self.phase = ("목록 끝인지 확인하려고 한 줄 더 내리는 중" if data.get("confirming_end")
                          else f"완전한 {data['complete_rows']}행 판독 · {data['rows']}행 아래로 이동 요청")
        elif kind == "list_end":
            self.phase = "추가 휠 입력 후에도 같은 장비 배열 · 목록 끝 확인"
        elif kind == "speed_page_skipped":
            self.phase = f"속도 대조 · 현재 화면 {data['cards']}개 모두 대상 속도 밖"
        elif kind == "wheel_post_failed":
            self.phase = data["detail"]
        elif kind == "detail_check_failed":
            errors = data.get("reader_errors") or []
            substat_row = next((e[3] for e in errors if e.startswith(("sub1", "sub2", "sub3", "sub4"))), None)
            if any(e.startswith("set_") or e == "unknown_set" for e in errors):
                reason = "세트를 판독하지 못함"
            elif substat_row:
                reason = f"{substat_row}번째 부옵을 판독하지 못함"
            else:
                reason = "상세 정보로 판매 대상 하나를 특정할 수 없음"
            self.phase = f"장비 {data['candidate']} · {reason}"
        elif kind == "skipped_candidate":
            self.phase = ("입력 전 화면이 바뀌어 이 후보를 건너뜀"
                          if data.get("reason") in ("unstable_before_input", "unclicked_candidate_unconfirmed")
                          else "상세 대조에서 제외 · 다음 장비 확인 중")
        elif kind == "sold_batch":
            self.phase = f"이번 묶음 {data['count']}개 판매 확인"
        elif kind == "review_sync_warning":
            self.phase = data["detail"]
        else:
            return
        self.append(self.phase)

    def load(self, *, verified_only=False, verified_run_id=None, regenerate=False):
        if self.busy():
            pending_regrade = self.load_queued and self.queued_load[2]
            self.queued_load = (verified_only, verified_run_id, regenerate or pending_regrade)
            if self.run_started is None and not self.load_queued:
                self.load_queued = True
                self.status.set("현재 파일 판독 후 선택한 필터로 다시 불러옵니다.")
                self.root.after(100, self._load_when_ready)
            return
        paths = self._load_settings()
        self.verified_view = verified_only
        shared = self.unified_folder is not None and Path(paths[1]) == self.unified_folder / "장비판정.json"
        track_version = shared and not verified_only
        version = self._unified_file_version() if track_version else None
        follow_source = track_version and (regenerate or version != self.unified_version)
        self.load_generation += 1
        generation = self.load_generation
        if track_version:
            self.unified_loading = generation
        self.accepted = self.plan = self.export = self.loaded_paths = None
        self.filter_guide.set("")
        self.table.delete(*self.table.get_children())
        self.panel_title = "장비 정리"
        self.root.title("대기 · " + self.panel_title)
        self.start_button.configure(state="disabled"); self.accept_button.configure(state="disabled")
        if self.filter_plan:
            self.report_button.configure(state="disabled")
            self.history_box.pack_forget()
            self.manual_button.configure(state="disabled")
        self.status.set("통합 기준으로 재판정하고 현재 필터를 적용하는 중…" if regenerate else "파일과 정리 대상을 대조하는 중…")
        def task(paths=paths, version=version):
            try:
                decision_path = Path(paths[1])
                report_path = None
                history_options = []
                if regenerate:
                    from .account_review import regenerate_independent
                    from .completed_store import refresh_reports
                    warning = refresh_reports(paths[0], load_export(paths[0])["sha256"])
                    if warning:
                        self.queue.put(("event", {"event": "review_sync_warning", "detail": warning}))
                    regenerate_independent(paths[0], self.unified_folder)
                    version = self._unified_file_version()
                if self.filter_plan and paths[1] and decision_path.is_dir():
                    from .account_review import resolve_decision
                    decision_path = resolve_decision(paths[0], decision_path, ROOT/"outputs"/"gear-filter-reviews")
                export,plan = read_plan(paths[0],decision_path,allow_bucket=paths[2], follow_report_source=follow_source)
                if follow_source and Path(paths[0]) != Path(export["path"]):
                    paths = (export["path"], *paths[1:])
                if paths[-1]:
                    from .filter_plan import hide_max_enhanced
                    hide_max_enhanced(plan)
                if self.filter_plan:
                    from .storage_transfer import read_transfer, restrict_to_withdrawn
                    baseline = read_transfer(paths[0])
                    if plan["provenance"].get("review_kind") == INDEPENDENT_REVIEW:
                        companion = decision_path.with_suffix(".html")
                        if not companion.is_symlink():
                            report_path = companion
                    elif decision_path.name in ("full-targets.json", "gear-review.json"):
                        report_path = decision_path.with_name("장비판정.html")
                    from .completed_store import read_completed, refresh_reports
                    from .filter_plan import filter_manifest
                    removed = read_completed(paths[0], export["sha256"])
                    warning = refresh_reports(paths[0], export["sha256"])
                    if warning:
                        self.queue.put(("event", {"event": "review_sync_warning", "detail": warning}))
                    plan = filter_manifest(export, plan, paths[3], paths[4], removed_ids=removed)
                    if baseline:
                        restrict_to_withdrawn(export, plan, baseline)
                    if verified_only:
                        from .filter_plan import restrict_to_verified
                        from .verified_batch import verified_batches
                        batches = verified_batches(ROOT/"outputs"/"gear-live-runs", plan)
                        history_options = [(b.run_id, len(b.keys)) for b in batches]
                        chosen = next((b for b in batches if verified_run_id is None or b.run_id == verified_run_id), None)
                        restrict_to_verified(plan, chosen.keys if chosen else ())
                        if chosen:
                            plan["provenance"]["verified_run_id"] = chosen.run_id
                self.queue.put(("plan_loaded", (generation, export, plan, paths, report_path, history_options)))
            except Exception as error:
                self.queue.put(("plan_error", (generation, str(error))))
            finally:
                if track_version:
                    self.queue.put(("unified_version", (generation, version)))
        self.worker = threading.Thread(target=task,daemon=True); self.worker.start()

    def accept(self):
        if not self.plan or self.busy(): return
        self.accepted = accept_plan(self.plan)
        self.root.title("대기 · " + self.panel_title)
        self.status.set(f"대상 {self.accepted['target_count']}개 명단 사용. 아래 실행 방식을 선택하세요.")
        self.start_button.configure(state="normal" if self.accepted["target_count"] and not self.update_required else "disabled")

    def start(self):
        if self.busy() or self.resizing or not self.accepted or self.update_required: return
        if self.loaded_paths != self._load_settings():
            messagebox.showerror("파일 변경", "파일이나 대조 설정이 바뀌었습니다. 대상 목록을 다시 불러오세요.")
            return
        selected_mode = "select_only" if self.trial_ready else self.mode.get()
        speed_sorted = self.speed_sorted.get()
        if self.notice is not None:
            self.notice.close()
        self.notified = False
        self.verified_counts = (0, 0)
        self.root.title("실행 중 · " + self.panel_title)
        self.stop_event = threading.Event()
        self.probe_number += 1
        self.probing = False
        self.connect_button.configure(state="disabled")
        self.resize_button.configure(state="disabled")
        self.admin_button.configure(state="disabled")
        self.run_started = time.monotonic()
        self.phase = "원본과 정리 명단 대조 중"
        self.page_signature = None
        self.confirmed_moves = self.scroll_requests = 0
        self.start_button.configure(state="disabled"); self.accept_button.configure(state="disabled")
        for control in self.file_controls+[self.bucket_check,self.load_button,self.select_radio,self.sell_radio]:
            control.configure(state="disabled")
        manifest, source_path = deepcopy(self.accepted), self.loaded_paths[0]
        if self.filter_plan:
            self.run_filter = (self.loaded_paths, manifest["source"]["sha256"], selected_mode)
            self.pending_manual_sales.pop(self.loaded_paths, None)
            self.history_box.pack_forget()
            self.set_box.configure(state="disabled")
            self.stat_box.configure(state="disabled")
            self.manual_button.configure(state="disabled")
        run_dir = ROOT/"outputs"/"gear-live-runs"/datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        def task():
            device = None
            try:
                from .update_policy import check_policy
                policy = check_policy(cache_path=ROOT/"config/gear-update-cache.json")
                if policy["state"] == "required":
                    self.queue.put(("policy",policy)); raise RuntimeError("필수 업데이트 후 실행할 수 있습니다.")
                export = load_export(source_path)
                index = TargetIndex(export,manifest)
                try:
                    require_active_policy(manifest)
                    _check_independent_report(manifest)
                except ValueError as error:
                    self.queue.put(("stale_grading", str(error)))
                    return
                if self.filter_plan:
                    from .completed_store import read_completed, record_and_publish
                    from .storage_transfer import read_transfer
                    active_transfer = read_transfer(source_path)
                    planned_transfer = manifest["provenance"].get("storage_transfer", {})
                    if (active_transfer or {}).get("source_sha") != planned_transfer.get("before_sha"):
                        raise ValueError("보관함 이동 기준이 바뀌었습니다. 대상 목록을 다시 불러오세요.")
                    if set(index.targets).intersection(read_completed(source_path, export["sha256"])):
                        raise ValueError("판매 완료 기록이 달라졌습니다. 대상 목록을 다시 불러오세요.")
                from .live_port import LiveCleanupPort
                self.queue.put(("phase","STOVE 클라이언트와 캡처 연결 확인 중"))
                device, message, mismatch = verified_client()
                self.queue.put(("client", (message, mismatch)))
                if device is None:
                    raise RuntimeError(message)
                self.queue.put(("phase","첫 화면의 인벤토리와 장비를 판독하는 중"))
                port = LiveCleanupPort(device,index,stop_event=self.stop_event,output_dir=run_dir,
                                       record_trial=self.trial_ready, record_pages=self.filter_plan,
                                       speed_sorted=speed_sorted,
                                       log=lambda event:self.queue.put(("event",event)))
                run_dir.mkdir(parents=True,exist_ok=True)
                (run_dir/"targets.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
                def record_event(event):
                    port._record(event)
                    if self.filter_plan and selected_mode == "sell" and event["event"] == "sold_batch":
                        try:
                            warning = record_and_publish(source_path, export["sha256"], event["keys"],
                                                         transfer_before_sha=planned_transfer.get("before_sha"))
                            if warning:
                                self.queue.put(("event", {"event": "review_sync_warning", "detail": warning}))
                        except Exception as error:
                            # The final report retries every confirmed sale, including this batch.
                            self.queue.put(("event", {"event": "sale_history_retry", "detail": str(error)}))
                config = RunConfig(mode=selected_mode)
                result = CleanupRunner(port,index.targets,config,
                                       event_callback=record_event).run()
                report = result.to_dict()
                report["mode"] = selected_mode
                report["speed_prefilter"] = speed_sorted
                if selected_mode == "sell":
                    report["batch_size"] = config.batch_size
                if self.filter_plan and report["sold_keys"]:
                    try:
                        warning = record_and_publish(source_path, export["sha256"], report["sold_keys"],
                                                     transfer_before_sha=planned_transfer.get("before_sha"))
                        if warning:
                            self.queue.put(("event", {"event": "review_sync_warning", "detail": warning}))
                    except Exception as error:
                        report["completion_store_error"] = str(error)
                if port.scan_entry_error:
                    report["selection_detail"] = port.scan_entry_error
                if port.last_error:
                    report["detail"] = port.last_error
                report["last_observed_check_count"] = port.last_observed_check_count
                (run_dir/"result.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
                self.queue.put(("finished",(report,port.last_error,str(run_dir))))
            except Exception as error: self.queue.put(("error",str(error)))
            finally:
                try:
                    if device:
                        device.close()
                finally:
                    self.queue.put(("idle",None))
        self.worker = threading.Thread(target=task,daemon=True); self.worker.start()
        self.status.set("실행 중 · 중지 버튼 또는 F8로 멈출 수 있습니다.")

    def stop(self):
        self.stop_event.set(); self.append("중지를 요청했습니다. 진행 중인 입력 결과를 확인한 뒤 멈춥니다.")

    def check_updates(self):
        def task():
            try:
                from .update_policy import check_policy
                self.queue.put(("policy",check_policy(cache_path=ROOT/"config/gear-update-cache.json")))
            except Exception as error: self.queue.put(("event",{"event":"update_check_error","detail":str(error)}))
        threading.Thread(target=task,daemon=True).start()
        self.root.after(300000,self.check_updates)

    def drain(self):
        try:
            while True:
                kind,data = self.queue.get_nowait()
                if kind in ("plan_loaded", "plan_error"):
                    generation, *content = data
                    if generation != self.load_generation:
                        continue
                    if kind == "plan_loaded" and self.unified_folder and self.gear_path.get() != content[2][0]:
                        self.gear_path.set(content[2][0])
                        self.unified_loading = generation
                    kind, data = (("loaded", content) if kind == "plan_loaded" else ("error", content[0]))
                if kind == "unified_version":
                    if data[0] == self.unified_loading:
                        self.unified_version = data[1]
                        self.unified_loading = None
                elif kind == "loaded":
                    self.export, self.plan, self.loaded_paths, report_path, history_options = data
                    if self.filter_plan:
                        if report_path and report_path.is_file():
                            from .account_review import open_enhancement_report, open_report_file
                            if self.plan["provenance"].get("review_kind") == INDEPENDENT_REVIEW:
                                command = lambda path=report_path: open_report_file(path, self.status.set, independent=True)
                            else:
                                command = lambda path=report_path: open_enhancement_report(
                                    path.parent, self.status.set, gear_path=self.loaded_paths[0])
                            self.report_button.configure(state="normal", command=command)
                        pending = self.pending_manual_sales.get(self.loaded_paths)
                        if pending and pending[0] != self.export["sha256"]:
                            del self.pending_manual_sales[self.loaded_paths]
                        previous_verified = self.plan["provenance"].get("previous_verified_only") is True
                        selected_run = self.plan["provenance"].get("verified_run_id")
                        self.history_ids = [run_id for run_id, _ in history_options]
                        if history_options:
                            choices = []
                            for run_id, run_count in history_options:
                                try:
                                    when = datetime.strptime(run_id, "%Y%m%d-%H%M%S-%f").strftime("%Y-%m-%d %H:%M:%S")
                                except ValueError:
                                    when = run_id
                                choices.append(f"{when} · {run_count}개")
                            self.history_box.configure(values=choices)
                            self.history_box.set("")
                            if selected_run in self.history_ids:
                                self.history_box.current(self.history_ids.index(selected_run))
                            self.history_box.pack(side="left", padx=8)
                        if previous_verified and self.plan["requested_ids"]:
                            self.pending_manual_sales[self.loaded_paths] = (
                                self.export["sha256"], tuple(self.plan["requested_ids"]),
                                self.plan["provenance"].get("storage_transfer", {}).get("before_sha"))
                        elif previous_verified:
                            self.pending_manual_sales.pop(self.loaded_paths, None)
                        self._show_manual_button()
                        _, _, _, set_key, substat, hide_max = self.loaded_paths
                        set_label = SET_LABELS.get(set_key, "All")
                        sub_label = TYPE_LABELS.get(substat, "All")
                        count = self.plan["target_count"]
                        self.panel_title = f"장비 정리 · {set_label} / {sub_label} · {count}개"
                        transfer = self.plan["provenance"].get("storage_transfer")
                        if transfer:
                            self.panel_title = "보관함 이동분 · " + self.panel_title
                            self.transfer_status.set(f"인벤 이동 확인 {transfer['moved_count']}개 · "
                                                     f"현재 필터 정리 대상 {count}개")
                        self.root.title("대기 · " + self.panel_title)
                        self.filter_guide.set(
                            f"게임 필터   세트 {set_label}  ·  주 능력치 All  ·  보조 능력치 {sub_label}"
                            + ("  ·  다음 중 포함 1" if substat else "")
                            + "\n표시 형식 상세  ·  사용 중인 장비 숨김 켜기  ·  Max 강화 장비 숨김 "
                            + ("켜기" if hide_max else "끄기")
                            + "\n필터를 닫고 목록 맨 위, 선택 수 [0]에서 시작하세요.")
                    elif self.trial_ready:
                        title, guide = trial_filters(self.plan["targets"])
                        self.panel_title = title
                        self.root.title("대기 · " + title)
                        self.filter_guide.set(guide)
                    for item in self.table.get_children(): self.table.delete(item)
                    # The export retains the in-game display order. The manifest
                    # canonicalizes these fields to match the same item in any order.
                    for row, stats, speed in preview_rows(self.plan["targets"], self.export["items"]):
                        lines = []
                        for stat in stats:
                            kind = stat["type"]
                            label = TYPE_LABELS.get(kind, kind).removesuffix(" %")
                            unit = "%" if kind.endswith("Percent") else ""
                            lines.append(f"{label} {stat['value']}{unit}")
                        subs = ", ".join(lines)
                        interval = row["enhance_range"]
                        self.table.insert("","end",values=(speed or "—",row["id"],VALUE_LABELS.get(row["slot"],row["slot"]),
                            SET_LABELS.get(row["set"],row["set"]),f"+{interval[0]}~{interval[1]}",subs))
                    bucket = sum(r["enhancement_precision"]=="bucket" for r in self.plan["targets"])
                    self.status.set(f"요청 {self.plan['requested_count']}개 → 대상 {self.plan['target_count']}개 / 제외 {len(self.plan['excluded'])}개 / 강화 구간 대조 {bucket}개")
                    self.accept_button.configure(state="normal" if self.plan["target_count"] else "disabled")
                    if self.filter_plan:
                        if self.plan["target_count"] and self.plan["archived_preview"] is False:
                            self.accepted = self.plan
                            self.accept_button.pack_forget()
                            self.start_button.configure(state="disabled" if self.update_required else "normal")
                            self.status.set(f"정리 대상 {count}개 준비 완료 · 게임 필터를 맞추고 시작을 누르세요.")
                        elif self.plan["target_count"]:
                            self.accept_button.pack(side="left", padx=7)
                            self.status.set(f"보관된 판정 목록 {count}개 · 확인 후 이 목록 사용을 누르세요.")
                        else:
                            self.accept_button.pack_forget()
                            self.status.set("이 필터에는 남은 정리 대상이 없습니다.")
                        if previous_verified:
                            self.status.set(
                                f"지난 검증분 {count}개 · 모두 팔았으면 판매 반영, 일부만 팔았으면 표에서 판매한 행을 Ctrl/Shift로 선택한 뒤 반영하세요."
                                if count else "이 실행에서 현재 판정·필터에 맞는 미처리 검증 장비가 없습니다.")
                        self.append(self.panel_title)
                    origin = self.plan["provenance"].get("kind")
                    if (not self.filter_plan and self.plan["target_count"] and self.plan["archived_preview"] is False
                            and (origin == INDEPENDENT_REVIEW or (self.trial_ready and origin == "current_grading"))):
                        self.accepted = deepcopy(self.plan)
                        self.start_button.configure(state="disabled" if self.update_required else "normal")
                        self.status.set(f"정리 대상 {self.plan['target_count']}개 준비 완료 · 게임 필터를 맞추고 시작을 누르세요.")
                        self.append(self.status.get())
                    elif not self.filter_plan:
                        self.append("파일의 기존 판정만 불러왔습니다. 새 장비 평가는 수행하지 않습니다. 확인 후 ‘이 목록 사용’을 누르세요.")
                elif kind == "probe":
                    number, message, mismatch = data
                    if number == self.probe_number:
                        self.probing = False
                        if self.resizing and self.accepted and self.accepted["target_count"] and not self.update_required:
                            self.start_button.configure(state="normal")
                        self.resizing = False
                        self.set_client_status(message, mismatch)
                        self.connect_button.configure(state="normal")
                        self.resize_button.configure(state="normal")
                elif kind == "client":
                    self.set_client_status(*data)
                elif kind == "phase":
                    self.phase = data
                    self.append(data)
                elif kind == "stale_grading":
                    self.run_started = self.run_filter = None
                    self._filter_changed()
                    self.status.set(data)
                    self.append(data)
                elif kind == "error":
                    if self.run_started is not None:
                        selected, sold = self.verified_counts
                        counts = f"게임 체크 수 미확인 · 검증된 대상 {selected}개 · 판매 확인 {sold}개"
                        self.announce("중지", data, counts)
                        data = f"{data} · {counts}"
                    self.run_started = None
                    self.status.set("중지: "+data); self.append(data)
                elif kind == "event":
                    self.run_event(data)
                elif kind == "finished":
                    result,error,folder = data
                    self.run_started = None
                    reason = error or RUN_REASONS.get(result["reason"], result["reason"])
                    complete = result["status"] in ("finished", "selection_ready") and not result.get("uncertain_action")
                    scanned = result["status"] == "scan_complete" and result.get("reached_end")
                    if scanned:
                        reason = RUN_REASONS["end_of_list_selection_unconfirmed"]
                    counts = (f"검증된 대상 {len(result['selected_keys'])}개 · 판매 확인 {len(result['sold_keys'])}개"
                              f" · 원본 명단 기준 미처리 {len(result['remaining_keys'])}개")
                    if result.get("scan_only_reason"):
                        counts += f" · 남은 목록에서 식별 {len(result.get('seen_remaining_keys', []))}개"
                    observed_count = result.get("last_observed_check_count")
                    if observed_count is not None:
                        counts = f"마지막 화면 체크 {observed_count}개 · " + counts
                    if not complete:
                        if observed_count is None:
                            counts = "게임 체크 수 미확인 · " + counts
                        if not (scanned or "체크를 확인" in reason or "선택을 확인" in reason):
                            reason += " 게임에 남은 체크를 확인하세요."
                    if result["status"] == "stopped" and not complete:
                        reason = "목록 끝 미확인 · " + reason
                    self.status.set(f"{reason} · 이동 확인 {self.confirmed_moves}회 · {counts}")
                    if result.get("completion_store_error"):
                        counts += " · 판매 기록 저장 실패"
                        self.status.set(self.status.get() + " · 판매 기록 저장 실패")
                        self.append("판매 기록 저장 실패 · " + result["completion_store_error"])
                    self.announce("탐색 완료" if scanned else "완료" if complete else "중지", reason, counts)
                    if result.get("uncertain_keys"):
                        self.append("체크 미확정 장비 ID · " + ", ".join(result["uncertain_keys"]))
                    if result.get("seen_remaining_keys"):
                        self.append("남은 목록에서 식별한 장비 ID · " + ", ".join(result["seen_remaining_keys"]))
                    self.append(self.status.get()); self.append("실행 기록: "+folder)
                    if self.filter_plan and self.run_filter is not None:
                        settings, sha, mode = self.run_filter
                        self.pending_manual_sales.pop(settings, None)
                        keys = ()
                        if (mode == "select_only" and result["selected_keys"] and not result["sold_keys"]
                                and self.plan and self.plan["source"]["sha256"] == sha):
                            if (result["status"] == "selection_ready" and complete
                                    and observed_count == len(result["selected_keys"])):
                                keys = tuple(result["selected_keys"])
                            else:
                                from .verified_batch import verified_run
                                batch = verified_run(Path(folder), self.plan)
                                if batch:
                                    keys = batch.keys
                                    self.append(f"이번 실행에서 상세 정보와 선택 기록이 확인된 장비 {len(keys)}개.")
                        if keys:
                            transfer_source = self.plan["provenance"].get("storage_transfer", {}).get("before_sha")
                            self.pending_manual_sales[settings] = (sha, keys, transfer_source)
                            self.append("게임에서 직접 판매한 장비를 확인한 뒤 판매 반영을 누르세요.")
                        if result["sold_keys"]:
                            self.plan = self.loaded_paths = None
                            self.table.delete(*self.table.get_children())
                        self.run_filter = None
                        self._show_manual_button()
                    self.accepted = None  # a new run requires a fresh visible-list/target review
                elif kind == "idle":
                    self.connect_button.configure(state="normal")
                    self.resize_button.configure(state="normal")
                    self.admin_button.configure(state="normal" if self.lower_access else "disabled")
                    for control in self.file_controls+[self.bucket_check,self.load_button,self.select_radio,self.sell_radio]:
                        control.configure(state="normal")
                    if self.trial_ready:
                        self.sell_radio.configure(state="disabled")
                    if self.filter_plan:
                        self.set_box.configure(state="readonly")
                        self.stat_box.configure(state="readonly")
                        self._show_manual_button()
                        if self.accepted and self.accepted["target_count"] and not self.update_required:
                            self.start_button.configure(state="normal")
                    self.accept_button.configure(state="normal" if self.plan and self.plan["target_count"] else "disabled")
                elif kind == "policy":
                    was_required = self.update_required
                    self.update_required = data["state"] == "required"
                    self.update_status.set(data.get("message","")+ (" · 원격 설정 주소 미등록 개발판" if not data.get("configured") else ""))
                    if self.update_required:
                        self.stop_event.set(); self.start_button.configure(state="disabled")
                        if data.get("download_url") and messagebox.askyesno("필수 업데이트",data["message"]+"\n업데이트 페이지를 열까요?"):
                            webbrowser.open(data["download_url"])
                    elif was_required and self.accepted and self.accepted["target_count"] and self.run_started is None:
                        self.start_button.configure(state="normal")
        except queue.Empty: pass
        if self.run_started is not None:
            elapsed = int(time.monotonic() - self.run_started)
            self.status.set(f"{self.phase} · 경과 {elapsed}초")
        self.root.after(100,self.drain)

    def close(self):
        self.closing = True
        if self.notice is not None:
            self.notice.close()
        self.stop_event.set()
        if self.busy():
            self.status.set("입력 중지와 기록 저장을 기다리는 중…")
            self.root.after(200,self.close)
        else: self.root.destroy()


def main(argv=None):
    parser = argparse.ArgumentParser(description="에픽세븐 장비 정리 실행창")
    parser.add_argument("--gear", type=Path, default=DEFAULT_GEAR, help="원본 gear.txt")
    parser.add_argument("--decision", type=Path, help="장비 판정 JSON, 대상 명단 JSON 또는 필터 모드의 계정 판정 기준 폴더")
    parser.add_argument("--allow-bucket", action="store_true", help="강화 구간 대조 허용")
    parser.add_argument("--mode", choices=("select_only","sell"), default="select_only",
                        help="표시할 실행 방식 (시작 버튼으로 실행)")
    parser.add_argument("--preload", action="store_true", help="실행창에서 명단을 바로 불러오기")
    workflow = parser.add_mutually_exclusive_group()
    workflow.add_argument("--grade-only", action="store_true", help="게임 연결 없이 gear 파일의 판정 기준 설정 및 재판정")
    workflow.add_argument("--trial-ready", action="store_true",
                        help="현재 판정 명단을 선택 전용 시험으로 준비")
    workflow.add_argument("--filter-plan", action="store_true", help="세트·부옵으로 정리 명단 불러오기")
    parser.add_argument("--unified-folder", type=Path, help="통합 장비판정기와 정리창이 공유하는 결과 폴더")
    parser.add_argument("--set", dest="set_key", choices=SET_LABELS, help="처음 표시할 세트")
    parser.add_argument("--substat", choices=TYPE_LABELS, help="처음 표시할 보조 능력치")
    parser.add_argument("--no-speed-prefilter", action="store_true", help="속도 빠른 탐색 끄기")
    parser.add_argument("--show-max-enhanced", action="store_true", help="+15 장비를 정리 대상에 포함")
    options = parser.parse_args(argv)
    if options.unified_folder:
        if not options.filter_plan:
            parser.error("--unified-folder는 --filter-plan에서 사용합니다.")
        if options.decision is None:
            options.decision = options.unified_folder / "장비판정.json"
    preload = options.preload or (options.trial_ready and options.decision is not None)
    if options.preload and options.decision is None:
        parser.error("--preload에는 --decision 파일 경로가 필요합니다.")
    if (options.set_key or options.substat) and not options.filter_plan:
        parser.error("--set과 --substat은 --filter-plan에서 사용합니다.")
    if options.grade_only:
        from .grading_dialog import GradingDialog
        root = tk.Tk()
        root.withdraw()
        try:
            GradingDialog(root, options.gear, on_close=root.destroy)
        except (OSError, ValueError) as error:
            messagebox.showerror("판정 기준 불러오기 실패", str(error), parent=root)
            root.destroy()
            return
        root.mainloop()
        return
    if sys.platform == "win32":
        # The original finder enables physical-pixel DPI awareness before Tk creates a window.
        from ..finder import window_finder
    root = tk.Tk()
    filters = (dict(filter_plan=True, set_key=options.set_key, substat=options.substat)
               if options.filter_plan else {})
    if options.unified_folder:
        filters["unified_folder"] = options.unified_folder
    if options.show_max_enhanced:
        filters["hide_max"] = False
    panel = CleanupPanel(root, gear_path=options.gear, decision_path=options.decision,
                         allow_bucket=options.allow_bucket, preload=preload, trial_ready=options.trial_ready, **filters)
    if options.no_speed_prefilter:
        panel.speed_sorted.set(False)
    if not options.trial_ready:
        panel.mode.set(options.mode)
    root.after(250, panel.check_connection)
    root.mainloop()


if __name__ == "__main__":
    main()
