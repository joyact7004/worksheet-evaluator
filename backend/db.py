from contextlib import contextmanager
from pathlib import Path
import re
import sqlite3

from .config import ROOT


class Connection:
    def __init__(self, raw, postgres):
        self.raw = raw
        self.postgres = postgres

    def execute(self, sql, params=()):
        return self.raw.execute(sql.replace("?", "%s") if self.postgres else sql, params)

    def lock_row(self, sql, params=()):
        return self.execute(sql + (" FOR UPDATE" if self.postgres else ""), params)


class Database:
    def __init__(self, url, schema="alc_evaluator"):
        self.url = url
        self.postgres = url.startswith(("postgresql://", "postgres://"))
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", schema):
            raise ValueError("DATABASE_SCHEMA must be a valid PostgreSQL identifier.")
        self.schema = schema
        if not self.postgres:
            if not url.startswith("sqlite:///"):
                raise ValueError("DATABASE_URL must be PostgreSQL or sqlite:///path.")
            self.path = (ROOT / url[len("sqlite:///"):]).resolve()

    @contextmanager
    def connect(self, *, write=False):
        if self.postgres:
            import psycopg
            from psycopg import sql
            from psycopg.rows import dict_row
            raw = psycopg.connect(self.url, row_factory=dict_row)
            raw.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(self.schema)))
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            raw = sqlite3.connect(self.path, timeout=20)
            raw.row_factory = sqlite3.Row
            raw.execute("PRAGMA foreign_keys=ON")
            raw.execute("PRAGMA journal_mode=WAL")
            if write:
                raw.execute("BEGIN IMMEDIATE")
        try:
            yield Connection(raw, self.postgres)
            raw.commit()
        except BaseException:
            raw.rollback()
            raise
        finally:
            raw.close()

    def initialize(self):
        # Schema is deliberately portable to SQLite and PostgreSQL.
        script = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
        with self.connect(write=True) as conn:
            if self.postgres:
                from psycopg import sql
                conn.raw.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(self.schema)))
            for statement in script.split(";"):
                if statement.strip():
                    conn.execute(statement)
            from .desktop_pricing import refresh_astra_estimates
            refresh_astra_estimates(conn)
