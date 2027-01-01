"""Editable teacher reference marks and linked grading comparisons in the scorecard."""

from dataclasses import dataclass

from .lab_grading_review import TeacherMarkEdit, mark_index


@dataclass
class MarkRange:
    """Contiguous evidence rows for one model or one copy in Question marks."""
    first: int
    count: int = 0
    paired: int = 0
    error: float = 0
    maximum: float = 0

    def add(self, awarded, teacher, maximum):
        self.count += 1
        if teacher is not None:
            self.paired += 1
            self.error += abs(awarded - teacher)
            self.maximum += maximum

    def span(self, col):
        return f"'Question marks'!{col}{self.first}:{col}{self.first + self.count - 1}"

    @property
    def accuracy(self):
        return 1 - self.error / self.maximum if self.maximum else ""

    def write_accuracy(self, sheet, row, col, pct):
        if self.count:
            sheet.write_formula(row, col, f'=IFERROR(1-SUM({self.span("L")})/SUM({self.span("M")}),"")', pct, self.accuracy)
        else:
            sheet.write_blank(row, col, None, pct)

    def write_comparison(self, sheet, row, pct):
        sheet.write_formula(row, 3, f'=COUNT({self.span("J")})' if self.count else "=0", None, self.paired)
        sheet.write_formula(row, 4, f'=SUM({self.span("L")})' if self.count else "=0", None, self.error)
        self.write_accuracy(sheet, row, 5, pct)
        sheet.write_formula(row, 8, f'=D{row + 1}/{self.count}' if self.count else "=0", pct,
                            self.paired / self.count if self.count else 0)


def grading_sheets(wb, peers, saved, head, editable):
    teacher = wb.add_worksheet("Teacher marks")
    base = wb.add_worksheet("Teacher base")
    base.hide()
    headers = ["Copy ID", "Worksheet", "Question", "Maximum", "Teacher mark"]
    head(teacher, 0, headers, [35, 16, 18, 13, 18])
    teacher.set_column(0, 0, 35, None, {"hidden": True})
    teacher.freeze_panes(1, 2)
    base.write_row(0, 0, headers)
    detail = wb.add_worksheet("Question marks")
    head(detail, 0, ["Copy", "Question", "Model", "Awarded", "Maximum", "Student answer", "Expected answer",
                     "Reason", "Review reason", "Teacher", "AI − teacher", "Absolute difference", "Compared maximum", "Agreement"],
         [12, 16, 36, 12, 12, 55, 55, 55, 40, 12, 15, 16, 16, 14])
    percent = wb.add_format({"num_format": "0.0%"})
    detail.freeze_panes(1, 2)
    marks = mark_index(saved)
    references = {}
    ranges = {}
    row = 1
    for peer in peers:
        run = ranges[peer["id"]] = MarkRange(row + 1)
        for unit in peer["units"]:
            copy = ", ".join(unit["copies"])
            member = unit["member"]
            group = ranges[peer["id"], member] = MarkRange(row + 1)
            for item in (unit["output"] or {}).get("items", []):
                q, maximum, ai = item["question_id"], item["max_marks"], item["awarded_marks"]
                key = (member, q, maximum)
                value = marks.get(key)
                if key not in references:
                    ix = len(references) + 1
                    references[key] = ix + 1
                    identity = [member, copy, q, maximum]
                    base.write_row(ix, 0, [*identity, value])
                    teacher.write_row(ix, 0, identity)
                    teacher.write(ix, 4, value, editable)
                    teacher.data_validation(ix, 4, ix, 4, {"validate": "decimal", "criteria": "between",
                        "minimum": 0, "maximum": maximum, "error_title": "Invalid teacher mark",
                        "error_message": f"Enter a mark between 0 and {maximum:g}."})
                run.add(ai, value, maximum)
                group.add(ai, value, maximum)
                detail.write_row(row, 0, [copy, q, peer["name"], ai, maximum, item["student_answer"],
                                          item["expected_answer"], item["reason"], item["review_reason"]])
                ref = f"'Teacher marks'!E{references[key]}"
                r = row + 1
                linked = value is not None
                for col, formula, cache in (
                    (9, f'=IF(ISNUMBER({ref}),{ref},"")', value if linked else ""),
                    (10, f'=IF(ISNUMBER(J{r}),D{r}-J{r},"")', ai - value if linked else ""),
                    (11, f'=IF(ISNUMBER(K{r}),ABS(K{r}),"")', abs(ai - value) if linked else ""),
                    (12, f'=IF(ISNUMBER(J{r}),E{r},"")', maximum if linked else ""),
                ):
                    detail.write_formula(row, col, formula, None, cache)
                detail.write_formula(row, 13, f'=IFERROR(1-L{r}/M{r},"")', percent,
                                     1 - abs(ai - value) / maximum if linked else "")
                row += 1
    detail.autofilter(0, 0, row - 1, 13)
    teacher.autofilter(0, 0, len(references), 4)
    return ranges


def workbook_teacher_edits(book):
    if "Teacher marks" not in book.sheetnames:
        return []

    def read(sheet):
        if (sheet.max_row or 0) > 20001:
            raise ValueError("Too many teacher marks in the workbook.")
        values = {}
        for member, _, question, maximum, mark in sheet.iter_rows(min_row=2, max_col=5, values_only=True):
            if member is None and question is None and mark is None and maximum is None:
                continue
            key = (member, question, maximum)
            if key in values:
                raise ValueError("Duplicate teacher mark for a worksheet question.")
            # Validate unchanged cells too. Numeric zero is a reference mark.
            value = TeacherMarkEdit(member=member, question=question, maximum=maximum, previous=None, value=mark)
            values[key] = value.value
        return values

    before, after = read(book["Teacher base"]), read(book["Teacher marks"])
    if before.keys() != after.keys():
        raise ValueError("Keep the original copy IDs, question IDs and maximum marks in Teacher marks.")
    edits = []
    for (member, question, maximum), value in after.items():
        previous = before[member, question, maximum]
        if previous != value:
            edits.append(TeacherMarkEdit(member=member, question=question, maximum=maximum, previous=previous, value=value))
    return edits
