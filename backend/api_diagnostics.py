"""Persistent diagnostics for unexpected backend failures."""

from datetime import datetime, timezone
from functools import lru_cache
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re


LOG_PATH = Path(__file__).resolve().parent.parent / "backend-data" / "evaluation-api.log"


@lru_cache(maxsize=1)
def _logger():
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("alc.api.diagnostics")
    logger.setLevel(logging.ERROR)
    logger.propagate = False
    handler = RotatingFileHandler(LOG_PATH, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    return logger


def record_api_failure(request, exception, reference):
    detail = re.sub(r"(https?://[^\s?'\"]+)\?[^\s'\"]+", r"\1?[redacted]", str(exception))
    detail = re.sub(r"postgres(?:ql)?://[^\s'\"]+", "[database connection redacted]", detail)
    entry = {"time": datetime.now(timezone.utc).isoformat(), "reference": reference,
             "method": request.method, "path": request.url.path,
             "error_type": type(exception).__name__, "detail": detail[:2000]}
    try:
        _logger().error(json.dumps(entry, ensure_ascii=False))
    except OSError:
        pass
