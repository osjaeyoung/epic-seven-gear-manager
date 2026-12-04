"""Grade one chosen Fribbels export and publish its JSON and offline HTML together."""
from contextlib import ExitStack, closing
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory

from src.gear_cleanup.completed_store import read_completed, refresh_reports
from src.gear_cleanup.matching import _identifier, load_export
from src.gear_cleanup.targets import build_manifest


ASSETS = Path(__file__).resolve().parent


def goals_path(gear):
    return gear.with_name(gear.stem + ".영웅목표.json")


def _read_goals(gear):
    try:
        return goals_path(gear).read_bytes()
    except FileNotFoundError:
        return None


def _json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def _publication_copy(source, directory, scratch):
    # On NTFS a rename keeps the source DACL. Create final files beside the
    # report so they inherit this user's report-folder permissions.
    with source.open("rb") as src:
        with NamedTemporaryFile(dir=directory, prefix=".publish-", suffix=".tmp", delete=False) as dst:
            temp = Path(dst.name)
            scratch.callback(temp.unlink, missing_ok=True)
            shutil.copyfileobj(src, dst)
    return temp


def _publish(directory, stage, gear, digest, goal_bytes):
    # A transaction serializes independent EXE instances. JSON is the commit marker
    # watched by the cleanup window. Prepare all backups before the first replace.
    with closing(sqlite3.connect(directory / ".publish.sqlite3", timeout=30)) as lock, lock, ExitStack() as scratch:
        lock.execute("BEGIN IMMEDIATE")
        with gear.open("rb") as data:
            if file_digest(data, "sha256").hexdigest() != digest:
                raise ValueError("판정 도중 원본 GEAR가 바뀌었습니다. 새 파일로 다시 판정하세요.")
        if _read_goals(gear) != goal_bytes:
            raise ValueError("판정 도중 영웅 목표가 바뀌었습니다. 다시 판정하세요.")
        names = ("판정설정.json", "장비판정.html", "장비판정.json")
        incoming = {name: _publication_copy(stage / name, directory, scratch) for name in names}
        backups = {}
        unreadable = set()
        for name in names:
            try:
                backups[name] = _publication_copy(directory / name, directory, scratch)
            except FileNotFoundError:
                pass
            except PermissionError:
                # Older releases could leave administrator-only reports. Save
                # their directory entry for rollback even when reading is denied.
                unreadable.add(name)
        replaced = []
        try:
            for name in names:
                target = directory / name
                if name in unreadable:
                    previous = stage / (name + ".previous")
                    os.replace(target, previous)
                    backups[name] = previous
                    replaced.append(name)
                os.replace(incoming[name], target)
                if name in unreadable:
                    continue
                replaced.append(name)
        except OSError:
            for name in reversed(replaced):
                if name in backups:
                    os.replace(backups[name], directory / name)
                else:
                    (directory / name).unlink(missing_ok=True)
            raise


def generate(gear, out_dir, settings, *, node, completed_dir):
    gear = Path(gear).resolve(strict=True)
    out_dir = Path(out_dir).resolve()
    if any(gear == out_dir / name for name in ("장비판정.json", "판정설정.json", "장비판정.html")):
        raise ValueError("판정 결과 파일과 GEAR 원본 경로가 겹칩니다. Fribbels에서 내보낸 원본을 선택하세요.")
    out_dir.mkdir(parents=True, exist_ok=True)
    source = load_export(gear)
    ids = [_identifier(item) for item in source["items"]]
    if None in ids or len({str(key) for key in ids}) != len(ids):
        raise ValueError("GEAR에 장비 ID가 없거나 중복됩니다. 게임에서 새로 내보낸 파일을 선택하세요.")
    # Validate screen identity against all gear, including items later protected by the grader.
    manifest = build_manifest(source, [str(key) for key in ids], allow_bucket_identity=True)
    digest = source["sha256"]
    goal_bytes = _read_goals(gear)
    if goal_bytes is not None:
        try:
            goal_config = json.loads(goal_bytes.decode("utf-8-sig"))
            if not isinstance(goal_config, dict) or goal_config.get("version") != 1:
                raise ValueError("version 1 형식이 필요합니다")
        except (UnicodeError, ValueError) as exc:
            raise ValueError(f"{goals_path(gear).name}을 읽을 수 없습니다. {exc}") from exc
    refresh_reports(gear, digest)
    completed = read_completed(gear, digest)
    with TemporaryDirectory(dir=out_dir, prefix=".grade-") as temp:
        stage = Path(temp)
        context = {
            "sourceSha256": digest, "completedIds": sorted(completed),
            "excluded": {r["id"]: r["reasons"] for r in manifest["excluded"]},
            "outputDir": str(out_dir), "completionScript": str(Path(completed_dir).resolve() / (digest + ".js")),
        }
        if goal_bytes is not None:
            context["heroGoals"] = goal_config
            context["heroGoalsSha256"] = sha256(goal_bytes).hexdigest()
        _json(stage / "context.json", context)
        _json(stage / "판정설정.json", settings)
        args = [str(node), str(ASSETS / "review.cjs"), "--gear", str(gear), "--stage", str(stage),
                "--settings", str(stage / "판정설정.json"), "--context", str(stage / "context.json")]
        proc = subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if proc.returncode:
            raise ValueError((proc.stderr or proc.stdout).strip()[-1200:] or f"판정 실패 ({proc.returncode})")
        report = json.loads((stage / "장비판정.json").read_text(encoding="utf-8"))
        if (report.get("source", {}).get("sha256") != digest or report["summary"]["total"] != len(ids)
                or {item["id"] for item in report["items"]} != {str(key) for key in ids}):
            raise ValueError("판정 결과와 원본 장비 목록이 다릅니다.")
        _json(stage / "판정설정.json", report["settings"])
        _publish(out_dir, stage, gear, digest, goal_bytes)
        return {**report["summary"], **{key: report["cleanupImport"][key] for key in ("eligibleCount", "requestedCount")}}


if __name__ == "__main__":
    import argparse
    import sys
    from src.gear_cleanup.completed_store import REVIEW_DIRECTORY

    parser = argparse.ArgumentParser(description="GEAR와 같은 이름의 영웅 목표로 장비를 판정합니다.")
    parser.add_argument("--gear", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--node", required=True)
    options = parser.parse_args()
    result = generate(options.gear, options.out_dir, json.load(sys.stdin), node=options.node, completed_dir=REVIEW_DIRECTORY)
    print(json.dumps(result, ensure_ascii=False))
