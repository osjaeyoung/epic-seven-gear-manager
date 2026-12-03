"""Read packaged resources separately from the current Windows user's state."""
import os
from pathlib import Path
import sys


FROZEN = bool(getattr(sys, "frozen", False))
_public_data = os.environ.get("GEAR_MANAGER_PUBLIC_ROOT")
PUBLIC = FROZEN or bool(_public_data)
ASSET_ROOT = Path(sys._MEIPASS) if FROZEN else Path(__file__).resolve().parents[2]
if PUBLIC:
    local_appdata = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    DATA_ROOT = Path(_public_data).expanduser().resolve() if _public_data else local_appdata / "EpicSevenGearManager"
else:
    DATA_ROOT = ASSET_ROOT


def history_path(gear_path):
    directory = DATA_ROOT if PUBLIC else Path(gear_path).expanduser().resolve().parent
    return directory / "gear-cleanup-history.sqlite3"
