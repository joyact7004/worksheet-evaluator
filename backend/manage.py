"""Initialize the database and provision MVP user accounts."""

import argparse
from getpass import getpass
from zoneinfo import ZoneInfo

from .config import Settings
from .db import Database
from .security import hash_password


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    sub.add_parser("check")
    center = sub.add_parser("create-center")
    center.add_argument("--id", required=True)
    center.add_argument("--name", required=True)
    center.add_argument("--timezone")
    classroom = sub.add_parser("create-class")
    classroom.add_argument("--id", required=True)
    classroom.add_argument("--center", required=True)
    classroom.add_argument("--name", required=True)
    user = sub.add_parser("create-user")
    user.add_argument("--id", required=True)
    user.add_argument("--center", required=True)
    user.add_argument("--name", required=True)
    user.add_argument("--email", required=True)
    user.add_argument("--role", choices=["ADMIN", "TEACHER", "STUDENT"], required=True)
    user.add_argument("--class-id", action="append", default=[])
    args = parser.parse_args()
    settings = Settings.from_environment()
    database = Database(settings.database_url, settings.database_schema)
    if args.command == "check":
        with database.connect() as conn:
            conn.execute("SELECT 1")
        print("Database connection OK.")
        if settings.storage_backend == "s3":
            from .storage import S3Storage
            storage = S3Storage(settings)
            storage.client.head_bucket(Bucket=settings.s3_bucket)
            print("S3 bucket connection OK.")
        elif settings.storage_backend == "gcs":
            from .storage import GCSStorage
            storage = GCSStorage(settings)
            next(iter(storage.client.list_blobs(storage.bucket, max_results=1)), None)
            storage.upload_url(f"{settings.object_prefix}/connectivity-check", "image/jpeg")
            print("GCS bucket read access and signed URL generation OK.")
        else:
            print("Local storage mode.")
        return
    database.initialize()
    if args.command == "init":
        print("Database schema initialized.")
        return
    if args.command == "create-user":
        password = getpass("Password (minimum 12 characters): ")
        if len(password) < 12:
            parser.error("Password must contain at least 12 characters.")
        if password != getpass("Repeat password: "):
            parser.error("Passwords do not match.")
    with database.connect(write=True) as conn:
        if args.command == "create-center":
            timezone = args.timezone or settings.center_timezone
            ZoneInfo(timezone)
            conn.execute("INSERT INTO centers(id,name,timezone) VALUES(?,?,?)", (args.id, args.name, timezone))
        elif args.command == "create-class":
            conn.execute("INSERT INTO classes(id,center_id,name) VALUES(?,?,?)", (args.id, args.center, args.name))
        else:
            for class_id in args.class_id:
                if conn.execute("SELECT id FROM classes WHERE id=? AND center_id=?", (class_id, args.center)).fetchone() is None:
                    parser.error(f"Class {class_id} does not belong to center {args.center}")
            conn.execute("INSERT INTO users(id,center_id,email,name,password_hash,role) VALUES(?,?,?,?,?,?)",
                         (args.id, args.center, args.email.strip().lower(), args.name, hash_password(password), args.role))
            for class_id in args.class_id:
                conn.execute("INSERT INTO class_memberships(class_id,user_id) VALUES(?,?)", (class_id, args.id))
    print(f"Created {args.command.removeprefix('create-')}: {args.id}")


if __name__ == "__main__":
    main()
