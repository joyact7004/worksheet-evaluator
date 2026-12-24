"""Student-facing question feedback derived from the approved evaluation."""
from math import isclose


def report_questions(ai, marks, summaries=None, teacher_notes=None):
    questions = []
    summaries = summaries or {}
    teacher_notes = teacher_notes or {}
    for item in ai.get("items", []):
        question_id = item["question_id"]
        maximum = item["max_marks"]
        final = marks.get(question_id) if marks is not None else None
        feedback = ""
        if final is None:
            status = "unavailable"
        elif isclose(final, maximum, abs_tol=1e-6):
            status = "correct"
        else:
            status = "incorrect" if isclose(final, 0, abs_tol=1e-6) else "partial"
            if isclose(final, item["awarded_marks"], abs_tol=1e-6):
                feedback = item.get("reason", "")
            else:
                feedback = ("Your teacher adjusted the marks for this question. "
                            "Compare your answer with the expected answer.")
        teacher_note = teacher_notes.get(question_id, "")
        questions.append({
            "question_id": question_id,
            "question_summary": summaries.get(question_id, ""),
            "student_answer": item.get("student_answer", ""),
            "expected_answer": item.get("expected_answer", ""),
            "final_marks": final,
            "max_marks": maximum,
            "status": status,
            "feedback": teacher_note or feedback,
            **({"feedback_source": "teacher"} if teacher_note else {}),
        })
    return questions
