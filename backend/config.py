from dataclasses import dataclass
import os
from pathlib import Path
import secrets
from zoneinfo import ZoneInfo

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    database_url: str
    database_schema: str
    storage_backend: str
    local_storage_root: Path
    s3_bucket: str
    aws_region: str
    gcs_bucket: str
    gcs_project: str
    object_prefix: str
    public_base_url: str
    center_timezone: str
    session_ttl_hours: int
    signed_url_ttl_seconds: int
    item_lease_seconds: int
    max_upload_bytes: int
    local_signing_secret: str

    @classmethod
    def from_environment(cls):
        load_dotenv(ROOT / ".env")
        settings = cls(
            database_url=os.getenv("DATABASE_URL", "sqlite:///backend-data/alc.sqlite3"),
            database_schema=os.getenv("DATABASE_SCHEMA", "alc_evaluator"),
            storage_backend=os.getenv("STORAGE_BACKEND", "local").lower(),
            local_storage_root=(ROOT / os.getenv("LOCAL_STORAGE_ROOT", "backend-data/objects")).resolve(),
            s3_bucket=os.getenv("S3_BUCKET", ""),
            aws_region=os.getenv("AWS_REGION", "ap-south-1"),
            gcs_bucket=os.getenv("GCS_BUCKET", "").removeprefix("gs://").strip("/"),
            gcs_project=os.getenv("GOOGLE_CLOUD_PROJECT", ""),
            object_prefix=os.getenv("OBJECT_PREFIX", os.getenv("S3_PREFIX", "alc")).strip("/"),
            public_base_url=os.getenv("PUBLIC_BASE_URL", "http://127.0.0.1:8000").rstrip("/"),
            center_timezone=os.getenv("CENTER_TIMEZONE", "Asia/Kolkata"),
            session_ttl_hours=int(os.getenv("SESSION_TTL_HOURS", "24")),
            signed_url_ttl_seconds=int(os.getenv("SIGNED_URL_TTL_SECONDS", "900")),
            item_lease_seconds=int(os.getenv("ITEM_LEASE_SECONDS", "900")),
            max_upload_bytes=int(os.getenv("MAX_UPLOAD_BYTES", "15728640")),
            local_signing_secret=os.getenv("LOCAL_STORAGE_SIGNING_SECRET") or secrets.token_urlsafe(48),
        )
        ZoneInfo(settings.center_timezone)
        if settings.storage_backend not in ("local", "s3", "gcs"):
            raise ValueError("STORAGE_BACKEND must be local, s3 or gcs.")
        if settings.storage_backend == "s3" and not settings.s3_bucket:
            raise ValueError("S3_BUCKET is required for S3 storage.")
        if settings.storage_backend == "gcs" and not settings.gcs_bucket:
            raise ValueError("GCS_BUCKET is required for Google Cloud Storage.")
        if min(settings.session_ttl_hours, settings.signed_url_ttl_seconds,
               settings.item_lease_seconds, settings.max_upload_bytes) <= 0:
            raise ValueError("Timeouts and upload limits must be positive.")
        return settings
