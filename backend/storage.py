import hashlib
import hmac
import json
import os
from datetime import timedelta
from pathlib import Path
import time
from urllib.parse import quote, urlencode
from uuid import uuid4

from fastapi import HTTPException, Request


class LocalStorage:
    def __init__(self, settings):
        self.settings = settings
        self.root = settings.local_storage_root
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, key):
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise HTTPException(400, "Invalid storage key")
        return path

    def signature(self, method, key, expires, content_type):
        data = f"{method}\n{key}\n{expires}\n{content_type}".encode()
        return hmac.new(self.settings.local_signing_secret.encode(), data, hashlib.sha256).hexdigest()

    def signed_url(self, method, key, content_type=""):
        expires = int(time.time()) + self.settings.signed_url_ttl_seconds
        query = urlencode({
            "expires": expires, "content_type": content_type,
            "signature": self.signature(method, key, expires, content_type),
        })
        return f"{self.settings.public_base_url}/storage/{quote(key, safe='/')}?{query}"

    def verify(self, method, key, expires, content_type, signature):
        expected = self.signature(method, key, expires, content_type)
        if expires < time.time() or not hmac.compare_digest(signature, expected):
            raise HTTPException(403, "Invalid or expired storage URL")

    def upload_url(self, key, content_type):
        return self.signed_url("PUT", key, content_type)

    def upload_headers(self, content_type):
        return {"Content-Type": content_type, "If-None-Match": "*"}

    def download_url(self, key):
        return self.signed_url("GET", key)

    def stat(self, key):
        path = self.path(key)
        if not path.is_file():
            raise FileNotFoundError(key)
        return path.stat().st_size

    async def upload(self, key, request: Request, content_type):
        if request.headers.get("content-type", "").split(";")[0] != content_type:
            raise HTTPException(415, "Content-Type differs from signed upload")
        target = self.path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = target.with_name(f"{target.name}.{uuid4().hex}.tmp")
        size = 0
        try:
            with staging.open("wb") as output:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > self.settings.max_upload_bytes:
                        raise HTTPException(413, "Image exceeds upload limit")
                    output.write(chunk)
            if size == 0:
                raise HTTPException(400, "Empty image")
            try:
                if os.name == "nt":
                    staging.rename(target)
                else:
                    os.link(staging, target)
            except FileExistsError as exc:
                raise HTTPException(409, "This page has already been uploaded") from exc
        finally:
            staging.unlink(missing_ok=True)
        return size


class S3Storage:
    def __init__(self, settings):
        import boto3
        from botocore.config import Config

        self.settings = settings
        self.client = boto3.client("s3", region_name=settings.aws_region,
                                   config=Config(signature_version="s3v4"))

    def upload_url(self, key, content_type):
        return self.client.generate_presigned_url(
            "put_object", Params={"Bucket": self.settings.s3_bucket, "Key": key,
                                  "ContentType": content_type, "IfNoneMatch": "*"},
            ExpiresIn=self.settings.signed_url_ttl_seconds,
        )

    def upload_headers(self, content_type):
        return {"Content-Type": content_type, "If-None-Match": "*"}

    def download_url(self, key):
        return self.client.generate_presigned_url(
            "get_object", Params={"Bucket": self.settings.s3_bucket, "Key": key},
            ExpiresIn=self.settings.signed_url_ttl_seconds,
        )

    def stat(self, key):
        from botocore.exceptions import ClientError
        try:
            return self.client.head_object(Bucket=self.settings.s3_bucket, Key=key)["ContentLength"]
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
                raise FileNotFoundError(key) from exc
            raise


class GCSStorage:
    def __init__(self, settings):
        import google.auth
        from google.auth.credentials import Signing
        from google.cloud import storage

        self.settings = settings
        scopes = ["https://www.googleapis.com/auth/devstorage.read_write"]
        credentials_json = os.getenv("GCS_SERVICE_ACCOUNT_JSON")
        if credentials_json:
            from google.oauth2.service_account import Credentials

            credentials = Credentials.from_service_account_info(json.loads(credentials_json), scopes=scopes)
            detected_project = credentials.project_id
        else:
            credentials, detected_project = google.auth.default(scopes=scopes)
        if not isinstance(credentials, Signing):
            raise ValueError("GCS signed URLs require signing-capable credentials. Configure a service account.")
        self.client = storage.Client(project=settings.gcs_project or detected_project, credentials=credentials)
        self.bucket = self.client.bucket(settings.gcs_bucket)
        self.credentials = credentials

    def upload_headers(self, content_type):
        # Generation 0 allows creation only, preventing overwriting finalized images.
        return {"Content-Type": content_type, "x-goog-if-generation-match": "0"}

    def upload_url(self, key, content_type):
        return self.bucket.blob(key).generate_signed_url(
            version="v4", expiration=timedelta(seconds=self.settings.signed_url_ttl_seconds),
            method="PUT", content_type=content_type,
            headers={"x-goog-if-generation-match": "0"}, credentials=self.credentials,
        )

    def download_url(self, key):
        return self.bucket.blob(key).generate_signed_url(
            version="v4", expiration=timedelta(seconds=self.settings.signed_url_ttl_seconds),
            method="GET", credentials=self.credentials,
        )

    def stat(self, key):
        from google.api_core.exceptions import NotFound
        blob = self.bucket.blob(key)
        try:
            blob.reload()
        except NotFound as exc:
            raise FileNotFoundError(key) from exc
        return blob.size


def storage_for(settings):
    return {"local": LocalStorage, "s3": S3Storage, "gcs": GCSStorage}[settings.storage_backend](settings)
