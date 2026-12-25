# ALC Desktop App

Open `launch_desktop.cmd` on Windows and sign in with your admin email and password. The desktop uses the Render URL defined by `BACKEND_URL` in `desktop/app.py`.

## Admin

- Pick a submission date to see pending copies and unique worksheets.
- Place answer-key PDFs under `answer_keys/Class 6/Science/Chapter 10 - Living Creatures/Worksheet 2 - Animal Life Cycles.pdf`, using the same four-level structure for other worksheets. The runner discovers PDFs when a batch starts. Existing manually mapped worksheet IDs continue to work.
- Start a batch. The app uses the existing local two-worker runner and server-side claims.
- Monitor committed results, pause after active copies finish, resume the selected running batch, and inspect past evaluations.
- Select a failed submission to see its recorded reason. Retrying returns it to its original submission date. Use the pending-date link to locate older copies and start their batch. Historical failures display the current retry state.
- Open **Evaluation log** from the Admin dashboard for persistent local evaluation errors (`backend-data/evaluation.log`). Unexpected backend failures include a reference recorded in `backend-data/evaluation-api.log`.
- Choose Student upload QR to display a code linking students to the upload page. Students scan all worksheet pages, preview them and submit. They should write their name, class and section clearly on the worksheet. The manager's local runner reads these fields and the worksheet heading, assigns the matching configured class, and locates the local answer-key PDF after the batch starts. If the worksheet key is ambiguous, the copy is marked failed for Admin review.
- Select a row in a batch or under **Uploads** and open the worksheet to see its original photos. Evaluated worksheets also show the AI and final marks, question details, and audit history.
- Open **Uploaded worksheets** for the selected date or select a copy in the batch and choose **Edit student details**. Inspect the original images and correct the name or class/section. Copies with an unidentified name or class remain available to the admin and become visible to the assigned teacher when both are resolved. Class corrections saved during grading are applied when the evaluation finishes or fails, preserving the grading context.

## Teachers

Admins manage teacher accounts, classes, and subject assignments under **Classes & teachers**. Leave the password blank when editing a teacher to keep their current password.

Teachers use the [web workspace](https://worksheet-evaluator-1.onrender.com/) to edit marks and feedback, submit grading guidance, and approve and publish reports.

## Rebuild on Windows

Set up the build environment with `requirements-desktop.txt`, PyInstaller 6.22.3, and NSIS. From the repository root, use one of these PowerShell commands:

```powershell
.\.venv\Scripts\python.exe .\deploy\build_windows.py
.\.venv\Scripts\python.exe .\deploy\build_windows.py --setup-version 1.0.1
```

The first command builds the portable EXE folder and ZIP. The second builds the EXE folder and setup EXE in one pass. Increase the setup version for each release. The script prints the generated path. Add `--output-root D:\ALC-builds` to use another drive or `--compiler C:\Path\To\makensis.exe` to specify NSIS.

Close the desktop app before running a newer setup under the same Windows account. The installed and portable builds share `%LOCALAPPDATA%\ALC Learn` for answer keys and local batch history.
