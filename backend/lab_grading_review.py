"""Teacher reference marks shared by graders of the same batch copy and question scale."""

import json
from fastapi import HTTPException
from pydantic import BaseModel, Field, FiniteFloat, model_validator


class TeacherMarkEdit(BaseModel):
    member: str = Field(min_length=1, max_length=120)
    question: str = Field(min_length=1, max_length=500)
    maximum: FiniteFloat = Field(gt=0, strict=True)
    previous: FiniteFloat | None = Field(strict=True)
    value: FiniteFloat | None = Field(strict=True)

    @model_validator(mode="after")
    def within_maximum(self):
        if any(v is not None and not 0 <= v <= self.maximum for v in (self.previous, self.value)):
            raise ValueError("Teacher marks must be between zero and the question maximum.")
        return self


def teacher_marks(c, bid):
    return [dict(r) for r in c.execute(
        "SELECT run_id AS member,question,maximum,mark FROM lab_teacher_marks WHERE batch_id=? ORDER BY run_id,question,maximum", (bid,))]


def grade_outputs(c, bid):
    return c.execute("""SELECT t.id AS trial,x.run_id AS member,a.output_json FROM lab_batch_trials t
        JOIN lab_batch_results x ON x.trial_id=t.id JOIN lab_attempts a ON a.id=x.attempt_id
        WHERE t.batch_id=? AND t.stage='grade' AND a.status='done'""", (bid,))


def mark_index(rows):
    return {(r["member"], r["question"], r["maximum"]): r["mark"] for r in rows}


def differences(member, items, marks):
    for q in items:
        teacher = marks.get((member, q["question_id"], q["max_marks"]))
        if teacher is not None:
            yield abs(q["awarded_marks"] - teacher), q["max_marks"]


def grade_summaries(c, bid):
    marks = mark_index(teacher_marks(c, bid))
    totals = {}
    if marks:
        for r in grade_outputs(c, bid):
            total = totals.setdefault(r["trial"], {"reviewed":0, "error":0, "maximum":0})
            for error, maximum in differences(r["member"], json.loads(r["output_json"])["items"], marks):
                total["reviewed"] += 1
                total["error"] += error
                total["maximum"] += maximum
    return totals


def apply_teacher_marks(c, bid, edits):
    if not edits:
        return
    requested = {e.member for e in edits}
    allowed = {(r["member"],q["question_id"],q["max_marks"]) for r in grade_outputs(c,bid)
               if r["member"] in requested for q in json.loads(r["output_json"])["items"]}
    existing = mark_index(teacher_marks(c,bid))
    seen = set()
    for e in edits:
        key = (e.member,e.question,e.maximum)
        if key not in allowed or key in seen:
            raise HTTPException(409,"This copy, question or mark scale is unavailable in this batch.")
        seen.add(key)
        current = existing.get(key)
        if current == e.value:
            continue
        if current != e.previous:
            raise HTTPException(409,"Another reviewer changed this teacher mark. Refresh the comparison before saving.")
        if e.value is None:
            c.execute("DELETE FROM lab_teacher_marks WHERE batch_id=? AND run_id=? AND question=? AND maximum=?",
                      (bid,*key))
        else:
            c.execute("""INSERT INTO lab_teacher_marks(batch_id,run_id,question,maximum,mark) VALUES(?,?,?,?,?)
                      ON CONFLICT(batch_id,run_id,question,maximum) DO UPDATE SET mark=excluded.mark""", (bid,*key,e.value))
