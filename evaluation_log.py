"""Persistent local diagnostics for the worksheet evaluation workflow."""

from datetime import datetime, timezone
from functools import lru_cache
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re


LOG_PATH = Path(__file__).resolve().parent / "backend-data" / "evaluation.log"


def safe_detail(value):
    text = str(value)
    # Signed storage URL query parameters and embedded connection credentials are private.
    text = re.sub(r"(https?://[^\s?'\"]+)\?[^\s'\"]+", r"\1?[redacted]", text)
    text = re.sub(r"postgres(?:ql)?://[^\s'\"]+", "[database connection redacted]", text)
    return text[:2000]


@lru_cache(maxsize=1)
def _logger():
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("alc.evaluation")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = RotatingFileHandler(LOG_PATH, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    return logger


def record_evaluation_event(event, *, batch_id=None, submission_id=None, detail=None, **fields):
    entry = {"time": datetime.now(timezone.utc).isoformat(), "event": event}
    if batch_id:
        entry["batch_id"] = batch_id
    if submission_id:
        entry["submission_id"] = submission_id
    if detail is not None:
        entry["detail"] = safe_detail(detail)
    entry.update(fields)
    try:
        _logger().info(json.dumps(entry, ensure_ascii=False))
    except OSError:
        # A local logging problem must not interrupt evaluation or a backend commit.
        pass
