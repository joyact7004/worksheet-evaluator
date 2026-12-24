"""Separate bundled resources from writable files on a manager PC."""

import os
from pathlib import Path
import subprocess
import sys
from threading import Lock


RESOURCE_ROOT = Path(__file__).resolve().parent
PACKAGED = bool(getattr(sys, "frozen", False))
DATA_ROOT = (Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "ALC Learn"
             if PACKAGED else RESOURCE_ROOT)
KEY_FOLDER = DATA_ROOT / "answer_keys"
KEY_CACHE = DATA_ROOT / "tmp" / "key-cache"
_DLL_LOCK = Lock()


def packaged_worker():
    return Path(sys.executable).with_name("ALC Grade Worker.exe")


def run_external(command, *, input=None, timeout=None, capture_output=False, check=False, **kwargs):
    if not PACKAGED or sys.platform != "win32":
        return subprocess.run(command, input=input, timeout=timeout, capture_output=capture_output,
                              check=check, **kwargs)

    import ctypes

    if input is not None:
        kwargs["stdin"] = subprocess.PIPE
    if capture_output:
        kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    env = dict(kwargs.get("env") or os.environ)
    env["PATH"] = os.pathsep.join(entry for entry in env.get("PATH", "").split(os.pathsep)
                                  if not Path(entry.strip('"')).is_relative_to(RESOURCE_ROOT))
    kwargs["env"] = env
    flags = kwargs.pop("creationflags", 0) | subprocess.CREATE_NO_WINDOW
    with _DLL_LOCK:
        # External tools use their own DLLs. Restore the bundle lookup immediately
        # after starting them so parallel grading calls can continue independently.
        ctypes.windll.kernel32.SetDllDirectoryW(None)
        try:
            process = subprocess.Popen(command, creationflags=flags, **kwargs)
        finally:
            ctypes.windll.kernel32.SetDllDirectoryW(str(RESOURCE_ROOT))
    with process:
        try:
            stdout, stderr = process.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired as error:
            process.kill()
            error.stdout, error.stderr = process.communicate()
            raise
    result = subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
    if check:
        result.check_returncode()
    return result
