"""Build the Windows one-file release and embed its corresponding source and notices."""
import importlib.metadata
import os
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.parse import urlsplit
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
BACKEND = Path(os.environ.get("GEAR_APP_SOURCE", HERE / "backend"))
if not BACKEND.is_dir():
    BACKEND = HERE.parent / "2026-11-19-eab-review/EAB-main"
RESOURCES = HERE / "build_resources"
PACKAGES = ("numpy", "opencv-python", "pillow", "rapidocr-onnxruntime", "onnxruntime", "pyyaml",
            "shapely", "pyclipper", "six", "tqdm", "flatbuffers", "protobuf", "packaging",
            "colorama", "pyinstaller")


def project_files():
    for file in ("main.py", "public_ui.py", "distribution_info.py", "diagnostics.py", "build.py",
                 "gear_manager.spec", "BUILD.md", "NOTICE.md", "requirements-build.txt", "Node-LICENSE.txt"):
        yield HERE / file, file
    for file in sorted((HERE / "engine").rglob("*")):
        if file.is_file() and file.suffix in {".py", ".cjs", ".js", ".json", ".html", ".css"} and "__pycache__" not in file.parts:
            yield file, file.relative_to(HERE).as_posix()
    for file in sorted((HERE / "tools").glob("*.cjs")):
        yield file, file.relative_to(HERE).as_posix()
    yield HERE / "tools/epic7coach-roster.json", "tools/epic7coach-roster.json"
    for file in ("src/__init__.py", "src/version.py", "src/core/__init__.py", "src/core/device.py", "LICENSE",
                 "assets/ocr/korean_PP-OCRv4_rec_mobile.onnx", "assets/ocr/LICENSE-RapidOCR.txt", "assets/ocr/README.md"):
        yield BACKEND / file, "backend/" + file
    for name in ("gear_cleanup", "finder", "backend", "display"):
        for file in sorted((BACKEND / "src" / name).rglob("*.py")):
            yield file, "backend/" + file.relative_to(BACKEND).as_posix()
    for file in sorted((BACKEND / "images/gear_cleanup").glob("*.png")):
        yield file, "backend/" + file.relative_to(BACKEND).as_posix()


def add_licenses():
    with ZipFile(RESOURCES / "legal/Licenses.zip", "w", ZIP_DEFLATED) as archive:
        archive.write(BACKEND / "LICENSE", "Application-GPLv3.txt")
        archive.write(HERE / "Node-LICENSE.txt", "Node.js-LICENSE.txt")
        archive.write(BACKEND / "assets/ocr/LICENSE-RapidOCR.txt", "RapidOCR-model-Apache-2.0.txt")
        archive.write(BACKEND / "assets/ocr/README.md", "RapidOCR-model-source.md")
        archive.write(Path(sys.base_prefix) / "LICENSE.txt", "Python-LICENSE.txt")
        for term in (Path(sys.base_prefix) / "tcl").glob("*/license.terms"):
            archive.write(term, f"TclTk/{term.parent.name}-license.terms")
        for name in PACKAGES:
            dist = importlib.metadata.distribution(name)
            for relative in dist.files or ():
                if any(w in relative.name.lower() for w in ("license", "copying", "thirdpartynotices", "copyright", "notice.txt")):
                    full = Path(dist.locate_file(relative))
                    if full.is_file():
                        archive.write(full, f"packages/{name}/{str(relative).replace('..', '_parent')}")


def main():
    node = shutil.which("node")
    if node is None:
        raise SystemExit("A Windows Node.js installation is required to build.")
    os.environ["GEAR_BUILD_NODE"] = node
    os.environ["GEAR_APP_SOURCE"] = str(BACKEND)
    (RESOURCES / "legal").mkdir(parents=True, exist_ok=True)
    with ZipFile(RESOURCES / "legal/Source.zip", "w", ZIP_DEFLATED) as archive:
        for source, destination in project_files():
            archive.write(source, destination)
    add_licenses()
    endpoint = os.environ.get("GEAR_RELEASE_POLICY_URL", "").strip()
    if endpoint and (urlsplit(endpoint).scheme != "https" or not urlsplit(endpoint).hostname):
        raise ValueError("GEAR_RELEASE_POLICY_URL requires an HTTPS endpoint.")
    (RESOURCES / "policy-url.txt").write_text(endpoint, encoding="utf-8")
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN",
                    str(HERE / "gear_manager.spec")], cwd=HERE, check=True)


if __name__ == "__main__":
    main()
