"""Offline end-to-end smoke test of the distributed EXE. No game input."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import traceback
from unittest.mock import patch
from zipfile import ZipFile


def fixture(key, locked):
    initial_health = 174 if locked else 180
    return {
        "id": str(key), "ingameId": str(key), "gear": "Weapon", "set": "HitSet", "rank": "Epic",
        "level": 85, "enhance": 6, "e": 6694, "locked": locked, "storage": False, "ingameEquippedId": "undefined",
        "main": {"type": "Attack", "value": 500}, "mainStatBaseValue": 100, "mainStatValue": 500,
        "mainStatType": "att", "mainStatId": "cra6_wepo_m", "code": "test_weapon",
        "substats": [
            {"type": "Health", "value": initial_health + 309, "rolls": 3},
            {"type": "CriticalHitChancePercent", "value": 3, "rolls": 1},
            {"type": "CriticalHitDamagePercent", "value": 5, "rolls": 1},
            {"type": "EffectResistancePercent", "value": 4, "rolls": 1}],
        "op": [["att", 100], ["max_hp", initial_health], ["cri", .03], ["cri_dmg", .05], ["res", .04],
               ["max_hp", 151], ["max_hp", 158]]
    }


def check_report_permissions(folder, work):
    reference = folder / "permission-reference.tmp"
    reference.write_bytes(b"")
    saved = work / "acl.txt"
    icacls = Path(os.environ["SystemRoot"]) / "System32/icacls.exe"

    def dacl(name):
        subprocess.run([str(icacls), name, "/save", str(saved), "/q"], cwd=folder,
                       capture_output=True, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        return saved.read_text(encoding="utf-16-le").splitlines()[1]

    expected = dacl(reference.name)
    for name in ("장비판정.html", "장비판정.json", "판정설정.json"):
        if dacl(name) != expected:
            raise ValueError(f"{name} 파일에 보고서 폴더의 기본 읽기 권한이 전달되지 않았습니다.")


def replay_detail_images(reader, images):
    from PIL import Image
    import numpy as np
    from src.gear_cleanup.calibration import normalize_frame
    from src.gear_cleanup.live_vision import LiveInventoryReader
    from src.gear_cleanup.equip_detail import EquipTooltipReader
    from src.gear_cleanup.equip_filters_ui import _STATS, _stat_row, read_equip_filters
    from src.gear_cleanup.equip_vision import EquipmentScreenReader

    inventory = LiveInventoryReader(reader)
    equipment = EquipmentScreenReader(reader)
    tooltip = EquipTooltipReader(reader)
    observations = []
    for path in images:
        with Image.open(path) as image:
            frame, _ = normalize_frame(np.asarray(image.convert("RGB")))
        hero_view = equipment.read(frame)
        if hero_view["state"] != "unknown":
            observation = {"image": str(path), "heroView": hero_view,
                "detail": tooltip.read(frame, expected_slot=hero_view["slot"])}
            if hero_view["state"] in {"ready", "preview"}:
                observation["filters"] = read_equip_filters(frame)
            elif hero_view["state"] in {"main_filter", "sub_filter"}:
                visible = {stat: _stat_row(frame, stat) for stat in _STATS}
                observation["statMenu"] = {
                    stat: {"point": list(row[0]), "selected": bool(row[1])}
                    for stat, row in visible.items() if row
                }
            observations.append(observation)
            continue
        scene = inventory.read(frame, read_numbers=False)
        detail = reader.read(frame, scene)
        observations.append({"image": str(path), "detail": detail})
    return observations


def check_equip_button(dialog, work):
    from tkinter import ttk

    name = "자가진단 영웅"
    plan = work / "진단용_배분.json"
    plan.write_text(json.dumps({
        "sourceSha256": dialog.export["sha256"],
        "builds": [{"name": name, "mode": "current", "items": [{"gear": "Weapon", "id": "701"}]}],
    }, ensure_ascii=False), encoding="utf-8")
    dialog.load(plan)
    button = next(w for w in dialog.controls if isinstance(w, ttk.Button) and w.cget("text") == "장착 실행")
    completed = {"message": "진단 작업 완료", "slots": [], "verified": 1, "applied": 1, "pending": 0}
    with patch("src.gear_cleanup.equip_dialog.run_equip", return_value=completed) as worker:
        button.invoke()
        deadline = monotonic() + 5
        while dialog.job is not None and monotonic() < deadline:
            dialog.update()
            sleep(.01)
        assert worker.call_count == 1, (dialog.status.get(), dialog.notes["Weapon"].get())
        selected, targets, *_ = worker.call_args.args
        assert (selected, [str(x["id"]) for x in targets], worker.call_args.kwargs["commit"]) == (name, ["701"], True)
        assert dialog.job is None and completed["message"] in dialog.status.get(), dialog.status.get()


def run(result_file, images=()):
    result = {"ok": False}
    try:
        with TemporaryDirectory(prefix="gear-manager-check-") as temp:
            work = Path(temp)
            os.environ["GEAR_MANAGER_PUBLIC_ROOT"] = str(work / "profile")
            from src.gear_cleanup.account_review import regenerate_independent
            from src.gear_cleanup.control_panel import read_plan
            from src.gear_cleanup.reader import GearDetailReader
            from src.gear_cleanup.runtime_paths import ASSET_ROOT, DATA_ROOT
            from src.gear_cleanup.calibration import _template
            from src.backend.capture.win32 import Win32CaptureBackend
            from src.backend.input.win32 import Win32InputBackend
            from src.finder.window_resizer import WindowResizer
            from public_ui import EquipmentApp, report_folder
            from src.gear_cleanup.equip_dialog import EquipDialog
            from src.gear_cleanup.equip_filter_plan import choose_filters
            from distribution_info import show
            import tkinter as tk
            assert DATA_ROOT == (work / "profile").resolve()
            gear = work / "한글 장비.txt"
            malformed_boots = dict(fixture(703, False), gear="Boots", set="SpeedSet", level=0,
                                   main={"type": "Speed", "value": 0}, mainStatType="speed",
                                   mainStatId="cra6_boot_m", mainStatBaseValue=0, mainStatValue=0)
            malformed_boots["op"][0] = ["speed", 0]
            gear.write_text(json.dumps({"heroes": [], "items": [fixture(701, False), fixture(702, True),
                                                                 malformed_boots]}), encoding="utf-8")
            output = report_folder(gear)
            output.mkdir(parents=True)
            regenerate_independent(gear, output)
            check_report_permissions(output, work)
            result["reportPermissions"] = True
            decision = output / "장비판정.json"
            report = json.loads(decision.read_bytes())
            _, plan = read_plan(gear, decision, allow_bucket=True)
            assert report["summary"]["total"] == 3 and (output / "장비판정.html").stat().st_size > 1000
            ids = [x["id"] for x in plan["targets"]]
            assert ids == ["701"], (ids, report["summary"])
            result.update(items=3, cleanupTargets=ids, html=True, malformedBootsIsolated=True)
            reader = GearDetailReader()
            assert reader._engine() is not None
            assert _template("settings").size
            result["ocr"] = True
            if images:
                result["observations"] = replay_detail_images(reader, images)
            window=tk.Tk()
            window.withdraw()
            try:
                app = EquipmentApp(window)
                window.update_idletasks()
                result["windowTitle"] = window.title()
                gear.write_text("데이터 내보내기 " + str(gear), encoding="utf-8")
                app.choose(str(gear))
                assert "disabled" not in app.report_button.state() and "disabled" in app.clean_button.state()
                with patch.object(app, "open_file") as opener:
                    app.open_report()
                    opener.assert_called_once_with(output / "장비판정.html")
                result["savedReportReadableAfterInvalidExport"] = True
                equip_gear = work / "장착용 기어.json"
                equip_items = [dict(fixture(701, False), enhance=15), fixture(702, True)]
                equip_gear.write_text(json.dumps({"items": equip_items}), encoding="utf-8")
                dialog = EquipDialog(window, equip_gear, lambda: True)
                dialog.withdraw()
                assert len(dialog.ids) == 6
                assert not dialog.current_filters.get()
                query = choose_filters(dialog.export["items"][0], dialog.export)
                assert (query["set"], query["candidates"]) == ("HitSet", 2)
                check_equip_button(dialog, work)
                result["equipButtonDispatch"] = True
                dialog.close()
                result["heroEquipment"] = True
                result["autoEquipFilters"] = True
            finally:
                window.destroy()
            legal = ASSET_ROOT / "legal"
            if not legal.exists():
                legal = Path(__file__).parent / "build_resources/legal"
            with ZipFile(legal / "Source.zip") as archive:
                assert "backend/src/gear_cleanup/runner.py" in archive.namelist()
                assert "backend/src/gear_cleanup/equip_filters_ui.py" in archive.namelist()
                engine_data = Path(__file__).resolve().parent / "engine"
                for name in ("hero-index.json", "extra-builds.json"):
                    assert archive.read("engine/" + name) == (engine_data / name).read_bytes()
            with ZipFile(legal / "Licenses.zip") as archive:
                assert "Application-GPLv3.txt" in archive.namelist()
            result["ok"] = True
    except Exception:
        result["error"] = traceback.format_exc()
    result_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result["ok"] else 1
