from pathlib import Path


root = Path(SPECPATH).parent
resources = [
    (str(root / "desktop" / "assets"), "desktop/assets"),
    (str(root / "skills" / "key-parser"), "skills/key-parser"),
    (str(root / "skills" / "worksheet-grader"), "skills/worksheet-grader"),
    (str(root / "worksheet_heading.schema.json"), "."),
    # The evaluation audit hashes the grader source shipped in this build.
    (str(root / "grade_worksheet.py"), "."),
]
excludes = ["PyQt5", "PySide2", "PySide6", "tkinter"]

app = Analysis(
    [str(root / "desktop" / "windows_app.py")],
    pathex=[str(root)], datas=resources, excludes=excludes,
)
worker = Analysis(
    [str(root / "desktop" / "windows_worker.py")],
    pathex=[str(root)], excludes=excludes,
)

desktop_exe = EXE(PYZ(app.pure), app.scripts, [], exclude_binaries=True,
                  name="ALC Learn", console=False, upx=False)
worker_exe = EXE(PYZ(worker.pure), worker.scripts, [], exclude_binaries=True,
                 name="ALC Grade Worker", console=True, upx=False)
COLLECT(desktop_exe, worker_exe, app.binaries, worker.binaries, app.datas, worker.datas,
        name="ALC Learn", upx=False)
