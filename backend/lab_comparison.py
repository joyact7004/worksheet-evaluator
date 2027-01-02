"""Cross-model batch reports and version-aware, manual review criteria."""

from collections import Counter, defaultdict
from colorsys import hls_to_rgb
from hashlib import sha256
from pathlib import Path
import json
import re

from fastapi import Depends, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field, StrictBool, StrictInt

from . import lab_engine as engine, rubric_metrics
from .desktop_pricing import ASTRA, ASTRA_RATES
from .lab_grading_review import TeacherMarkEdit, apply_teacher_marks, teacher_marks
from .lab import NO_STORE
from .lab_batch import batch_row

HERE = Path(__file__).parent
STEPS = {
    "identify": ("Identification", ["Correct roll number"]),
    "transcribe": (
        "Transcription",
        [
            "Answer content matches the page",
            "Answers are mapped to the correct questions",
        ],
    ),
    "rubric": (
        "Rubric generation",
        ["Expected answers match the key", "Marks and partial credit match the key"],
    ),
    "grade": (
        "Grading",
        ["Awarded marks match the rubric", "Feedback and flags are justified"],
    ),
}
PALETTE = [
    "#245ac6",
    "#a84610",
    "#10826b",
    "#8b4aac",
    "#b52f60",
    "#287c98",
    "#715b16",
    "#525d88",
    "#be5500",
    "#6438a0",
]
MODEL_COLORS = {
    m: PALETTE[i % len(PALETTE)]
    for i, m in enumerate([*engine.COMMON_MODELS, "Local roll OCR", *engine.RUBRIC_AND_GRADING_MODELS])
}


def criteria(c, bid):
    labels = {s: list(v[1]) for s, v in STEPS.items()}
    for r in c.execute(
        "SELECT stage,labels_json FROM lab_accuracy_criteria WHERE batch_id=?", (bid,)
    ):
        labels[r["stage"]] = json.loads(r["labels_json"])
    return labels


def signature(stage, ctx):
    keys = {
        "identify": (
            "pages",
            "crop_percent",
            "image_version",
            "catalog",
            "identification_mode",
            "source_sha",
            "prompt_hash",
        ),
        "rubric": ("source_sha", "image_version", "prompt_hash"),
        "transcribe": ("pages", "image_version", "prompt_hash"),
        "grade": ("source_sha", "rubric", "transcript", "guidance", "prompt_hash"),
    }[stage]
    signature_inputs = {k: ctx.get(k) for k in keys}
    if ctx.get("desktop_input_hash"):
        signature_inputs["desktop_input_hash"] = ctx["desktop_input_hash"]
    return sha256(engine.encoded(signature_inputs).encode()).hexdigest()


# Only match a question marker at the start of a line. Decimal numbers in an
# answer are not reliable boundaries. The pinned key also covers omitted answers.
QUESTION_NUMBER = r"\d+(?:[.](?:\d+|[ivxlcdm]+|[a-z])\b|\([a-z0-9]+\))*"
QUESTION_LINE = re.compile(
    rf"^\s*(?:[-*#>|]+\s*)*(?:(?:question|ques|q)\s*[:.]?\s*({QUESTION_NUMBER})(?=[\s.):\]|*–—-]|$)"
    rf"|({QUESTION_NUMBER})(?=\.(?![a-z0-9])|[):\]|]|\s*[–—:-]|\*\*|\s*$|(?<=[a-z)])\s))[.):\]|*\s–—-]*(.*)$",
    re.I,
)


def transcript_questions(output, key_json):
    questions = {}

    def question_id(label):
        label = re.sub(
            r"^(?:question|q)\s*[.:]?\s*(?=\d)", "", str(label).strip(), flags=re.I
        )
        return re.sub(r"\(([a-z0-9]+)\)", r".\1", label.casefold()).rstrip(".")

    for item in json.loads(key_json or "{}").get("items", []):
        q = question_id(item.get("question_id", ""))
        if q:
            questions[q] = ""
    current = None
    for line in (output or "").splitlines():
        match = QUESTION_LINE.match(line)
        if match:
            current = question_id(match[1] or match[2])
            questions.setdefault(current, "")
            line = match[3]
        if current:
            questions[current] += line + "\n"
    return {k: v.strip() for k, v in questions.items()}


def reading_identity(output, subject):
    heading = output.get("heading") or {}
    return (output.get("student_name") or heading.get("student_name"),
            output.get("detected_roll") or heading.get("roll_number"),
            heading.get("subject") or subject)


def report_copy_labels(c, bid, trials):
    readings = defaultdict(dict)
    for t in trials:
        if t["step"] == "identify":
            for u in t["units"]:
                if u["status"] == "done" and u["output"]:
                    readings[u["member"]][u["id"]] = u["output"]
    labels = {}
    for r in c.execute("""SELECT m.position,m.run_id,m.selection,s.subject,p.identity_state,p.detected_roll,
            u.name,d.detected_student_name FROM lab_batch_members m JOIN lab_runs l ON l.id=m.run_id
            JOIN submissions s ON s.id=l.submission_id JOIN users u ON u.id=s.student_id
            LEFT JOIN school_copies p ON p.submission_id=s.id
            LEFT JOIN submission_identity d ON d.submission_id=s.id WHERE m.batch_id=? ORDER BY m.position""", (bid,)):
        outputs = readings[r["run_id"]]
        ref = json.loads(r["selection"]).get("identify")
        name, roll, subject = None, None, r["subject"]
        qualifier = None
        if r["identity_state"] == "confirmed":
            name, roll = r["name"], r["detected_roll"]
        elif ref in outputs:
            name, roll, subject = reading_identity(outputs[ref], subject)
        elif r["identity_state"] == "matched":
            name, roll = r["name"], r["detected_roll"]
        elif r["detected_student_name"] and not r["identity_state"]:
            name = r["detected_student_name"]
        else:
            candidates = {reading_identity(v, subject) for v in outputs.values()
                          if v.get("identity_state") in (None, "candidate", "matched", "confirmed")}
            if len(candidates) == 1:
                name, roll, subject = candidates.pop()
                qualifier = "Unreviewed"
        position = r["position"]
        label = name or f"Worksheet {position}"
        parts = [label, f"Roll {roll}" if roll else None, subject, qualifier]
        if not name and not roll:
            parts[-1] = "Identification pending"
        labels[f"C{position:02d}"] = " · ".join(str(p) for p in parts if p)
    counts = Counter(labels.values())
    return {code: label if counts[label] == 1 else f"{label} · Copy {int(code[1:])}"
            for code, label in labels.items()}


def comparison_data(c, batch):
    bid = batch["id"]
    units = defaultdict(dict)
    trials = []
    for tr in c.execute(
        """SELECT t.id,t.stage,t.model,t.created_at,v.review_json FROM lab_batch_trials t
        LEFT JOIN lab_batch_reviews v ON v.trial_id=t.id WHERE t.batch_id=? ORDER BY t.created_at,t.id""",
        (bid,),
    ):
        saved = json.loads(tr["review_json"] or "{}")
        model = tr["model"]
        color = MODEL_COLORS.get(model)
        if color is None:
            hue = int(sha256(model.encode()).hexdigest()[:6], 16) / 0x1000000
            color = "#" + "".join(
                f"{round(channel * 255):02x}" for channel in hls_to_rgb(hue, 0.38, 0.62)
            )
        trials.append(
            {
                "id": tr["id"],
                "step": tr["stage"],
                "model": tr["model"],
                "name": engine.MODELS.get(tr["model"], tr["model"]),
                "color": color,
                "date": tr["created_at"],
                "legacy": saved.get("ratings", {}),
                "units": [],
            }
        )
    lookup = {t["id"]: t for t in trials}
    for r in c.execute(
        """SELECT x.trial_id,x.attempt_id,m.position,l.id AS member_id,s.id AS submission_id,
        p.identity_state,p.detected_roll,k.key_json,a.source_sha,a.input_json,a.usage_json,a.fx,a.elapsed,a.output_json,a.error,a.status,a.provider
        FROM lab_batch_trials t JOIN lab_batch_results x ON x.trial_id=t.id JOIN lab_attempts a ON a.id=x.attempt_id
        JOIN lab_batch_members m ON m.batch_id=t.batch_id AND m.run_id=x.run_id JOIN lab_runs l ON l.id=m.run_id
        JOIN submissions s ON s.id=l.submission_id LEFT JOIN school_copies p ON p.submission_id=s.id
        LEFT JOIN parsed_keys k ON k.id=p.key_id AND t.stage='transcribe'
        WHERE t.batch_id=? ORDER BY m.position""",
        (bid,),
    ):
        tid, aid = r["trial_id"], r["attempt_id"]
        tr = lookup[tid]
        if aid not in units[tid]:
            ctx = json.loads(r["input_json"])
            usage = json.loads(r["usage_json"] or "null")
            unit = {
                "id": aid,
                "copies": [],
                "member": r["member_id"],
                "status": r["status"],
                "output": json.loads(r["output_json"] or "null"),
                "error": r["error"],
                "cost": rubric_metrics.benchmark_inr({"usage": usage, "fx": r["fx"], "provider": r["provider"]}),
                "time": r["elapsed"],
                "reference": {
                    k: ctx[k] for k in ("transcript", "rubric", "guidance") if k in ctx
                },
                "hasPdf": bool(ctx.get("pdf")),
                "pages": len(ctx.get("pages", [])),
                "key": ctx.get("source_label"),
                "sourceSha": r["source_sha"] if tr["step"] == "rubric" else None,
                "signature": signature(tr["step"], ctx),
                "recordedRoll": r["detected_roll"]
                if r["identity_state"] in ("confirmed", "matched")
                else None,
                "answers": {},
            }
            if r["provider"] == "Desktop Codex":
                tr["costBasis"] = f"Estimated at {usage['price_model']} token rates and ₹{r['fx']:g}/USD. Includes retries."
                if usage["price_model"] == ASTRA:
                    inp, cached, out = ASTRA_RATES
                    tr["costBasis"] = (f"Standard API estimate per 1M tokens: ${inp:g} input, ${cached:.2f} cache read, "
                                       f"${out:g} output. ₹{r['fx']:g}/USD. Includes retries. Short context, excluding cache-write premiums.")
                unit["calls"] = usage["calls"]
                unit["tokens"] = usage["total_tokens"]
            if tr["step"] == "transcribe":
                unit["questions"] = transcript_questions(unit["output"], r["key_json"])
            if tr["step"] in ("transcribe", "rubric"):
                unit["questionReviews"] = {}
            tr["units"].append(unit)
            units[tid][aid] = unit
        units[tid][aid]["copies"].append(f"C{r['position']:02d}")
    for r in c.execute(
        """SELECT v.* FROM lab_accuracy_answers v JOIN lab_batch_trials t ON t.id=v.trial_id
            WHERE t.batch_id=?""",
        (bid,),
    ):
        units[r["trial_id"]][r["attempt_id"]]["answers"][r["criterion"]] = bool(
            r["answer"]
        )
    for row in c.execute(
        """SELECT v.* FROM lab_transcription_reviews v JOIN lab_batch_trials t ON t.id=v.trial_id
                            WHERE t.batch_id=? ORDER BY v.question""",
        (bid,),
    ):
        unit = units[row["trial_id"]][row["attempt_id"]]
        if "questions" in unit:
            unit["questions"].setdefault(row["question"], "")
        unit["questionReviews"][row["question"]] = review_value(row)
    copy_labels = report_copy_labels(c, bid, trials)
    for tr in trials:
        inputs = [(u["copies"], u.pop("signature")) for u in tr["units"]]
        tr["group"] = sha256(engine.encoded(inputs).encode()).hexdigest()[:12]
        for u in tr["units"]:
            u["copyLabel"] = " / ".join(copy_labels[code] for code in u["copies"])
    return {
        "batch": bid,
        "title": batch["title"],
        "steps": {s: v[0] for s, v in STEPS.items()},
        "criteria": criteria(c, bid),
        "copyLabels": copy_labels,
        "teacherMarks": teacher_marks(c, bid),
        "trials": trials,
    }


def html_report(data=None, focus=None, assets=None):
    # Inline JSON may contain arbitrary worksheet or provider text.
    payload = json.dumps(
        {
            "data": data,
            "focus": focus,
            "packaged": bool(data and focus),
            "assets": assets or {},
        },
        ensure_ascii=False,
    ).replace("<", "\\u003c")
    template = (HERE / "lab_comparison.html").read_text(encoding="utf-8")
    return template.replace(
        "/* REPORT_SCRIPT */", (HERE / "lab_responses.js").read_text(encoding="utf-8") + "\n" +
        (HERE / "lab_comparison.js").read_text(encoding="utf-8")
    ).replace("<!-- REPORT_DATA -->", payload)


class CriterionEdit(BaseModel):
    previous: list[str]
    labels: list[str] = Field(min_length=1, max_length=8)


class Rating(BaseModel):
    trial: str
    result: str
    criterion: str = Field(min_length=1, max_length=120)
    previous: StrictBool | None
    value: StrictBool | None


class QuestionReview(BaseModel):
    wrong_words: str = Field(max_length=4000)
    remarks: str = Field(max_length=10000)
    score: StrictInt | None = Field(ge=0, le=5)


class QuestionEdit(BaseModel):
    trial: str
    result: str
    question: str = Field(min_length=1, max_length=120)
    previous: QuestionReview | None
    value: QuestionReview | None


class ReviewEdit(BaseModel):
    changes: list[Rating] = Field(max_length=20000)
    questions: list[QuestionEdit] = Field(default_factory=list, max_length=20000)
    teacher_marks: list[TeacherMarkEdit] = Field(default_factory=list, max_length=20000)


def review_value(row):
    return {name: row[name] for name in ("wrong_words", "remarks", "score")}


def apply_questions(c, bid, edits):
    if not edits:
        return
    # Both stages use the original question-review table. Rubric IDs must come from the saved model output.
    allowed = {
        (r["trial_id"], r["attempt_id"]): (
            {item["question_id"] for item in json.loads(r["rubric_json"])["items"]}
            if r["rubric_json"] else None
        )
        for r in c.execute(
            """SELECT DISTINCT x.trial_id,x.attempt_id,CASE WHEN t.stage='rubric' THEN a.output_json END AS rubric_json
        FROM lab_batch_trials t JOIN lab_batch_results x ON x.trial_id=t.id JOIN lab_attempts a ON a.id=x.attempt_id
        WHERE t.batch_id=? AND ((t.stage='transcribe' AND a.status NOT IN ('queued','running'))
        OR (t.stage='rubric' AND a.status='done' AND a.output_json IS NOT NULL))""",
            (bid,),
        )
    }
    existing = {
        (r["trial_id"], r["attempt_id"], r["question"]): review_value(r)
        for r in c.execute(
            """SELECT v.* FROM lab_transcription_reviews v JOIN lab_batch_trials t ON t.id=v.trial_id WHERE t.batch_id=?""",
            (bid,),
        )
    }
    seen = set()
    for e in edits:
        key = (e.trial, e.result, e.question)
        if (
            key[:2] not in allowed
            or key in seen
            or not e.question.strip()
            or (allowed.get(key[:2]) is None and e.question != e.question.strip())
            or (allowed.get(key[:2]) is not None and e.question not in allowed[key[:2]])
        ):
            raise HTTPException(
                409, "This result or question is unavailable."
            )
        seen.add(key)
        value = e.value.model_dump() if e.value else None
        if (
            value
            and value["score"] is None
            and not (value["wrong_words"] or value["remarks"])
        ):
            value = None
        actual = existing.get(key)
        if actual == value:
            continue
        if actual != (e.previous.model_dump() if e.previous else None):
            raise HTTPException(
                409, "Another review changed this question. Reload before saving."
            )
        if value is None:
            c.execute(
                "DELETE FROM lab_transcription_reviews WHERE trial_id=? AND attempt_id=? AND question=?",
                key,
            )
        else:
            c.execute(
                """INSERT INTO lab_transcription_reviews(trial_id,attempt_id,question,wrong_words,remarks,score)
                VALUES(?,?,?,?,?,?) ON CONFLICT(trial_id,attempt_id,question) DO UPDATE SET
                wrong_words=excluded.wrong_words, remarks=excluded.remarks, score=excluded.score""",
                (*key, value["wrong_words"], value["remarks"], value["score"]),
            )


def apply_ratings(c, bid, changes):
    labels = criteria(c, bid)
    eligible = {
        (r["trial_id"], r["attempt_id"]): (r["stage"], r["status"])
        for r in c.execute(
            """SELECT DISTINCT x.trial_id,x.attempt_id,t.stage,a.status FROM lab_batch_trials t
        JOIN lab_batch_results x ON x.trial_id=t.id JOIN lab_attempts a ON a.id=x.attempt_id WHERE t.batch_id=?""",
            (bid,),
        )
    }
    existing = {
        (r["trial_id"], r["attempt_id"], r["criterion"]): bool(r["answer"])
        for r in c.execute(
            """SELECT v.* FROM lab_accuracy_answers v JOIN lab_batch_trials t ON t.id=v.trial_id WHERE t.batch_id=?""",
            (bid,),
        )
    }
    seen = set()
    for cell in changes:
        key = (cell.trial, cell.result, cell.criterion)
        stage, status = eligible.get(key[:2], (None, None))
        if (
            stage is None
            or cell.criterion not in labels[stage]
            or key in seen
            or status in ("queued", "running")
        ):
            raise HTTPException(
                409, "This result or criterion is unavailable. Reload the comparison."
            )
        seen.add(key)
        actual = existing.get(key)
        if actual == cell.value:
            continue
        if actual != cell.previous:
            raise HTTPException(
                409, "Another review changed this cell. Reload before saving."
            )
        if cell.value is None:
            c.execute(
                "DELETE FROM lab_accuracy_answers WHERE trial_id=? AND attempt_id=? AND criterion=?",
                key,
            )
        else:
            c.execute(
                """INSERT INTO lab_accuracy_answers(trial_id,attempt_id,criterion,answer) VALUES(?,?,?,?)
                ON CONFLICT(trial_id,attempt_id,criterion) DO UPDATE SET answer=excluded.answer""",
                (*key, int(cell.value)),
            )


def install_comparison(app, database, admin, storage):
    @app.get("/lab/comparison", include_in_schema=False)
    def page():
        return HTMLResponse(html_report(), headers=NO_STORE)

    @app.get("/lab/api/batches/{bid}/comparison")
    def data(bid: str, user=Depends(admin)):
        with database.connect() as c:
            return comparison_data(c, batch_row(c, bid, user))

    @app.get("/lab/api/batches/{bid}/comparison/trials/{tid}/results/{aid}/key.pdf")
    def key_pdf(bid: str, tid: str, aid: str, user=Depends(admin)):
        with database.connect() as c:
            batch_row(c, bid, user)
            row = c.execute(
                """SELECT a.input_json FROM lab_batch_results x JOIN lab_batch_trials t ON t.id=x.trial_id
                    JOIN lab_attempts a ON a.id=x.attempt_id WHERE t.batch_id=? AND t.id=? AND a.id=? AND t.stage='rubric'
                    LIMIT 1""",
                (bid, tid, aid),
            ).fetchone()
        if not row:
            raise HTTPException(404, "Key unavailable.")
        ctx = json.loads(row["input_json"])
        if not ctx.get("pdf"):
            raise HTTPException(404, "The source PDF is unavailable.")
        pdf = engine.read_object(storage, ctx["pdf"])
        if engine.sha(pdf) != ctx["source_sha"]:
            raise HTTPException(409, "Stored PDF differs from the frozen key.")
        return Response(pdf, media_type="application/pdf", headers=NO_STORE)

    @app.put("/lab/api/batches/{bid}/comparison/ratings")
    def save(bid: str, body: ReviewEdit, user=Depends(admin)):
        with database.connect(write=True) as c:
            batch_row(c, bid, user, lock=True)
            apply_ratings(c, bid, body.changes)
            apply_questions(c, bid, body.questions)
            apply_teacher_marks(c, bid, body.teacher_marks)
        return {"saved": len(body.changes) + len(body.questions) + len(body.teacher_marks)}

    @app.put("/lab/api/batches/{bid}/comparison/criteria/{stage}")
    def update(bid: str, stage: str, body: CriterionEdit, user=Depends(admin)):
        if stage not in ("rubric", "grade"):
            raise HTTPException(
                422, "Only rubric generation and grading use editable criteria."
            )
        values = [s.strip() for s in body.labels]
        if any(not s or len(s) > 120 for s in values) or len(
            set(s.casefold() for s in values)
        ) != len(values):
            raise HTTPException(422, "Use distinct criteria, each 1 to 120 characters.")
        with database.connect(write=True) as c:
            batch_row(c, bid, user, lock=True)
            if criteria(c, bid)[stage] != body.previous:
                raise HTTPException(
                    409, "The criteria have changed. Reload the comparison."
                )
            c.execute(
                """INSERT INTO lab_accuracy_criteria(batch_id,stage,labels_json) VALUES(?,?,?)
                ON CONFLICT(batch_id,stage) DO UPDATE SET labels_json=excluded.labels_json""",
                (bid, stage, engine.encoded(values)),
            )
        return {"labels": values}
