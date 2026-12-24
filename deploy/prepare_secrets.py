"""Prepare Cloudflare secrets using the existing local backend credentials."""
import argparse
import json
from pathlib import Path
import re
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

from dotenv import dotenv_values


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pooler_host", help="Supabase Session pooler hostname from Connect")
    args = parser.parse_args()
    host = args.pooler_host.strip().lower()
    if not re.fullmatch(r"aws-[a-z0-9-]+\.pooler\.supabase\.com", host):
        parser.error("Enter the hostname of the Supabase Session pooler, without a username or password.")

    settings = dotenv_values(ROOT / ".env")
    database = urlsplit(settings.get("DATABASE_URL") or "")
    project = re.fullmatch(r"db\.([a-z0-9]+)\.supabase\.co", database.hostname or "")
    if not project or not database.username or not database.password:
        parser.error("The local .env needs the existing Supabase direct database URL.")

    username = quote(f"{unquote(database.username)}.{project[1]}", safe="")
    password = quote(unquote(database.password), safe="")
    query = dict(parse_qsl(database.query))
    query.update(sslmode="require", connect_timeout="10")
    pooled_url = urlunsplit(("postgresql", f"{username}:{password}@{host}:5432",
                              database.path or "/postgres", urlencode(query), ""))

    credential_path = ROOT / (settings.get("GOOGLE_APPLICATION_CREDENTIALS") or "")
    if not credential_path.is_file():
        parser.error("The Firebase service-account JSON configured in .env was not found.")
    firebase = json.loads(credential_path.read_text(encoding="utf-8-sig"))
    if firebase.get("type") != "service_account" or not firebase.get("private_key"):
        parser.error("The Firebase JSON needs to contain service-account signing credentials.")
    if firebase.get("project_id") != settings.get("GOOGLE_CLOUD_PROJECT"):
        parser.error("The Firebase credentials do not match the configured Google Cloud project.")

    destination = ROOT / "secrets" / "cloudflare.json"
    destination.parent.mkdir(exist_ok=True)
    secrets = {"DATABASE_URL": pooled_url, "GCS_SERVICE_ACCOUNT_JSON": json.dumps(firebase, separators=(",", ":"))}
    destination.write_text(json.dumps(secrets, indent=2), encoding="utf-8")
    print("Created secrets/cloudflare.json with the two required Cloudflare secrets.")


if __name__ == "__main__":
    main()
