"""Windows entry point for the single-file edition."""
import os
from pathlib import Path
import sys


def main():
    if not getattr(sys, "frozen", False):
        source = Path(os.environ.get("GEAR_APP_SOURCE", Path(__file__).parent / "backend"))
        if not (source / "src/gear_cleanup").is_dir():
            source = Path(__file__).parent.parent / "2026-11-19-eab-review/EAB-main"
        sys.path.insert(0, str(source))
        os.environ.setdefault("GEAR_MANAGER_PUBLIC_ROOT", str(Path(os.environ["LOCALAPPDATA"]) / "EpicSevenGearManager"))
    if sys.argv[1:2] == ["--self-test"]:
        from diagnostics import run
        return run(Path(sys.argv[2]), [Path(arg) for arg in sys.argv[3:]])
    if sys.argv[1:2] == ["--cleanup"]:
        from src.gear_cleanup.control_panel import main as open_cleaner
        return open_cleaner(sys.argv[2:])
    from public_ui import main as open_app
    return open_app()


if __name__ == "__main__":
    from multiprocessing import freeze_support
    freeze_support()
    sys.exit(main())
