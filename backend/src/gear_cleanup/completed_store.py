"""Persist confirmed disposals so overlapping filters share the same remainder."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
from tempfile import NamedTemporaryFile
from .runtime_paths import DATA_ROOT, PUBLIC, history_path


_SCHEMA = """CREATE TABLE IF NOT EXISTS completed (
    source_sha TEXT NOT NULL, gear_id TEXT NOT NULL, PRIMARY KEY (source_sha, gear_id)
) WITHOUT ROWID"""
REVIEW_DIRECTORY = (DATA_ROOT / "completed" if PUBLIC else
                    Path(__file__).resolve().parents[4] / "gear-review-local" / "completed")
REPORT_GEAR_DIRECTORY = Path.home() / "Documents" / "FribbelsOptimizerSaves"


def _database(gear_path, source_sha):
    if not isinstance(source_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", source_sha):
        raise ValueError("장비 파일의 지문을 확인할 수 없습니다.")
    return history_path(gear_path)


def _import_neighbor_completions(gear_path, source_sha, destination):
    """Keep local pre-EXE sales for this exact export, even from a read-only folder."""
    if not PUBLIC:
        return
    legacy = Path(gear_path).resolve().parent / "gear-cleanup-history.sqlite3"
    if legacy == destination or not legacy.is_file():
        return
    with closing(sqlite3.connect(legacy.as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='completed'").fetchone():
            return
        rows = db.execute("SELECT source_sha, gear_id FROM completed WHERE source_sha = ?", (source_sha,)).fetchall()
    if rows:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(destination)) as db, db:
            db.execute(_SCHEMA)
            db.executemany("INSERT OR IGNORE INTO completed VALUES (?, ?)", rows)


def read_completed(gear_path, source_sha):
    path = _database(gear_path, source_sha)
    _import_neighbor_completions(gear_path, source_sha, path)
    if not path.exists():
        return set()
    with closing(sqlite3.connect(path)) as db:
        db.execute(_SCHEMA)
        rows = db.execute("SELECT gear_id FROM completed WHERE source_sha = ?", (source_sha,))
        return {row[0] for row in rows}


def record_completed(gear_path, source_sha, keys, *, transfer_before_sha=None):
    path = _database(gear_path, source_sha)
    if isinstance(keys, (str, bytes)):
        raise ValueError("장비 ID 목록이 필요합니다.")
    keys = list(keys)
    if any(not isinstance(key, str) or not key.strip() for key in keys):
        raise ValueError("완료한 장비 ID를 확인할 수 없습니다.")
    if not keys:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(_SCHEMA)
        db.executemany("INSERT OR IGNORE INTO completed VALUES (?, ?)", ((source_sha, key) for key in keys))
        if transfer_before_sha and transfer_before_sha != source_sha:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='storage_transfer'").fetchone():
                row = db.execute("SELECT baseline FROM storage_transfer WHERE path=?",
                                 (str(Path(gear_path).resolve()),)).fetchone()
                baseline = json.loads(row[0]) if row else {}
                if baseline.get("source_sha") == transfer_before_sha:
                    _database(gear_path, transfer_before_sha)
                    moved = set(keys).intersection(baseline["ids"])
                    db.executemany("INSERT OR IGNORE INTO completed VALUES (?, ?)",
                                   ((transfer_before_sha, key) for key in moved))


def _publish_sidecar(directory, sha, ids):
    target = directory / (sha + ".js")
    payload = json.dumps({"sourceSha": sha, "ids": ids}, separators=(",", ":"))
    content = ("window.gearCleanupCompleted = " + payload + ";\n").encode("utf-8")
    try:
        if target.read_bytes() == content:
            return
    except FileNotFoundError:
        pass
    with NamedTemporaryFile(dir=directory, suffix=".tmp", delete=False) as out:
        temporary = Path(out.name)
    try:
        temporary.write_bytes(content)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def refresh_reports(gear_path, source_sha):
    """Publish committed selections for local and file:// HTML. Return any retry notice."""
    path = _database(gear_path, source_sha)
    if not PUBLIC and path.parent != REPORT_GEAR_DIRECTORY.resolve():
        return f"HTML 완료 연동은 {REPORT_GEAR_DIRECTORY} 폴더의 판매 기록을 사용합니다."
    try:
        _import_neighbor_completions(gear_path, source_sha, path)
        path.parent.mkdir(parents=True, exist_ok=True)
        REVIEW_DIRECTORY.mkdir(parents=True, exist_ok=True)
        # Serialize the read AND the atomic replace with all writers. A slow
        # publisher must never replace a newer snapshot with its earlier set.
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(_SCHEMA)
            snapshots = {source_sha}
            snapshots.update(row[0] for row in db.execute("SELECT DISTINCT source_sha FROM completed"))
            failures = []
            for sha in sorted(snapshots):
                _database(gear_path, sha)
                ids = [row[0] for row in db.execute(
                    "SELECT gear_id FROM completed WHERE source_sha = ? ORDER BY gear_id", (sha,))]
                try:
                    _publish_sidecar(REVIEW_DIRECTORY, sha, ids)
                except OSError as error:
                    failures.append(f"{sha[:8]} · {error}")
            if failures:
                return "HTML 처리완료 표시 갱신 대기 · 목록을 불러오면 다시 시도합니다. " + ", ".join(failures)
    except (OSError, sqlite3.Error, ValueError) as error:
        return f"HTML 처리완료 표시 갱신 대기 · 다음 목록 불러오기 때 다시 동기화합니다. {error}"
    return None


def record_and_publish(gear_path, source_sha, keys, *, transfer_before_sha=None):
    record_completed(gear_path, source_sha, keys, transfer_before_sha=transfer_before_sha)
    return refresh_reports(gear_path, source_sha)
