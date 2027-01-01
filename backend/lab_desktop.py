"""Import recorded desktop measurements as read-only model runs in an admin's Lab batch."""

import json
from datetime import timezone
from hashlib import sha256
from typing import Literal
from uuid import uuid4

from fastapi import Depends, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator

from .lab import pages_for
from .lab_batch import batch_row, members
from .lab_engine import encoded
from .models import Evaluation, ParsedKey
from .desktop_pricing import ASTRA, REFERENCE, REFERENCE_RATES, astra_usage, meter_estimate


class Metrics(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    calls: int = Field(ge=0)
    observed: int = Field(ge=0)
    seconds: float | None = Field(ge=0)
    input_tokens: int | None = Field(ge=0)
    cached_tokens: int | None = Field(ge=0)
    output_tokens: int | None = Field(ge=0)
    estimated_usd: float | None = Field(ge=0)
    price_model: str = Field(pattern=r"^[a-zA-Z0-9._-]{1,100}$")
    fx: float = Field(gt=0)

    def usage(self):
        return {"prompt_tokens": self.input_tokens, "cached_tokens": self.cached_tokens,
                "completion_tokens": self.output_tokens, "total_tokens": self.input_tokens + self.output_tokens
                if self.input_tokens is not None and self.output_tokens is not None else None,
                "estimated_usd": self.estimated_usd, "price_model": self.price_model,
                "calls": self.calls, "observed": self.observed}


class Unit(BaseModel):
    copies: list[str] = Field(min_length=1, max_length=50)
    source_sha: str = Field(pattern=r"^[a-f0-9]{64}$")
    input_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    version_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{8,64}$")
    output: str | Evaluation | ParsedKey
    transcript: str | None = None
    rubric: ParsedKey | None = None
    guidance: list | None = None
    metrics: Metrics


class Pack(BaseModel):
    version: Literal[1]
    source: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    model: str = Field(pattern=r"^[a-zA-Z0-9._-]{1,100}$")
    started: AwareDatetime
    trials: dict[Literal["transcribe", "grade", "rubric"], list[Unit]] = Field(min_length=1)

    @model_validator(mode="after")
    def check_units(self):
        for stage, entries in self.trials.items():
            if not 1 <= len(entries) <= 50:
                raise ValueError("Each step needs one to fifty results.")
            for u in entries:
                if stage != "rubric" and len(u.copies) != 1:
                    raise ValueError("Transcription and grading need one result per copy.")
                if stage == "transcribe" and (not isinstance(u.output, str) or not u.output.strip()):
                    raise ValueError("Expected a saved blind transcript.")
                if stage == "grade":
                    if not isinstance(u.output, Evaluation) or not u.transcript or not u.rubric:
                        raise ValueError("Grading requires the final marks, transcript and grading key.")
                    u.output.validate_against(u.rubric)
                if stage == "rubric" and (not isinstance(u.output, ParsedKey) or not u.metrics.calls):
                    raise ValueError("A rubric benchmark needs a freshly generated rubric.")
        return self


def import_pack(c, batch, pack):
    by_sid = {m["submission_id"]: m for m in members(c, batch["id"])}
    created = pack.started.astimezone(timezone.utc).isoformat()
    result = {}
    for stage, entries in pack.trials.items():
        ids = [sid for unit in entries for sid in unit.copies]
        if len(ids) != len(by_sid) or set(ids) != by_sid.keys():
            raise HTTPException(409, "The submission IDs differ. Select the Lab batch containing exactly these desktop worksheets.")
        if stage == "rubric" and len({u.source_sha for u in entries}) != len(entries):
            raise HTTPException(422, "Each distinct answer key needs one rubric result.")
        model = "Desktop Codex · " + pack.model + " (est.)"
        request_id = f"desktop:{pack.source}:{stage}"
        evidence = [u.model_dump(mode="json") for u in entries]
        def digest(rows):
            return sha256(encoded([model, created, rows]).encode()).hexdigest()
        original_hash = digest(evidence)
        fingerprint = original_hash
        if pack.model == ASTRA:
            # Prices are derived. A corrected rate card must preserve results and manual reviews.
            fingerprint = digest([{**e, "metrics": {k:v for k,v in e["metrics"].items()
                                                     if k not in ("price_model", "estimated_usd")}} for e in evidence])
        old = c.execute("SELECT id FROM lab_batch_trials WHERE batch_id=? AND request_id=?",
                        (batch["id"], request_id)).fetchone()
        if old:
            saved = c.execute("""SELECT a.input_json FROM lab_attempts a JOIN lab_batch_results x ON x.attempt_id=a.id
                                  WHERE x.trial_id=? LIMIT 1""", (old["id"],)).fetchone()
            accepted = {original_hash, fingerprint}
            if pack.model == ASTRA:
                # Runs imported before repricing hashed the complete fallback estimate.
                accepted.add(digest([{**e, "metrics": {**e["metrics"], "price_model": REFERENCE,
                                      "estimated_usd": meter_estimate(u.metrics.usage(), REFERENCE_RATES)}}
                                     for e, u in zip(evidence, entries)]))
            if json.loads(saved["input_json"]).get("import_hash") not in accepted:
                raise HTTPException(409, "A different result already uses this desktop run ID.")
            result[stage] = old["id"]
            continue
        tid = uuid4().hex
        c.execute("INSERT INTO lab_batch_trials(id,batch_id,request_id,stage,model,revision,created_at) VALUES(?,?,?,?,?,?,?)",
                  (tid, batch["id"], request_id, stage, model, batch["revision"], created))
        for u in entries:
            member = by_sid[u.copies[0]]
            ctx = {"source_sha": u.source_sha, "import_hash": fingerprint,
                   "prompt_hash": "desktop:" + (u.version_hash or "unrecorded"), "desktop_input_hash": u.input_hash}
            if stage == "transcribe":
                ctx.update(pages=pages_for(c, member), image_version="desktop-oriented-png-3000")
            if stage == "grade":
                ctx.update(transcript=u.transcript, rubric=u.rubric.model_dump(), guidance=u.guidance)
            if stage == "rubric":
                if any(json.loads(by_sid[s]["selection"]).get("source") != u.source_sha for s in u.copies):
                    raise HTTPException(409, "A desktop PDF differs from the key selected for this copy.")
                file = c.execute("SELECT object_key FROM lab_sources WHERE center_id=? AND sha=?",
                                 (batch["center_id"], u.source_sha)).fetchone()
                if file:
                    ctx["pdf"] = file["object_key"]
                ctx.update(source_label=u.output.worksheet_title, image_version="desktop-poppler-150dpi")
            output = u.output if isinstance(u.output, str) else u.output.model_dump()
            aid = uuid4().hex
            c.execute("""INSERT INTO lab_attempts(id,run_id,request_id,stage,model,source_sha,input_json,status,
                       created_at,elapsed,fx,provider,usage_json,output_json) VALUES(?,?,?,?,?,?,?,'done',?,?,?,?,?,?)""",
                      (aid, member["id"], tid, stage, model, u.source_sha, encoded(ctx), created, u.metrics.seconds,
                       u.metrics.fx, "Desktop Codex", encoded(astra_usage(u.metrics.usage()) if pack.model == ASTRA
                                                            else u.metrics.usage()), encoded(output)))
            for sid in u.copies:
                c.execute("INSERT INTO lab_batch_results(trial_id,run_id,attempt_id) VALUES(?,?,?)", (tid, by_sid[sid]["id"], aid))
        result[stage] = tid
    return result


def install_desktop_import(app, database, admin):
    @app.post("/lab/api/batches/{bid}/desktop-import")
    async def upload(bid: str, request: Request, user=Depends(admin)):
        from starlette.concurrency import run_in_threadpool

        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 12_000_000:
                raise HTTPException(413, "The desktop benchmark exceeds 12 MB.")
            raw.extend(chunk)
        def save():
            try:
                pack = Pack.model_validate_json(bytes(raw))
            except ValidationError:
                raise HTTPException(422, "Choose a valid lab-benchmark.json exported by the desktop runner.")
            with database.connect(write=True) as c:
                return import_pack(c, batch_row(c, bid, user, lock=True), pack)
        return await run_in_threadpool(save)
