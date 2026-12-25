"""Smoke-test setup, upgrade, and uninstall without touching the real installation."""

import argparse
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import time
from uuid import uuid4
import winreg

from build_setup import compile_setup, find_compiler


@contextmanager
def locked_executable(path):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                          wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    open_file.restype = wintypes.HANDLE
    handle = open_file(str(path), 0x80000000, 1, None, 3, 0, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.CloseHandle(handle)


def installed_version(key):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as handle:
        return winreg.QueryValueEx(handle, "DisplayVersion")[0]


def verify_shortcut(link, executable):
    script = '(New-Object -ComObject WScript.Shell).CreateShortcut($env:ALC_SMOKE_SHORTCUT).TargetPath'
    powershell = Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
                            check=True, capture_output=True, text=True,
                            env={**os.environ, "ALC_SMOKE_SHORTCUT": str(link)}, timeout=20)
    assert link.is_file() and Path(result.stdout.strip()) == executable, link


def seed_profile(profile):
    data = profile / "ALC Learn"
    key = data / "answer_keys" / "Class 6" / "Science" / "Chapter 1" / "Worksheet 1.pdf"
    batch = data / "output" / "desktop-batches" / "test-batch"
    registry = data / "backend-data" / "desktop-key-registry.json"
    key.parent.mkdir(parents=True)
    batch.mkdir(parents=True)
    registry.parent.mkdir(parents=True)
    key.write_bytes(b"%PDF-1.4\nSynthetic answer key for installer preservation test\n")
    registry.write_text(json.dumps({"worksheets": {"test-key": str(key)}, "rotations": {}}), encoding="utf-8")
    summary = batch / "summary.json"
    summary.write_text('{"counts":{"EVALUATED":1}}', encoding="utf-8")
    checkpoint, usage = batch / "batch.sqlite3", batch / "run-steps.sqlite3"
    with sqlite3.connect(checkpoint) as db:
        db.execute("CREATE TABLE submissions (submission_id TEXT, state TEXT)")
        db.execute("INSERT INTO submissions VALUES ('sample', 'EVALUATED')")
    db.close()
    with sqlite3.connect(usage) as db:
        db.execute("CREATE TABLE steps (stage TEXT, input_tokens INTEGER, elapsed REAL)")
        db.execute("INSERT INTO steps VALUES ('grade', 250, 8.1)")
    db.close()
    return {path: path.read_bytes() for path in (key, registry, summary, checkpoint, usage)}


def smoke_test(root, compiler, bundle, version):
    root = root.resolve()
    test_id = uuid4().hex
    reg_key = rf"Software\ALCLearnSetupTest\{test_id}"
    program = root / "Programs" / "ALC Learn"
    exe = program / "app" / "ALC Learn.exe"
    links = [root / folder / "ALC Learn.lnk" for folder in ("Desktop", "Start Menu")]
    for link in links:
        link.parent.mkdir()

    library = root / "Old build"
    (library / "_internal").mkdir(parents=True)
    (library / "Third-party notices").mkdir()
    (library / "_internal" / "old-runtime.txt").write_text("old payload", encoding="utf-8")
    (library / "Third-party notices" / "test-notice.txt").write_text("test fixture", encoding="utf-8")
    for name in ("ALC Learn.exe", "ALC Grade Worker.exe"):
        shutil.copyfile(bundle / name, library / name)

    old = compile_setup(compiler, library, root / "Old Setup.exe", "0.9.0", test_root=root, test_id=test_id)
    new = compile_setup(compiler, bundle, root / "New Setup.exe", version, test_root=root, test_id=test_id)
    profile = root / "Local AppData"
    env = {**os.environ, "LOCALAPPDATA": str(profile), "QT_QPA_PLATFORM": "offscreen"}
    saved = seed_profile(profile)

    def verify_profile():
        assert all(path.read_bytes() == contents for path, contents in saved.items())

    def run(setup, *, check=True):
        return subprocess.run([str(setup), "/S"], cwd=root, env=env, check=check, timeout=300)

    try:
        run(old)
        assert (program / "app" / "_internal" / "old-runtime.txt").is_file()
        assert installed_version(reg_key) == "0.9.0"
        for link in links:
            verify_shortcut(link, exe)
        verify_profile()
        print("Fresh setup installed the app and both shortcuts.", flush=True)

        with locked_executable(exe):
            assert run(new, check=False).returncode != 0, "Setup should stop before replacing a running EXE"
            assert installed_version(reg_key) == "0.9.0"
            verify_profile()
        print("Setup refused to replace a locked executable.", flush=True)

        run(new)
        assert installed_version(reg_key) == version
        assert not (program / "app" / "_internal" / "old-runtime.txt").exists()
        assert not (program / "app.old").exists()
        assert not (program / "app.new").exists()
        for link in links:
            verify_shortcut(link, exe)
        verify_profile()
        with subprocess.Popen([str(exe)], cwd=root, env=env) as app:
            try:
                time.sleep(4)
                assert app.poll() is None, "The upgraded desktop app did not stay open"
                assert (profile / "ALC Learn" / "backend-data" / "desktop.log").is_file()
            finally:
                if app.poll() is None:
                    app.terminate()
                app.wait(timeout=15)
        print("Upgrade replaced the runtime, preserved keys and SQLite history byte for byte, and launched.", flush=True)

        uninstaller = root / "Test Uninstaller.exe"
        shutil.copyfile(program / "Uninstall.exe", uninstaller)
        command = f'"{uninstaller}" /S _?={program}'
        subprocess.run(command, executable=str(uninstaller), cwd=root, env=env, check=True, timeout=120)
        assert not exe.exists() and all(not link.exists() for link in links)
        verify_profile()
        print("Uninstall removed the app and shortcuts and preserved the local data.", flush=True)
    finally:
        try:
            winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER, reg_key, winreg.KEY_WOW64_64KEY)
        except FileNotFoundError:
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--version", default="1.0.0")
    parser.add_argument("--compiler", type=Path)
    parser.add_argument("--scratch", type=Path, default=Path(tempfile.gettempdir()))
    args = parser.parse_args()
    scratch = args.scratch.resolve(strict=True)
    compiler = find_compiler(args.compiler)
    with tempfile.TemporaryDirectory(prefix="alc-setup-smoke-", dir=scratch) as path:
        root = Path(path).resolve()
        if root.parent != scratch:
            raise ValueError("Unexpected setup test directory")
        smoke_test(root, compiler, args.bundle.resolve(), args.version)


if __name__ == "__main__":
    main()
