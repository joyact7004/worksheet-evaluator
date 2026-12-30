from datetime import date
from typing import Literal
import math
import re
from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Login(StrictModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


class TeacherWebLogin(StrictModel):
    username: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


def clean_username(value: str) -> str:
    value = value.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,63}", value):
        raise ValueError("Use 3–64 letters, digits, dots, underscores or hyphens for the username")
    return value


class TeacherClassSubject(StrictModel):
    class_id: str = Field(min_length=1, max_length=100)
    subject: str | None = Field(max_length=200)

    @model_validator(mode="after")
    def clean(self):
        if self.subject is not None:
            self.subject = self.subject.strip()
            if not self.subject:
                raise ValueError("Enter a subject")
        return self


class TeacherProfileUpdate(StrictModel):
    username: str | None = Field(default=None, max_length=64)
    assignments: list[TeacherClassSubject] = Field(max_length=500)

    @model_validator(mode="after")
    def clean(self):
        if self.username is not None:
            self.username = clean_username(self.username)
        subjects_by_class = {}
        for assignment in self.assignments:
            subjects = subjects_by_class.setdefault(assignment.class_id, set())
            subject = assignment.subject.lower() if assignment.subject else None
            if subject in subjects or (subjects and (subject is None or None in subjects)):
                raise ValueError("Choose distinct subjects or one all-subjects assignment per class")
            subjects.add(subject)
        return self


class ClassroomCreate(StrictModel):
    class_name: str = Field(min_length=1, max_length=100)
    section: str = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def clean(self):
        self.class_name = " ".join(self.class_name.split())
        self.section = " ".join(self.section.split())
        if not self.class_name or not self.section:
            raise ValueError("Class and section are required")
        return self


class TeacherCreate(StrictModel):
    name: str = Field(min_length=1, max_length=150)
    email: str | None = Field(default=None, min_length=3, max_length=254)
    username: str | None = Field(default=None, max_length=64)
    password: str = Field(min_length=1, max_length=1024)
    class_ids: list[str] = Field(default_factory=list, max_length=500)

    @model_validator(mode="after")
    def clean(self):
        self.name = " ".join(self.name.split())
        if self.username is not None:
            self.username = clean_username(self.username)
        if self.email is not None:
            self.email = self.email.strip().lower()
            if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", self.email) or self.email.endswith("@teacher.invalid"):
                raise ValueError("Enter a valid email address")
        if not self.name or not (self.email or self.username):
            raise ValueError("Enter a name and username or email address")
        if len(set(self.class_ids)) != len(self.class_ids):
            raise ValueError("Duplicate class assignments")
        return self


class TeacherAccountUpdate(StrictModel):
    name: str = Field(min_length=1, max_length=150)
    username: str | None = Field(default=None, max_length=64)
    password: str | None = Field(default=None, min_length=1, max_length=1024)

    @model_validator(mode="after")
    def clean(self):
        self.name = " ".join(self.name.split())
        if not self.name:
            raise ValueError("Enter a teacher name")
        if self.username is not None:
            self.username = clean_username(self.username)
        return self


class TeacherAssignments(StrictModel):
    class_ids: list[str] = Field(max_length=500)

    @model_validator(mode="after")
    def unique_classes(self):
        if len(set(self.class_ids)) != len(self.class_ids):
            raise ValueError("Duplicate class assignments")
        return self


class SchoolTeacherUpdate(TeacherAccountUpdate):
    assignments: list[TeacherClassSubject] = Field(max_length=500)


class PageRequest(StrictModel):
    content_type: Literal["image/jpeg", "image/png", "image/webp"]


class SubmissionRequest(StrictModel):
    class_id: str = Field(min_length=1, max_length=100)
    worksheet_id: str = Field(min_length=1, max_length=200)
    subject: str = Field(min_length=1, max_length=200)
    worksheet_title: str = Field(min_length=1, max_length=300)
    pages: list[PageRequest] = Field(min_length=1)


class GuestPage(StrictModel):
    content_type: Literal["image/jpeg", "image/png", "image/webp"]
    data: str = Field(min_length=1, max_length=22000000)
    applied_rotation_degrees: Literal[0, 90, 180, 270] = 0


class GuestSubmission(StrictModel):
    test_id: str | None = Field(default=None, min_length=1, max_length=100)
    key_version: str | None = Field(default=None, min_length=1, max_length=100)
    center_id: str | None = Field(default=None, min_length=1, max_length=100)
    class_id: str | None = Field(default=None, min_length=1, max_length=100)
    student_name: str | None = Field(default=None, min_length=1, max_length=150)
    pages: list[GuestPage] = Field(min_length=1)


class BatchRequest(StrictModel):
    date: date
    idempotency_key: str = Field(min_length=8, max_length=128)


class ClaimRequest(StrictModel):
    worker_id: str = Field(min_length=1, max_length=128)


class LeaseRequest(StrictModel):
    lease_token: str = Field(min_length=1, max_length=128)


class IdentificationRequest(LeaseRequest):
    worksheet_id: str | None = Field(default=None, min_length=1, max_length=200)
    subject: str | None = Field(default=None, min_length=1, max_length=200)
    worksheet_title: str | None = Field(default=None, min_length=1, max_length=300)
    student_name: str | None = Field(default=None, max_length=150)
    class_label: str | None = Field(default=None, max_length=150)
    section: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def check_worksheet_fields(self):
        fields = (self.worksheet_id, self.subject, self.worksheet_title)
        if any(field is not None for field in fields) and not all(fields):
            raise ValueError("Worksheet ID, subject and title must be provided together")
        return self


class SubmissionIdentityUpdate(StrictModel):
    student_name: str | None = Field(default=None, min_length=1, max_length=150)
    class_id: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def clean(self):
        if self.student_name is not None:
            self.student_name = " ".join(self.student_name.split())
            if not self.student_name:
                raise ValueError("Enter a student name")
        if self.student_name is None and self.class_id is None:
            raise ValueError("Enter a name or select a class")
        return self


class FailureRequest(LeaseRequest):
    failure_code: str = Field(min_length=1, max_length=100)
    error: str = Field(max_length=2000)


class KeyItem(StrictModel):
    question_id: str = Field(min_length=1)
    question_summary: str
    question_type: Literal["mcq", "fill_blank", "matching", "true_false", "diagram", "assertion_reason",
                           "short_answer", "case_based", "long_answer", "other"]
    max_marks: float = Field(gt=0)
    expected_answer: str
    scoring_guidance: str
    source_page: int = Field(ge=1)
    marks_source: Literal["specified", "provisional"]
    review_required: bool
    review_reason: str

    @model_validator(mode="after")
    def check_item(self):
        if self.question_type == "true_false" and self.max_marks != 1:
            raise ValueError("True/False items must be worth one mark")
        if self.marks_source == "provisional" and not self.review_required:
            raise ValueError("Provisional marks require review")
        if self.review_required and not self.review_reason.strip():
            raise ValueError("Review reason is required")
        return self


class ParsedKey(StrictModel):
    worksheet_title: str
    marking_basis: Literal["specified", "provisional"]
    max_score: float = Field(gt=0)
    marking_notes: str
    items: list[KeyItem] = Field(min_length=1)

    @model_validator(mode="after")
    def check_totals(self):
        if len({item.question_id for item in self.items}) != len(self.items):
            raise ValueError("Question IDs must be unique")
        if not math.isclose(sum(item.max_marks for item in self.items), self.max_score, abs_tol=1e-6):
            raise ValueError("Key totals do not match item maxima")
        expected = "provisional" if any(i.marks_source == "provisional" for i in self.items) else "specified"
        if self.marking_basis != expected:
            raise ValueError("Marking basis does not match items")
        return self


class KeyRequest(StrictModel):
    worksheet_id: str = Field(min_length=1, max_length=200)
    pdf_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    parser_version: str = Field(min_length=1, max_length=128)
    key: ParsedKey


class EvaluationItem(StrictModel):
    question_id: str = Field(min_length=1)
    max_marks: float = Field(gt=0)
    awarded_marks: float = Field(ge=0)
    student_answer: str
    expected_answer: str
    evidence: str
    reason: str
    review_required: bool
    review_reason: str

    @model_validator(mode="after")
    def check_score(self):
        if self.awarded_marks > self.max_marks:
            raise ValueError("Awarded marks exceed maximum")
        if self.review_required and not self.review_reason.strip():
            raise ValueError("Review reason is required")
        return self


class Evaluation(StrictModel):
    worksheet_title: str
    status: Literal["evaluated", "needs_review"]
    score: float = Field(ge=0)
    max_score: float = Field(gt=0)
    remarks: str
    items: list[EvaluationItem] = Field(min_length=1)

    @model_validator(mode="after")
    def check_totals(self):
        if len({item.question_id for item in self.items}) != len(self.items):
            raise ValueError("Question IDs must be unique")
        if not math.isclose(sum(item.awarded_marks for item in self.items), self.score, abs_tol=1e-6):
            raise ValueError("Score does not match item marks")
        if not math.isclose(sum(item.max_marks for item in self.items), self.max_score, abs_tol=1e-6):
            raise ValueError("Maximum does not match item maxima")
        expected = "needs_review" if any(item.review_required for item in self.items) else "evaluated"
        if self.status != expected:
            raise ValueError("Evaluation status does not match review flags")
        return self

    def validate_against(self, key: ParsedKey):
        key_items = {item.question_id: item for item in key.items}
        if set(key_items) != {item.question_id for item in self.items}:
            raise ValueError("Question IDs differ from parsed key")
        for item in self.items:
            key_item = key_items[item.question_id]
            if item.max_marks != key_item.max_marks:
                raise ValueError(f"Maximum differs for {item.question_id}")
            if key_item.question_type == "true_false" and item.awarded_marks not in (0, 1):
                raise ValueError("True/False scores must be 0 or 1")
            if key_item.review_required and not item.review_required:
                raise ValueError(f"Key review flag missing for {item.question_id}")


class EvaluationRequest(LeaseRequest):
    parsed_key_id: str
    evaluation: Evaluation
    guidance_snapshot_id: str | None = None
    guidance_rules_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    grader_version: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def check_guidance(self):
        values = (self.guidance_snapshot_id, self.guidance_rules_hash, self.grader_version)
        if any(value is not None for value in values) and not all(values):
            raise ValueError("Supply the guidance snapshot, rules hash and grader version together")
        return self


class GuidanceSnapshotRequest(StrictModel):
    class_id: str
    parsed_key_id: str


class OverrideRequest(StrictModel):
    revision: int = Field(ge=0)
    final_score: float = Field(ge=0)
    final_remarks: str = Field(max_length=20000)
    reason: str = Field(min_length=1, max_length=2000)


class QuestionMark(StrictModel):
    question_id: str = Field(min_length=1)
    final_marks: float = Field(ge=0)


class QuestionReviewChanges(StrictModel):
    marks: list[QuestionMark] = Field(min_length=1)
    final_remarks: str = Field(max_length=20000)
    reason: str = Field(min_length=1, max_length=2000)
    question_feedback: dict[str, str] | None = None

    @model_validator(mode="after")
    def limit_question_feedback(self):
        if self.question_feedback is not None and any(len(note) > 4000 for note in self.question_feedback.values()):
            raise ValueError("Question feedback must be at most 4000 characters per question")
        return self


class QuestionReviewRequest(QuestionReviewChanges):
    revision: int = Field(ge=0)


class ImprovementFeedbackRequest(StrictModel):
    revision: int = Field(ge=0)
    question_id: str | None = Field(default=None, min_length=1)
    guidance: str = Field(min_length=1, max_length=4000)

    @model_validator(mode="after")
    def clean_guidance(self):
        self.guidance = self.guidance.strip()
        if not self.guidance:
            raise ValueError("Enter improvement guidance")
        return self


class ApproveRequest(StrictModel):
    revision: int = Field(ge=0)
    review_confirmed: bool


class WebPublishRequest(ApproveRequest):
    changes: QuestionReviewChanges | None = None
