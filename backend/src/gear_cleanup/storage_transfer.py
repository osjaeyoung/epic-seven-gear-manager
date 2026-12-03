"""Track ordinary gear the user withdrew between two Fribbels exports."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from .filter_plan import _set_targets
from .matching import _identifier
from .runtime_paths import history_path
from .targets import _present, _protection, is_chaos_item


def _ordinary_ids(items, *, stored):
    ids = set()
    for item in items:
        key = _identifier(item)
        if key is None or _present(item.get("storage")) != stored or is_chaos_item(item):
            continue
        if not stored and "equipped_in_export" in _protection(item):
            continue
        ids.add(str(key))
    return ids


def transfer_before_move(export):
    keys = sorted(_ordinary_ids(export["items"], stored=True))
    if not keys:
        raise ValueError("이 gear.txt에는 보관함에 있는 일반 장비가 없습니다.")
    return {"source_sha": export["sha256"], "ids": keys}


def read_transfer(gear_path):
    path = Path(gear_path).expanduser().resolve()
    database = history_path(path)
    if not database.exists():
        return None
    with closing(sqlite3.connect(database)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='storage_transfer'").fetchone():
            row = db.execute("SELECT baseline FROM storage_transfer WHERE path = ?", (str(path),)).fetchone()
            if row:
                return json.loads(row[0])
    return None


def save_transfer(gear_path, baseline):
    path = Path(gear_path).expanduser().resolve()
    database = history_path(path)
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS storage_transfer (path TEXT PRIMARY KEY, baseline TEXT NOT NULL)")
        if baseline is None:
            db.execute("DELETE FROM storage_transfer WHERE path = ?", (str(path),))
        else:
            db.execute("INSERT OR REPLACE INTO storage_transfer VALUES (?, ?)", (str(path), json.dumps(baseline)))


def restrict_to_withdrawn(export, plan, baseline):
    if baseline["source_sha"] == export["sha256"]:
        raise ValueError("이동 전과 같은 gear.txt입니다. 게임에서 일반 장비를 인벤으로 옮긴 뒤 같은 경로에 다시 내보내세요.")
    moved = set(baseline["ids"]) & _ordinary_ids(export["items"], stored=False)
    _set_targets(plan, [row for row in plan["targets"] if row["id"] in moved])
    plan["provenance"]["storage_transfer"] = {"before_sha": baseline["source_sha"], "moved_count": len(moved)}
