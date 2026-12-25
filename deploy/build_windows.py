"""Build the Windows x64 desktop and grading worker as a ZIP or setup EXE."""

import argparse
from datetime import datetime
from importlib import metadata
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parent.parent
NOTICE_PACKAGES = (
    "PyInstaller", "PyQt6", "PyQt6-Qt6", "PyQt6-sip", "Pillow", "httpx", "httpcore",
    "certifi", "anyio", "idna", "h11", "pydantic", "pydantic-core", "annotated-types",
    "typing-extensions", "typing-inspection", "qrcode",
)


def copy_notices(folder):
    for name in NOTICE_PACKAGES:
        dist = metadata.distribution(name)
        for file in dist.files or ():
            index = next((i for i, part in enumerate(file.parts) if part.endswith(".dist-info")), None)
            if index is None or not any(part.lower().startswith(("license", "copying", "notice"))
                                        for part in file.parts[index + 1:]):
                continue
            target = folder / name / Path(*file.parts[index + 1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(dist.locate_file(file), target)


def prepare_bundle(release):
    bundle = release / "ALC Learn"
    shutil.copyfile(ROOT / "deploy" / "windows-test.md", bundle / "Start here.txt")
    copy_notices(bundle / "Third-party notices")
    return bundle


def archive_bundle(release):
    bundle = prepare_bundle(release)
    archive = release / "ALC-Learn-Windows-x64.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zip_file:
        for file in sorted(bundle.rglob("*")):
            if file.is_file():
                zip_file.write(file, file.relative_to(release))
    return archive


def main():
    if sys.platform != "win32" or platform.machine().upper() not in ("AMD64", "X86_64") or sys.maxsize < 2**32:
        sys.exit("Build this package using 64-bit Python on Windows x64.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, default=ROOT / "output" / "windows-release",
                        help="Directory for timestamped releases")
    parser.add_argument("--setup-version", metavar="X.Y.Z", help="Build a setup EXE with this version")
    parser.add_argument("--compiler", type=Path, help="Path to the NSIS makensis.exe")
    args = parser.parse_args()
    release = args.output_root.resolve() / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    release.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="build-", dir=release) as work:
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--distpath", str(release),
            "--workpath", work, str(ROOT / "deploy" / "alc_windows.spec"),
        ], cwd=ROOT, check=True)
    if args.setup_version:
        bundle = prepare_bundle(release)
        command = [sys.executable, str(ROOT / "deploy" / "build_setup.py"),
                   str(bundle), "--version", args.setup_version]
        if args.compiler:
            command.extend(["--compiler", str(args.compiler.resolve())])
        subprocess.run(command, cwd=ROOT, check=True)
    else:
        print(f"Windows test ZIP: {archive_bundle(release)}", flush=True)


if __name__ == "__main__":
    main()
