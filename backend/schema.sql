CREATE TABLE IF NOT EXISTS centers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    timezone TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    center_id TEXT NOT NULL REFERENCES centers(id),
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('ADMIN', 'TEACHER', 'STUDENT')),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1))
);
CREATE TABLE IF NOT EXISTS classes (
    id TEXT PRIMARY KEY,
    center_id TEXT NOT NULL REFERENCES centers(id),
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS class_memberships (
    class_id TEXT NOT NULL REFERENCES classes(id),
    user_id TEXT NOT NULL REFERENCES users(id),
    PRIMARY KEY (class_id, user_id)
);
CREATE TABLE IF NOT EXISTS teacher_usernames (
    user_id TEXT PRIMARY KEY REFERENCES users(id),
    username TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS teacher_class_subjects (
    class_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    subject_key TEXT NOT NULL,
    PRIMARY KEY (class_id, user_id, subject_key),
    FOREIGN KEY (class_id, user_id) REFERENCES class_memberships(class_id, user_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS submissions (
    id TEXT PRIMARY KEY,
    center_id TEXT NOT NULL REFERENCES centers(id),
    student_id TEXT NOT NULL REFERENCES users(id),
    class_id TEXT NOT NULL REFERENCES classes(id),
    worksheet_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    worksheet_title TEXT NOT NULL,
    submission_date TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('UPLOADING', 'PENDING', 'QUEUED', 'EVALUATED', 'FAILED')),
    failure_code TEXT
);
CREATE INDEX IF NOT EXISTS submissions_batch_idx ON submissions(center_id, submission_date, status);
CREATE TABLE IF NOT EXISTS submission_identity (
    submission_id TEXT PRIMARY KEY REFERENCES submissions(id),
    detected_student_name TEXT NOT NULL,
    detected_class_label TEXT NOT NULL,
    detected_section TEXT NOT NULL,
    pending_class_id TEXT REFERENCES classes(id)
);
CREATE TABLE IF NOT EXISTS submission_pages (
    submission_id TEXT NOT NULL REFERENCES submissions(id),
    page_number INTEGER NOT NULL CHECK (page_number > 0),
    object_key TEXT NOT NULL UNIQUE,
    content_type TEXT NOT NULL,
    byte_size INTEGER,
    PRIMARY KEY (submission_id, page_number)
);
CREATE TABLE IF NOT EXISTS submission_page_rotations (
    submission_id TEXT NOT NULL,
    page_number INTEGER NOT NULL,
    applied_rotation_degrees INTEGER NOT NULL CHECK (applied_rotation_degrees IN (90, 180, 270)),
    PRIMARY KEY (submission_id, page_number),
    FOREIGN KEY (submission_id, page_number) REFERENCES submission_pages(submission_id, page_number) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS batch_jobs (
    id TEXT PRIMARY KEY,
    center_id TEXT NOT NULL REFERENCES centers(id),
    created_by TEXT NOT NULL REFERENCES users(id),
    selected_date TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('RUNNING', 'COMPLETED')),
    created_at TEXT NOT NULL,
    completed_at TEXT,
    UNIQUE (center_id, idempotency_key)
);
CREATE TABLE IF NOT EXISTS batch_items (
    batch_id TEXT NOT NULL REFERENCES batch_jobs(id),
    submission_id TEXT NOT NULL REFERENCES submissions(id),
    state TEXT NOT NULL CHECK (state IN ('QUEUED', 'EVALUATED', 'FAILED')),
    lease_owner TEXT,
    lease_token TEXT,
    lease_expires_at TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    failure_code TEXT,
    error TEXT,
    PRIMARY KEY (batch_id, submission_id)
);
CREATE TABLE IF NOT EXISTS parsed_keys (
    id TEXT PRIMARY KEY,
    worksheet_id TEXT NOT NULL,
    pdf_sha256 TEXT NOT NULL,
    parser_version TEXT NOT NULL,
    key_json TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    max_score REAL NOT NULL CHECK (max_score > 0),
    created_at TEXT NOT NULL,
    UNIQUE (worksheet_id, pdf_sha256, parser_version)
);
CREATE TABLE IF NOT EXISTS evaluations (
    id TEXT PRIMARY KEY,
    submission_id TEXT NOT NULL UNIQUE REFERENCES submissions(id),
    batch_id TEXT NOT NULL REFERENCES batch_jobs(id),
    parsed_key_id TEXT NOT NULL REFERENCES parsed_keys(id),
    ai_score REAL NOT NULL,
    max_score REAL NOT NULL CHECK (max_score > 0),
    ai_remarks TEXT NOT NULL,
    ai_raw_json TEXT NOT NULL,
    ai_hash TEXT NOT NULL,
    ai_needs_review INTEGER NOT NULL CHECK (ai_needs_review IN (0, 1)),
    final_score REAL NOT NULL,
    final_remarks TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0,
    approval_status TEXT NOT NULL CHECK (approval_status IN ('PENDING_REVIEW', 'APPROVED')),
    approved_by TEXT REFERENCES users(id),
    approved_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (ai_score >= 0 AND ai_score <= max_score),
    CHECK (final_score >= 0 AND final_score <= max_score)
);
CREATE TABLE IF NOT EXISTS teacher_overrides (
    id TEXT PRIMARY KEY,
    evaluation_id TEXT NOT NULL REFERENCES evaluations(id),
    teacher_id TEXT NOT NULL REFERENCES users(id),
    revision INTEGER NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('OVERRIDE', 'APPROVE')),
    previous_score REAL NOT NULL,
    new_score REAL NOT NULL,
    previous_remarks TEXT NOT NULL,
    new_remarks TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (evaluation_id, revision)
);
CREATE TABLE IF NOT EXISTS teacher_question_reviews (
    evaluation_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    marks_json TEXT NOT NULL,
    PRIMARY KEY (evaluation_id, revision),
    FOREIGN KEY (evaluation_id, revision) REFERENCES teacher_overrides(evaluation_id, revision)
);
CREATE TABLE IF NOT EXISTS teacher_question_feedback (
    evaluation_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    feedback_json TEXT NOT NULL,
    PRIMARY KEY (evaluation_id, revision),
    FOREIGN KEY (evaluation_id, revision) REFERENCES teacher_question_reviews(evaluation_id, revision)
);
CREATE TABLE IF NOT EXISTS ai_improvement_feedback (
    id TEXT PRIMARY KEY,
    evaluation_id TEXT NOT NULL REFERENCES evaluations(id),
    teacher_id TEXT NOT NULL REFERENCES users(id),
    source_revision INTEGER NOT NULL,
    question_id TEXT,
    guidance TEXT NOT NULL,
    ai_marks REAL,
    final_marks REAL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ai_feedback_evaluation_idx ON ai_improvement_feedback(evaluation_id);
CREATE TABLE IF NOT EXISTS batch_grading_guidance (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES batch_jobs(id),
    class_id TEXT NOT NULL REFERENCES classes(id),
    parsed_key_id TEXT NOT NULL REFERENCES parsed_keys(id),
    rules_json TEXT NOT NULL,
    rules_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (batch_id, class_id, parsed_key_id)
);
CREATE TABLE IF NOT EXISTS evaluation_grading_guidance (
    evaluation_id TEXT PRIMARY KEY REFERENCES evaluations(id),
    snapshot_id TEXT NOT NULL REFERENCES batch_grading_guidance(id),
    grader_version TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lab_sources (
    center_id TEXT NOT NULL REFERENCES centers(id),
    sha TEXT NOT NULL,
    title TEXT NOT NULL,
    object_key TEXT NOT NULL,
    page_count INTEGER NOT NULL,
    PRIMARY KEY(center_id, sha)
);
CREATE TABLE IF NOT EXISTS lab_runs (
    id TEXT PRIMARY KEY,
    center_id TEXT NOT NULL REFERENCES centers(id),
    user_id TEXT NOT NULL REFERENCES users(id),
    submission_id TEXT NOT NULL REFERENCES submissions(id),
    selection TEXT NOT NULL DEFAULT '{}',
    revision INTEGER NOT NULL DEFAULT 0,
    UNIQUE(user_id, submission_id)
);
CREATE TABLE IF NOT EXISTS lab_attempts (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES lab_runs(id),
    request_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    model TEXT NOT NULL,
    source_sha TEXT,
    input_json TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    elapsed REAL,
    fx REAL NOT NULL,
    provider TEXT,
    generation_id TEXT,
    usage_json TEXT,
    raw_output TEXT,
    output_json TEXT,
    error TEXT,
    UNIQUE(run_id, request_id)
);
CREATE INDEX IF NOT EXISTS lab_queue_idx ON lab_attempts(status, created_at);
CREATE INDEX IF NOT EXISTS lab_rubric_idx ON lab_attempts(source_sha, stage, status);

CREATE TABLE IF NOT EXISTS lab_batches (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), center_id TEXT NOT NULL REFERENCES centers(id),
    title TEXT NOT NULL, created_at TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS lab_batch_members (
    batch_id TEXT NOT NULL REFERENCES lab_batches(id), run_id TEXT NOT NULL REFERENCES lab_runs(id),
    position INTEGER NOT NULL, selection TEXT NOT NULL, PRIMARY KEY(batch_id,run_id), UNIQUE(batch_id,position)
);
CREATE TABLE IF NOT EXISTS lab_batch_trials (
    id TEXT PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES lab_batches(id), request_id TEXT NOT NULL,
    stage TEXT NOT NULL, model TEXT NOT NULL, revision INTEGER NOT NULL, created_at TEXT NOT NULL,
    UNIQUE(batch_id,request_id)
);
CREATE TABLE IF NOT EXISTS lab_batch_results (
    trial_id TEXT NOT NULL REFERENCES lab_batch_trials(id), run_id TEXT NOT NULL REFERENCES lab_runs(id),
    attempt_id TEXT NOT NULL REFERENCES lab_attempts(id), PRIMARY KEY(trial_id,run_id)
);
CREATE INDEX IF NOT EXISTS lab_batch_trials_idx ON lab_batch_trials(batch_id,created_at);
CREATE TABLE IF NOT EXISTS lab_batch_reviews (
    trial_id TEXT PRIMARY KEY REFERENCES lab_batch_trials(id), version TEXT NOT NULL, review_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS school_sections (
    class_id TEXT PRIMARY KEY REFERENCES classes(id), center_id TEXT NOT NULL REFERENCES centers(id),
    grade TEXT NOT NULL, section TEXT NOT NULL, grade_key TEXT NOT NULL, section_key TEXT NOT NULL,
    UNIQUE(center_id,grade_key,section_key)
);
CREATE TABLE IF NOT EXISTS school_courses (
    id TEXT PRIMARY KEY, class_id TEXT NOT NULL REFERENCES school_sections(class_id),
    subject TEXT NOT NULL, subject_key TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
    UNIQUE(class_id,subject_key)
);
CREATE TABLE IF NOT EXISTS school_roster (
    student_id TEXT PRIMARY KEY REFERENCES users(id), class_id TEXT NOT NULL REFERENCES school_sections(class_id),
    roll TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, UNIQUE(class_id,roll)
);
CREATE TABLE IF NOT EXISTS school_tests (
    id TEXT PRIMARY KEY, course_id TEXT NOT NULL REFERENCES school_courses(id), title TEXT NOT NULL,
    owner_id TEXT NOT NULL REFERENCES users(id), pdf_sha TEXT, draft_json TEXT, revision INTEGER NOT NULL DEFAULT 0,
    parse_started TEXT, published_key TEXT REFERENCES parsed_keys(id), created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS school_copies (
    submission_id TEXT PRIMARY KEY REFERENCES submissions(id), test_id TEXT NOT NULL REFERENCES school_tests(id),
    key_id TEXT NOT NULL REFERENCES parsed_keys(id), roster_json TEXT NOT NULL, identity_state TEXT NOT NULL,
    detected_roll TEXT, reason TEXT, resolved_by TEXT, resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS school_roll_diagnostics (
    submission_id TEXT PRIMARY KEY REFERENCES school_copies(submission_id) ON DELETE CASCADE,
    ocr_attempt_id TEXT NOT NULL, ocr_code TEXT
);
CREATE TABLE IF NOT EXISTS school_test_versions (
    key_id TEXT PRIMARY KEY REFERENCES parsed_keys(id), test_id TEXT NOT NULL REFERENCES school_tests(id),
    published_by TEXT NOT NULL REFERENCES users(id), published_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS school_rubric_generations (
    id TEXT PRIMARY KEY, test_id TEXT NOT NULL REFERENCES school_tests(id), model TEXT NOT NULL,
    started_at TEXT NOT NULL, status TEXT NOT NULL, fx DOUBLE PRECISION NOT NULL,
    elapsed DOUBLE PRECISION, provider_seconds DOUBLE PRECISION, provider TEXT, generation_id TEXT, usage_json TEXT
);
CREATE INDEX IF NOT EXISTS school_generation_test ON school_rubric_generations(test_id);
CREATE TABLE IF NOT EXISTS school_rubric_draft_origin (
    test_id TEXT PRIMARY KEY REFERENCES school_tests(id), source_key TEXT REFERENCES parsed_keys(id),
    origin TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS school_rubric_version_metrics (
    key_id TEXT PRIMARY KEY REFERENCES parsed_keys(id), origin TEXT NOT NULL, history_unknown INTEGER NOT NULL,
    event_ids TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lab_accuracy_criteria (
    batch_id TEXT NOT NULL REFERENCES lab_batches(id), stage TEXT NOT NULL, labels_json TEXT NOT NULL,
    PRIMARY KEY(batch_id,stage)
);
CREATE TABLE IF NOT EXISTS lab_accuracy_answers (
    trial_id TEXT NOT NULL REFERENCES lab_batch_trials(id), attempt_id TEXT NOT NULL REFERENCES lab_attempts(id),
    criterion TEXT NOT NULL, answer INTEGER NOT NULL CHECK(answer IN (0,1)),
    PRIMARY KEY(trial_id,attempt_id,criterion)
);
CREATE TABLE IF NOT EXISTS lab_transcription_reviews (
    trial_id TEXT NOT NULL REFERENCES lab_batch_trials(id), attempt_id TEXT NOT NULL REFERENCES lab_attempts(id),
    question TEXT NOT NULL, wrong_words TEXT NOT NULL, remarks TEXT NOT NULL,
    score INTEGER CHECK(score BETWEEN 0 AND 5),
    PRIMARY KEY(trial_id,attempt_id,question)
);
CREATE TABLE IF NOT EXISTS lab_teacher_marks (
    batch_id TEXT NOT NULL, run_id TEXT NOT NULL, question TEXT NOT NULL,
    maximum DOUBLE PRECISION NOT NULL CHECK(maximum>0),
    mark DOUBLE PRECISION NOT NULL CHECK(mark>=0 AND mark<=maximum),
    PRIMARY KEY(batch_id,run_id,question,maximum),
    FOREIGN KEY(batch_id,run_id) REFERENCES lab_batch_members(batch_id,run_id)
);
