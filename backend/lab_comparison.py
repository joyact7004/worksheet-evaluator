"""Cross-model batch reports and version-aware, manual review criteria."""

from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import json

from fastapi import Depends, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field, StrictBool

from . import lab_engine as engine, rubric_metrics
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
]
MODEL_COLORS = {
    m: PALETTE[i % len(PALETTE)]
    for i, m in enumerate([*engine.MODELS, "Local roll OCR"])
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
    return sha256(engine.encoded({k: ctx.get(k) for k in keys}).encode()).hexdigest()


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
        trials.append(
            {
                "id": tr["id"],
                "step": tr["stage"],
                "model": tr["model"],
                "name": engine.MODELS.get(tr["model"], tr["model"]),
                "color": MODEL_COLORS.get(tr["model"], "#455979"),
                "date": tr["created_at"],
                "legacy": saved.get("ratings", {}),
                "units": [],
            }
        )
    lookup = {t["id"]: t for t in trials}
    for r in c.execute(
        """SELECT x.trial_id,x.attempt_id,m.position,l.id AS member_id,s.id AS submission_id,
        p.identity_state,p.detected_roll,a.source_sha,a.input_json,a.usage_json,a.fx,a.elapsed,a.output_json,a.error,a.status
        FROM lab_batch_trials t JOIN lab_batch_results x ON x.trial_id=t.id JOIN lab_attempts a ON a.id=x.attempt_id
        JOIN lab_batch_members m ON m.batch_id=t.batch_id AND m.run_id=x.run_id JOIN lab_runs l ON l.id=m.run_id
        JOIN submissions s ON s.id=l.submission_id LEFT JOIN school_copies p ON p.submission_id=s.id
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
                "cost": rubric_metrics.event_inr({"usage": usage, "fx": r["fx"]}),
                "time": r["elapsed"],
                "reference": {
                    k: ctx[k] for k in ("transcript", "rubric", "guidance") if k in ctx
                },
                "hasPdf": bool(ctx.get("pdf")),
                "pages": len(ctx.get("pages", [])),
                "key": ctx.get("source_label"),
                "signature": signature(tr["step"], ctx),
                "recordedRoll": r["detected_roll"]
                if r["identity_state"] in ("confirmed", "matched")
                else None,
                "answers": {},
            }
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
    for tr in trials:
        inputs = [(u["copies"], u.pop("signature")) for u in tr["units"]]
        tr["group"] = sha256(engine.encoded(inputs).encode()).hexdigest()[:12]
    return {
        "batch": bid,
        "title": batch["title"],
        "steps": {s: v[0] for s, v in STEPS.items()},
        "criteria": criteria(c, bid),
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
        "/* REPORT_SCRIPT */", (HERE / "lab_comparison.js").read_text(encoding="utf-8")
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


class ReviewEdit(BaseModel):
    changes: list[Rating] = Field(max_length=20000)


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
        pdf = engine.read_object(storage, ctx["pdf"])
        if engine.sha(pdf) != ctx["source_sha"]:
            raise HTTPException(409, "Stored PDF differs from the frozen key.")
        return Response(pdf, media_type="application/pdf", headers=NO_STORE)

    @app.put("/lab/api/batches/{bid}/comparison/ratings")
    def save(bid: str, body: ReviewEdit, user=Depends(admin)):
        with database.connect(write=True) as c:
            batch_row(c, bid, user, lock=True)
            apply_ratings(c, bid, body.changes)
        return {"saved": len(body.changes)}

    @app.put("/lab/api/batches/{bid}/comparison/criteria/{stage}")
    def update(bid: str, stage: str, body: CriterionEdit, user=Depends(admin)):
        if stage not in STEPS or stage == "identify":
            raise HTTPException(422, "Identification uses the correct roll number.")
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
