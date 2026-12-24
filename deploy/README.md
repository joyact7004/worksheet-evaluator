# ALC backend deployment

The Docker image contains FastAPI and the student upload page. The Windows desktop app and Codex runner connect to the hosted API separately.

## 1. Build and test locally

Install Docker Desktop with the Linux container engine and open it. Run these commands from the repository root in PowerShell.

```powershell
docker --version
docker build --platform linux/amd64 -t worksheet-evaluator .
docker run --rm --name alc-backend-test -p 127.0.0.1:8000:8000 worksheet-evaluator
```

In a separate terminal, check the API and open the mobile page.

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

Visit <http://localhost:8000/upload>. The local container uses a fresh SQLite database and temporary local storage by default. A center must be provisioned before submitting a worksheet to this isolated test instance. Stop the foreground container with Ctrl+C.

## 2. Configure Cloudflare secrets

In the Supabase dashboard, use **Connect → Session pooler** to obtain an IPv4-compatible PostgreSQL URL on port 5432. Fill in the database password and add `sslmode=require` to its query parameters. This points to the existing database and schema. The Cloudflare container reads its Firebase signing credentials from a second secret containing the service-account JSON.

Copy only the Session pooler hostname from the Supabase Connect dialog. Run the following from the repository root, replacing the example hostname with your own. The helper reuses the local database username and password and Firebase signing credentials already configured in `.env`.

```powershell
.\.venv\Scripts\python.exe deploy/prepare_secrets.py aws-0-ap-south-1.pooler.supabase.com
```

The `secrets/` directory is ignored by Git and excluded from the Docker build context. Cloudflare injects the configured secrets into the running container.

## 3. Deploy manually

Enable Workers Paid in the Cloudflare account first. The Wrangler configuration provisions one named container running Python, with Internet access for Supabase and Firebase. The frontend and API share its URL.

```powershell
npx.cmd --yes wrangler@latest login
npx.cmd --yes wrangler@latest deploy --secrets-file secrets/cloudflare.json
```

Use the HTTPS URL printed by Wrangler. Check `/health` (expect `postgresql` and `gcs`), `/upload`, and `/docs`. Enter the HTTPS base URL in the desktop login screen before creating the student upload QR code. Confirm an upload from a phone and run a batch through teacher approval.

## 4. Connect GitHub after the manual deployment

In Cloudflare, open Workers & Pages, select `worksheet-evaluator`, then Settings → Builds. Connect the existing GitHub repository and use `main` as the production branch, the repository root as the build root and `npx --yes wrangler@latest deploy` as the production deployment command. The previously deployed Worker secrets remain available for subsequent deployments. Enable automated backend and runner tests in GitHub before making production deployments automatic.
