"""Build a per-user Windows setup EXE from a previously built desktop folder."""

import argparse
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "deploy" / "alc_setup.nsi"


def find_compiler(path):
    candidates = (path, shutil.which("makensis.exe"),
                  ROOT / "output" / "windows-tools" / "nsis-3.13" / "makensis.exe",
                  Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "NSIS" / "makensis.exe")
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate).resolve()
    raise FileNotFoundError("Install NSIS or pass the full path to makensis.exe with --compiler.")


def compile_setup(compiler, bundle, output, version, *, test_root=None, test_id=None):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) or any(int(part) > 65535 for part in version.split(".")):
        raise ValueError("Use a Windows version with three components, such as 1.0.0.")
    files = ("ALC Learn.exe", "ALC Grade Worker.exe")
    directories = ("_internal", "Third-party notices")
    if any(not (bundle / file).is_file() for file in files) or any(
            not (bundle / folder).is_dir() for folder in directories):
        raise FileNotFoundError("Choose a complete 'ALC Learn' folder produced by build_windows.py.")
    options = [f"/DBUNDLE_DIR={bundle.resolve()}", f"/DRELEASE_EXE={output.resolve()}",
               f"/DAPP_VERSION={version}"]
    if test_root is not None:
        options.extend((f"/DTEST_ROOT={test_root.resolve()}", f"/DTEST_ID={test_id}"))
    # NSIS stages a copy of the payload in the Windows temporary directory.
    # Keep that file on the selected release drive as well.
    with tempfile.TemporaryDirectory(prefix="nsis-", dir=output.resolve().parent) as work:
        env = {**os.environ, "TEMP": work, "TMP": work}
        subprocess.run([str(compiler), "/V3", *options, str(SCRIPT)], check=True, cwd=ROOT, env=env)
    return output


def main():
    if sys.platform != "win32":
        sys.exit("Build the setup EXE on Windows.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, help="The unpacked ALC Learn folder")
    parser.add_argument("--version", default="1.0.0")
    parser.add_argument("--compiler", type=Path)
    args = parser.parse_args()
    bundle = args.bundle.resolve()
    output = bundle.parent / f"ALC-Learn-Setup-{args.version}-x64.exe"
    try:
        compile_setup(find_compiler(args.compiler), bundle, output, args.version)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")
    print(f"Windows setup EXE: {output}", flush=True)


if __name__ == "__main__":
    main()
