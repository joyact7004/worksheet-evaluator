ALC Learn | Windows setup
=========================

Run Setup under the Windows account that will use ALC Learn. After setup,
open ALC Learn from the desktop or Start menu. Python and the PDF renderer
are included. The local Codex CLI still needs to be installed and signed in
under that account. Check it in PowerShell with "codex login status".

Sign in with your admin account. The desktop connects to
https://worksheet-evaluator-1.onrender.com. Teachers use that address
in a browser.

Updates
-------
Close ALC Learn, let active grading finish, and run the newer setup EXE
under the same Windows account. Setup replaces the application under
%LOCALAPPDATA%\Programs\ALC Learn.

Answer keys, local batch checkpoints, token and timing logs, and reports
stay under %LOCALAPPDATA%\ALC Learn. The installed app uses the same data
folder as the portable Windows release. You can find your local PDFs from
Answer keys > Open answer-key folder. Batch history stored by the backend
is available when you connect to the same backend and center.

Windows Settings can uninstall the program and its shortcuts. The data
folder remains available if you reinstall.
