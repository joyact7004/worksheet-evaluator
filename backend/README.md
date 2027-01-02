# ALC Worksheet Evaluation API

FastAPI backend for student uploads, manager batches, evaluation commits, teacher overrides and teacher-approved student reports.

## Local setup (PowerShell)

```powershell
python -m venv --system-site-packages .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-backend.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m backend.manage init
.\.venv\Scripts\python.exe -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

The API documentation is available at http://127.0.0.1:8000/docs.

## Provision accounts

Use the CLI to initialize a center, class, and users. Passwords are entered interactively and saved only as hashes.

```powershell
.\.venv\Scripts\python.exe -m backend.manage create-center --id center-1 --name "ALC Center"
.\.venv\Scripts\python.exe -m backend.manage create-class --id class-6 --center center-1 --name "Class 6"
.\.venv\Scripts\python.exe -m backend.manage create-user --id manager-1 --center center-1 --email admin@example.com --name "Manager" --role ADMIN
.\.venv\Scripts\python.exe -m backend.manage create-user --id teacher-1 --center center-1 --email teacher@example.com --name "Teacher" --role TEACHER --class-id class-6
.\.venv\Scripts\python.exe -m backend.manage create-user --id student-1 --center center-1 --email student@example.com --name "Student" --role STUDENT --class-id class-6
```

Admin and teachers are scoped by center. The teacher and student memberships determine classroom access. Authenticated endpoints accept `Authorization: Bearer <access_token>`, issued by `POST /auth/login`.

## PostgreSQL and Firebase Cloud Storage

For an existing Firebase Storage bucket, configure the Google Cloud Storage adapter using a service account that has object read and create access to the bucket and supports signing URLs. Save its private JSON locally outside the repository, then reference the absolute path in `.env`.

```dotenv
STORAGE_BACKEND=gcs
GCS_BUCKET=aveti-a3d1c.firebasestorage.app
GOOGLE_CLOUD_PROJECT=aveti-a3d1c
GOOGLE_APPLICATION_CREDENTIALS=C:/path/to/firebase-service-account.json
OBJECT_PREFIX=alc
```

Student clients upload with the signed URL and returned headers. For GCS, these include the content type and `x-goog-if-generation-match: 0`, which prevents overwriting a previously uploaded object. Browser clients require matching bucket CORS settings. Use `python -m backend.manage check` to verify database access, bucket read access and signed URL generation before switching the API to GCS.

## PostgreSQL and S3 (alternative storage)

Edit the local `.env` after creating or selecting an application PostgreSQL database and user. Configure the AWS SDK standard credential chain with a local profile or an IAM role. Set the bucket, region, and an application-specific prefix. The bucket must remain private.

```dotenv
DATABASE_URL=postgresql://alc_user:YOUR_URL_ENCODED_PASSWORD@DB_HOST:5432/alc
DATABASE_SCHEMA=alc_evaluator
STORAGE_BACKEND=s3
S3_BUCKET=your-existing-bucket
AWS_REGION=ap-south-1
S3_PREFIX=alc
# AWS_PROFILE=your-configured-profile
PUBLIC_BASE_URL=https://your-backend-host
```

Grant the backend S3 role permission to put and get objects under the selected prefix. Student uploads use signed PUT URLs with the returned `Content-Type` and `If-None-Match: *` headers. Browser uploads also need matching bucket CORS configuration. The application never sends AWS credentials or database credentials to clients.

Initialize the selected database before starting the API. `backend/schema.sql` defines the initial schema. PostgreSQL uses the dedicated `DATABASE_SCHEMA` namespace (default `alc_evaluator`) to isolate the backend tables from other applications. Keep it outside any Supabase Data API exposed schemas. The default local mode uses SQLite and filesystem objects so the workflow can be exercised without cloud credentials.

## API flow

1. Student reserves a submission, uploads each page through its signed URL, then completes the submission. Completion checks every page; only then does it become `PENDING`.
2. Admin previews a date and starts an idempotent batch. The backend snapshots pending rows as `QUEUED` and supplies download URLs and renewable item leases.
3. Local runner registers the normalized key once and commits a validated, immutable evaluation against its lease. A missing key or exhausted attempt is recorded through the failure API.
4. A teacher assigned to the class reviews the evaluation, edits final marks/remarks if needed, and approves it. Approval requires acknowledgement of flagged answers.
5. Student report access becomes available only after approval. Editing an approved evaluation returns it to pending review.
6. Saved teacher guidance from approved, current reviews is retrieved during batch preflight for the matching class and parsed key. The API freezes a snapshot per batch/class/key, records its hash and links each committed evaluation to the snapshot and grader version. The grading pass applies these notes within the key's mark allocations and mandatory review flags. A single True/False choice earns zero or its printed maximum. A combined item follows the rubric for its required components.

## Desktop batch adapter and complete demo

The desktop adapter uses a previously created backend batch ID, downloads its authorized worksheet images, resolves each worksheet ID through a local PDF registry, and invokes the existing concurrent local runner. It registers normalized keys, claims and renews item leases, commits each validated result, and reconciles interrupted result uploads from the local checkpoint.

```powershell
.\.venv\Scripts\python.exe api_batch_runner.py --api http://127.0.0.1:8000 --email admin@example.com --batch-id BATCH_ID --registry key-registry.json --output output/api-batch
```

The registry format is `{"worksheets":{"worksheet-id":"D:/path/key.pdf"},"rotations":{"submission-id":[90,0]}}`. Angles are counterclockwise corrections applied after EXIF orientation. Reuse the same batch ID and output directory to resume.

To test the complete workflow with the three supplied sample worksheets, start the backend with the configured database and storage, then run:

```powershell
.\.venv\Scripts\python.exe demo_backend_flow.py --workers 2
```

This creates isolated demo accounts, saves their random passwords in ignored local file `backend-data/test-accounts.json`, uploads the sample pages, creates an admin batch, runs Codex, and exercises teacher approval and student report access using the test accounts. Re-running the same demo resumes its saved batch and does not regrade completed copies. The final report is written to `output/live-backend-demo/demo-report.json`.

Generating report PDF/image artifacts and WhatsApp delivery remain subsequent integration steps.
