# ALC Desktop App

Open `launch_desktop.cmd` on Windows. The backend must be running at the URL shown on the login page.

Demo buttons are available when `backend-data/test-accounts.json` exists. Real users sign in using their assigned email and password.

## Admin

- Pick a submission date to see pending copies and unique worksheets.
- Place answer-key PDFs under `answer_keys/Class 6/Science/Chapter 10 - Living Creatures/Worksheet 2 - Animal Life Cycles.pdf`, using the same four-level structure for other worksheets. The runner discovers PDFs when a batch starts. Existing manually mapped worksheet IDs continue to work.
- Start a batch. The app uses the existing local two-worker runner and server-side claims.
- Monitor committed results, pause after active copies finish, resume the selected running batch, and inspect past evaluations.
- Choose Student upload QR to display a code linking students to the upload page. Students select one or two photos, then enter their name and select their class and section. The manager's local runner reads the heading and matches it to a local answer-key PDF after the batch starts. If identification is unclear or multiple PDFs match, the copy is marked failed for Admin review.

## Teacher

- Filter assigned classes and publication status.
- Open an evaluation to compare original worksheet pages and question-level AI scores. Navigate, rotate or zoom the original images as needed.
- In Question marks, edit individual marks beside the original AI marks. The final total updates automatically. In Teacher review, enter final remarks and the reason for your changes.
- In Improve AI evaluation, select an individual question or the entire worksheet and save grading guidance. If question marks were changed, save them first. When the evaluation is approved, future batches for the same class, worksheet and parsed key version automatically receive its guidance. Notes from superseded or pending reviews are excluded. Each batch freezes its guidance at preflight, and the review audit shows the snapshot and grader version used.
- Acknowledge flagged answers and use Approve & Publish to release the report to the student. Audit history shows teacher changes and approvals.

Admins can open **Classes & teachers** to add a class and section, create teacher logins, and select the classes each teacher may review. Teacher passwords must contain at least 12 characters. Teachers can refresh their review queue to see changed assignments.

The desktop status bar shows an activity indicator during background work. When a teacher approves an evaluation, an HTML snapshot containing the approved total, question marks (when available) and student feedback is saved under `backend-data/reports`. Use **Open approved report** in the review screen to view it. Reports contain student information and are local snapshots. An older exported file will not update automatically if a review is later changed. Earlier total-only overrides need a question-level review before an accurate question breakdown is available.

The desktop does not require database or Firebase service-account credentials. It authenticates through the HTTP backend using the login session and receives authorized page URLs.

For a local phone demo, run the backend with `--host 0.0.0.0`, connect the phone and computer to the same network, and permit port 8000 through the computer's firewall if needed. Use an HTTPS backend URL for actual student accounts and deployments.
