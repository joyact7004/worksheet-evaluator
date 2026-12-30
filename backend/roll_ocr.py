"""English header recognition and public diagnostics for school roll identification."""
import csv
from io import StringIO
import logging
import math
import re
import subprocess
from typing import NamedTuple


TIMEOUT_SECONDS = 18


class Issue(NamedTuple):
    message: str
    action: str
    status: int


REVIEW = "Open Roll review and confirm the student from the first-page header."
ISSUES = {
    "OCR_TIMEOUT": Issue(f"Tesseract exceeded its {TIMEOUT_SECONDS}-second limit.", "Retry local OCR or confirm the roll manually.", 504),
    "OCR_ENGINE_MISSING": Issue("The server could not find the Tesseract executable.", "Check that tesseract-ocr is installed and on the service PATH, then retry.", 503),
    "OCR_PERMISSION_DENIED": Issue("The server was denied permission to start Tesseract.", "Check executable permissions for the service user, then retry.", 503),
    "OCR_ENGINE_START_FAILED": Issue("The server could not start Tesseract.", "Check the service runtime and available resources, then retry.", 503),
    "OCR_ENGLISH_DATA_MISSING": Issue("Tesseract could not load its English language data.", "Check tesseract-ocr-eng and the service's tessdata path, then retry.", 503),
    "OCR_ENGINE_EXIT": Issue("Tesseract exited with an error while reading the header.", "Check the OCR exit code in the server logs, then retry or confirm manually.", 500),
    "OCR_INVALID_OUTPUT": Issue("Tesseract returned an unreadable word-confidence table.", "Check the server's Tesseract TSV configuration, then retry.", 500),
    "HEADER_FETCH_FAILED": Issue("The server could not retrieve the first worksheet page.", "Check access to the stored page, then retry local OCR.", 502),
    "HEADER_IMAGE_INVALID": Issue("The first page could not be decoded into a supported header image.", "Check the original upload and use a readable first-page image.", 422),
    "ROLL_NOT_FOUND": Issue("OCR finished without finding a labelled roll number.", REVIEW, 200),
    "ROLL_AMBIGUOUS": Issue("OCR found multiple or split roll numbers.", REVIEW, 200),
    "ROLL_LOW_CONFIDENCE": Issue("OCR found a possible roll with a confidence score below 85 out of 100.", REVIEW, 200),
    "ROLL_NOT_IN_ROSTER": Issue("The roll does not match this section's roster.", "Check the detected roll and the student's section in Roll review.", 200),
    "OCR_LEGACY_FAILURE": Issue("The earlier attempt did not record why local OCR failed.", "Retry local OCR to get a current diagnosis, or confirm the roll manually.", 503),
    "ROLL_REVIEW": Issue("The saved roll needs review.", REVIEW, 200),
}

LEGACY_REASONS = {
    "Local OCR unavailable. Inspect the first-page crop.": "OCR_LEGACY_FAILURE",
    "The header image could not be read.": "OCR_LEGACY_FAILURE",
    "The roll does not match this section's roster.": "ROLL_NOT_IN_ROSTER",
    "Multiple or split roll digits. Inspect the crop.": "ROLL_AMBIGUOUS",
}


def identity_result(row):
    """Read both current diagnostics and reviews saved before diagnostics existed."""
    state = row["identity_state"]
    reason = row["reason"]
    error = None
    attempt = row["ocr_attempt_id"]
    if state == "review":
        code = row["ocr_code"] or LEGACY_REASONS.get(reason, "ROLL_REVIEW")
        issue = ISSUES[code]
        message = reason if code == "ROLL_REVIEW" and reason else issue.message
        reason = message
        error = {"code": code, "message": message, "action": issue.action, "retryable": issue.status >= 500}
    return {"identity_state": state, "detected_roll": row["detected_roll"], "reason": reason,
            "ocr_error": error, "ocr_attempt_id": attempt,
            "retry_token": (attempt or "legacy") if error and error["retryable"] else None}


def read_roll(crop):
    try:
        result = subprocess.run(["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "6", "tsv"],
                                input=crop, capture_output=True, timeout=TIMEOUT_SECONDS, check=True)
    except subprocess.TimeoutExpired:
        return None, "OCR_TIMEOUT"
    except FileNotFoundError:
        return None, "OCR_ENGINE_MISSING"
    except PermissionError:
        return None, "OCR_PERMISSION_DENIED"
    except OSError:
        return None, "OCR_ENGINE_START_FAILED"
    except subprocess.CalledProcessError as exc:
        # stderr can contain worksheet text and paths. Only log the numeric exit code.
        logging.getLogger(__name__).warning("Tesseract exited with code %s", exc.returncode)
        stderr = (exc.stderr or b"").lower()
        if b"eng.traineddata" in stderr or b"failed loading language 'eng'" in stderr:
            return None, "OCR_ENGLISH_DATA_MISSING"
        return None, "OCR_ENGINE_EXIT"
    try:
        return parse_roll_tsv(result.stdout)
    except (ValueError, KeyError, TypeError, csv.Error):
        return None, "OCR_INVALID_OUTPUT"


def parse_roll_tsv(output):
    reader = csv.DictReader(StringIO(output.decode("utf-8")), delimiter="\t")
    required = {"level", "block_num", "par_num", "line_num", "conf", "text"}
    if not required.issubset(reader.fieldnames or ()):
        return None, "OCR_INVALID_OUTPUT"
    lines = {}
    for word in reader:
        if word["level"] != "5":
            continue
        if word["text"] is None:
            return None, "OCR_INVALID_OUTPUT"
        if word["text"].strip():
            conf = float(word["conf"])
            if not math.isfinite(conf) or not -1 <= conf <= 100:
                return None, "OCR_INVALID_OUTPUT"
            line = tuple(word[k] for k in ("block_num", "par_num", "line_num"))
            lines.setdefault(line, []).append((word["text"], conf))
    hits = []
    for words in lines.values():
        text = " ".join(w for w, _ in words)
        pattern = r"\broll\s*(?:number|no\.?)?\s*[:#.=\-]?\s*([A-Z0-9]{1,12})(?=\s|$)"
        for match in re.finditer(pattern, text, re.I):
            if not re.search(r"[0-9]", match[1]):
                continue
            if re.match(r"^\s*[/,\-]?\s*(?:[A-Za-z]*[0-9]|[A-Za-z](?:\s|$))", text[match.end():]):
                return None, "ROLL_AMBIGUOUS"
            start = 0
            confidence = []
            for word, conf in words:
                end = start + len(word)
                if start < match.end() and end > match.start():
                    confidence.append(conf)
                start = end + 1
            hits.append((match[1].upper(), min(confidence)))
    if not hits:
        return None, "ROLL_NOT_FOUND"
    if len(hits) > 1:
        return None, "ROLL_AMBIGUOUS"
    if hits[0][1] < 85:
        return None, "ROLL_LOW_CONFIDENCE"
    return hits[0][0], ""
