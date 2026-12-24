ALC Learn | Windows x64 test build
==================================

1. On the manager PC, use the Windows account that will run ALC Learn. Open
   PowerShell and run "codex --version" and "codex login status". Sign in with
   "codex login" if needed.
2. Extract the whole ZIP. Open the "ALC Learn" folder and double-click
   "ALC Learn.exe". Keep the grading worker and the _internal folder beside it.
   The build includes Python, Qt and the PDF renderer.
3. Sign in with your ALC admin account. The default backend is
   https://worksheet-evaluator-1.onrender.com. The sign-in screen lets you
   change it.
4. In Answer keys, click Open answer-key folder. Copy the contents of your
   existing answer_keys folder there, preserving its class, subject, chapter
   and worksheet names. The expected layout is:

   answer_keys\Class 6\Science\Chapter 10 - Living Creatures\Worksheet 2 - Animal Life Cycles.pdf

   If a worksheet was mapped manually on the old PC, add the same worksheet ID
   and select its PDF again on the new PC.
5. Upload a worksheet, choose its date, click Start batch, and choose a Codex
   model. Select the worksheet and open Run details to see each step, its
   elapsed time, and reported tokens. Then verify the teacher review queue.

Local data lives under %LOCALAPPDATA%\ALC Learn. The batch history on the
backend and the detail logs on this PC have separate storage. Use the
Evaluation log button for failures. The desktop start-up log is under
%LOCALAPPDATA%\ALC Learn\backend-data\desktop.log.

This is an unsigned test build. Third-party license texts shipped with the
bundled dependencies are in the Third-party notices folder.

Build from the repo root on Windows x64 with:
  .\.venv\Scripts\python.exe -m pip install pyinstaller==6.22.3
  .\.venv\Scripts\python.exe deploy\build_windows.py
