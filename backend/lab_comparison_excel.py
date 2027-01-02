"""Add the same stage-specific reviews and model comparison to an existing run workbook."""

from xlsxwriter.utility import xl_col_to_name, xl_rowcol_to_cell

from .lab_grading_excel import grading_sheets


def scored(trial, labels):
    complete = [u for u in trial["units"] if all(k in u["answers"] for k in labels)]
    return len(complete), sum(all(u["answers"][k] for k in labels) for u in complete)


def question_points(units):
    scores = [
        r["score"]
        for u in units
        for r in u["questionReviews"].values()
        if r["score"] is not None
    ]
    return len(scores), sum(scores)


def write_question_sheet(wb, units, head, edit, *, rubric):
    sheet = wb.add_worksheet("Question reviews")
    base = wb.add_worksheet("Question base")
    base.hide()
    headers = [
        "Result ID",
        "Copies",
        "Question",
        "Question summary" if rubric else "Transcript excerpt",
        "Expected answer" if rubric else "Wrongly transcribed words",
        "Remarks",
        "Score / 5",
    ]
    widths = [34, 48, 18, 50, 34, 45, 12]
    if rubric:
        headers += ["Marking guidance", "Maximum marks", "Marks source", "Key page", "Question type", "Review reason"]
        widths += [65, 14, 16, 12, 20, 42]
    head(sheet, 0, headers, widths)
    sheet.freeze_panes(1, 3)
    base.write_row(0, 0, headers)
    row = 1
    for u in units:
        items = {item["question_id"]: item for item in (u["output"] or {}).get("items", [])} if rubric else {}
        questions = {q: item["question_summary"] for q, item in items.items()} if rubric else u["questions"]
        for q, excerpt in questions.items():
            review = u["questionReviews"].get(q, {})
            for ws in [sheet, base]:
                for col, text in enumerate(
                    [
                        u["id"],
                        u["copyLabel"],
                        q,
                        excerpt,
                        items[q]["expected_answer"] if rubric else review.get("wrong_words", ""),
                        review.get("remarks", ""),
                    ]
                ):
                    ws.write_string(row, col, text, edit if col == 5 or (col == 4 and not rubric) else None)
                ws.write(row, 6, review.get("score"), edit)
            if rubric:
                item = items[q]
                sheet.write_row(row, 7, [item[k] for k in ("scoring_guidance","max_marks","marks_source","source_page","question_type","review_reason")])
            row += 1
    sheet.data_validation(
        1,
        6,
        20000,
        6,
        {"validate": "integer", "criteria": "between", "minimum": 0, "maximum": 5},
    )


def workbook_question_edits(book, tid, expected):
    from .lab_comparison import QuestionEdit, QuestionReview

    if "Question reviews" not in book.sheetnames:
        return []
    rubric = book["Run"]["B4"].value == "rubric"

    def read(sheet):
        if sheet.max_row > 20001:
            raise ValueError("Use at most 20,000 question reviews.")
        rows = {}
        for aid, _, q, _, words, remarks, score in sheet.iter_rows(
            min_row=2, max_col=7, values_only=True
        ):
            if all(v is None for v in [aid, q, words, remarks, score]):
                continue
            q = str(q) if q is not None else ""
            if rubric:
                words = None
            else:
                q = q.strip()
            if aid not in expected or not q or (aid, q) in rows:
                raise ValueError("Use a unique question ID for each result.")
            rows[aid, q] = (
                QuestionReview(
                    wrong_words=str(words or ""),
                    remarks=str(remarks or ""),
                    score=score,
                )
                if (words or remarks or score is not None)
                else None
            )
        return rows

    before = read(book["Question base"])
    after = read(book["Question reviews"])
    if not before.keys() <= after.keys():
        raise ValueError(
            "Keep exported question rows. Clear their review cells to remove a score."
        )
    return [
        QuestionEdit(
            trial=tid,
            result=aid,
            question=q,
            previous=before.get((aid, q)),
            value=value,
        )
        for (aid, q), value in after.items()
        if before.get((aid, q)) != value
    ]


def add_comparison(wb, data, trial_id):
    t = next(t for t in data["trials"] if t["id"] == trial_id)
    labels = data["criteria"][t["step"]]
    units = t["units"]
    fmt = wb.add_format(
        {
            "bg_color": "#15385A",
            "font_color": "white",
            "bold": True,
            "text_wrap": True,
            "valign": "vcenter",
        }
    )
    edit = wb.add_format({"bg_color": "#DEEEFC", "valign": "top"})
    pct = wb.add_format({"num_format": "0.0%"})
    money = wb.add_format({"num_format": '"₹"0.0000'})
    sec = wb.add_format({"num_format": "0.00"})
    big_money = wb.add_format(
        {
            "font_size": 19,
            "bold": True,
            "font_color": "#9A3F14",
            "bg_color": "#FFF0E6",
            "num_format": '"₹"0.0000',
        }
    )
    big_time = wb.add_format(
        {
            "font_size": 19,
            "bold": True,
            "font_color": "#245B94",
            "bg_color": "#E7F1FD",
            "num_format": "0.00",
        }
    )

    def head(sheet, row, names, widths):
        sheet.write_row(row, 0, names, fmt)
        sheet.set_row(row, 34)
        sheet.hide_gridlines(2)
        for i, w in enumerate(widths):
            sheet.set_column(i, i, w)

    by_question = t["step"] in ("transcribe", "rubric")
    if by_question:
        write_question_sheet(wb, units, head, edit, rubric=t["step"] == "rubric")
    else:
        answers = wb.add_worksheet("Accuracy")
        base = wb.add_worksheet("Accuracy base")
        base.hide()
        cols = ["Result ID", "Copies", *labels, "Fully reviewed", "Exactly correct"]
        head(answers, 0, cols, [35, 23, *([27] * len(labels)), 18, 18])
        answers.freeze_panes(1, 2)
        base.write_row(0, 0, cols[: 2 + len(labels)])
        last = 1 + len(labels)
        for i, u in enumerate(units, 1):
            values = [
                {True: "Yes", False: "No", None: ""}[u["answers"].get(k)]
                for k in labels
            ]
            ids = [u["id"], u["copyLabel"]]
            base.write_row(i, 0, ids + values)
            answers.write_row(i, 0, ids)
            answers.write_row(i, 2, values, edit)
            span = "C" + str(i + 1) + ":" + xl_rowcol_to_cell(i, last)
            complete = all(v for v in values)
            answers.write_formula(
                i,
                last + 1,
                "=IF(COUNTIF("
                + span
                + ',"Yes")+COUNTIF('
                + span
                + ',"No")='
                + str(len(labels))
                + ",1,0)",
                None,
                int(complete),
            )
            answers.write_formula(
                i,
                last + 2,
                "=IF(COUNTIF(" + span + ',"Yes")=' + str(len(labels)) + ",1,0)",
                None,
                int(all(v == "Yes" for v in values)),
            )
        answers.data_validation(
            1,
            2,
            len(units),
            last,
            {"validate": "list", "source": ["Yes", "No"], "ignore_blank": True},
        )
    comp = wb.add_worksheet("Model comparison")
    comp.activate()
    comp.merge_range("A1:I1", data["title"] + " · " + data["steps"][t["step"]], fmt)
    comp.set_row(0, 27)
    comp.merge_range(
        "A2:I2",
        "All input sets · latest completed run per model, or latest available. The exported run is selected for its model.",
    )
    cols = [
        "Model",
        "Run",
        "Units",
        "Reviewed",
        "Correct",
        "Manual accuracy",
        "Mean cost INR",
        "Mean seconds",
        "Coverage",
    ]
    if by_question:
        cols[3:5] = ["Questions scored", "Points earned"]
    elif t["step"] == "grade":
        cols[3:6] = ["Questions compared", "Absolute mark difference", "Grading accuracy"]
    cols += ["Input set", "Paired units"]
    head(comp, 3, cols, [24, 35, 10, 18, 15, 17, 18, 17, 16, 18, 22])
    model_runs = {}
    for v in data["trials"]:
        if v["step"] == t["step"]:
            model_runs.setdefault(v["model"], []).append(v)
    peers = {}
    for model, history in model_runs.items():
        finished = [
            v
            for v in history
            if v["units"]
            and all(u["status"] not in ("running", "queued") for u in v["units"])
        ]
        peers[model] = (finished or history)[-1]
    peers[t["model"]] = t
    if t["step"] == "grade":
        grade_ranges = grading_sheets(wb, peers.values(), data["teacherMarks"], head, edit)
    scatter = wb.add_chart({"type": "scatter", "subtype": "straight_with_markers"})
    markers = []
    for i, v in enumerate(peers.values(), 4):
        us = v["units"]
        n, yes = scored(v, labels)
        size = len(us)
        excel = i + 1
        comp.write_row(i, 0, [v["name"], v["id"], size, n, yes])
        if t["step"] == "grade":
            grade_ranges[v["id"]].write_comparison(comp, i, pct)
        elif by_question:
            n, yes = question_points(us)
            comp.write_row(i, 3, [n, yes])
            if v["id"] == t["id"]:
                comp.write_formula(i, 3, "=COUNT('Question reviews'!G:G)", None, n)
                comp.write_formula(i, 4, "=SUM('Question reviews'!G:G)", None, yes)
            if t["step"] == "rubric":
                total = sum(len((u["output"] or {}).get("items", [])) for u in us)
            else:
                total = sum(len(u["questions"]) for u in us)
            comp.write_formula(
                i,
                5,
                f'=IFERROR(E{excel}/(5*D{excel}),"")',
                pct,
                yes / (5 * n) if n else "",
            )
            divisor = (
                "COUNTA('Question reviews'!C:C)-1" if v["id"] == t["id"] else str(total)
            )
            comp.write_formula(
                i,
                8,
                f"=IFERROR(D{excel}/({divisor}),0)",
                pct,
                n / total if total else 0,
            )
        else:
            if v["id"] == t["id"]:
                for idx, column, cached in [(3, last + 1, n), (4, last + 2, yes)]:
                    col = xl_col_to_name(column)
                    comp.write_formula(
                        i, idx, f"=SUM(Accuracy!{col}2:{col}{size + 1})", None, cached
                    )
            comp.write_formula(
                i, 5, f'=IFERROR(E{excel}/D{excel},"")', pct, yes / n if n else ""
            )
            comp.write_formula(
                i, 8, f"=IFERROR(D{excel}/C{excel},0)", pct, n / size if size else 0
            )
        paired = [u for u in us if u["cost"] is not None and u["time"] is not None]
        comp.write(i, 9, v["group"])
        comp.write(i, 10, f"{len(paired)} / {size}")
        if paired:
            for j, k, f in [(6, "cost", money), (7, "time", sec)]:
                comp.write_number(i, j, sum(u[k] for u in paired) / len(paired), f)
            location = tuple(
                sum(u[k] for u in paired) / len(paired) for k in ("cost", "time")
            )
            markers.append(
                (
                    location,
                    {
                        "name": v["name"],
                        "categories": ["Model comparison", i, 6, i, 6],
                        "values": ["Model comparison", i, 7, i, 7],
                        "line": {"none": True},
                        "marker": {
                            "type": "circle",
                            "size": 8,
                            "border": {"color": v["color"]},
                            "fill": {"color": v["color"]},
                        },
                    },
                )
            )
    # The smallest marker is drawn last so Excel also shows coincident models.
    sizes = {}
    for location, series in reversed(markers):
        size = sizes.get(location, 5) + 3
        series["marker"]["size"] = min(size, 72)
        sizes[location] = size
    for _, series in markers:
        scatter.add_series(series)
    per_copy = wb.add_worksheet("By worksheet")
    per_copy.freeze_panes(2, 1)
    per_copy.hide_gridlines(2)
    per_copy.set_column(0, 0, 48)
    per_copy.write(1, 0, "Key" if t["step"] == "rubric" else "Worksheet", fmt)
    copies = list(
        dict.fromkeys(
            ", ".join(u["copies"]) for peer in peers.values() for u in peer["units"]
        )
    )
    positions = {copy: i for i, copy in enumerate(copies, 2)}
    for copy, pos in positions.items():
        per_copy.write(pos, 0, " / ".join(data["copyLabels"][code] for code in copy.split(", ")))
    for j, peer in enumerate(peers.values()):
        first = 1 + 3 * j
        per_copy.merge_range(
            0,
            first,
            0,
            first + 2,
            peer["name"],
            wb.add_format(
                {"bold": True, "bg_color": peer["color"], "font_color": "white"}
            ),
        )
        per_copy.write_row(
            1,
            first,
            [
                "INR",
                "Seconds",
                "Mean score / 5" if by_question else "Grading accuracy" if t["step"] == "grade" else "All criteria correct",
            ],
            fmt,
        )
        per_copy.set_column(first, first + 2, 18)
        for unit_index, u in enumerate(peer["units"], 1):
            i = positions[", ".join(u["copies"])]
            per_copy.write(i, first, u["cost"], money)
            per_copy.write(i, first + 1, u["time"], sec)
            if t["step"] == "grade":
                grade_ranges[peer["id"], u["member"]].write_accuracy(per_copy, i, first + 2, pct)
                continue
            if by_question:
                count, points = question_points([u])
                avg = points / count if count else ""
                if peer["id"] == t["id"]:
                    per_copy.write_formula(
                        i,
                        first + 2,
                        f"""=IFERROR(AVERAGEIF('Question reviews'!A:A,"{u["id"]}",'Question reviews'!G:G),"")""",
                        None,
                        avg,
                    )
                else:
                    per_copy.write(i, first + 2, avg)
                continue
            ready = all(k in u["answers"] for k in labels)
            result = (
                ("Yes" if all(u["answers"][k] for k in labels) else "No")
                if ready
                else "Unreviewed"
            )
            if peer["id"] == t["id"]:
                resolved = xl_rowcol_to_cell(unit_index, last + 1)
                correct = xl_rowcol_to_cell(unit_index, last + 2)
                per_copy.write_formula(
                    i,
                    first + 2,
                    f'=IF(Accuracy!{resolved}=0,"Unreviewed",IF(Accuracy!{correct}=1,"Yes","No"))',
                    None,
                    result,
                )
            else:
                per_copy.write(i, first + 2, result)
    summary = wb.get_worksheet_by_name("Run")
    if t["step"] == "grade":
        result = grade_ranges[t["id"]]
        model_row = list(peers).index(t["model"]) + 5
        for row, label, col, cache in ((10, "Questions compared", "D", result.paired),
                                       (11, "Absolute mark difference", "E", result.error)):
            summary.write(row, 0, label)
            summary.write_formula(row, 1, f"='Model comparison'!{col}{model_row}", None, cache)
        summary.write("A13", "Grading accuracy")
        result.write_accuracy(summary, 12, 1, pct)
        summary.write("A15", "Mean absolute difference (marks)")
        summary.write_formula("B15", '=IFERROR(B12/B11,"")', None, result.error / result.paired if result.paired else "")
        summary.write("A18", "Accuracy basis")
        summary.write("B18", "1 − total absolute difference / maximum marks on compared questions")
    elif by_question:
        n, points = question_points(units)
        summary.write("A11", "Questions scored")
        summary.write_formula("B11", "=COUNT('Question reviews'!G:G)", None, n)
        summary.write("A12", "Points earned")
        summary.write_formula("B12", "=SUM('Question reviews'!G:G)", None, points)
        summary.write("A13", data["steps"][t["step"]] + " accuracy")
        summary.write_formula(
            "B13", '=IFERROR(B12/(5*B11),"")', pct, points / (5 * n) if n else ""
        )
        summary.write("A15", "Mean question score / 5")
        summary.write_formula(
            "B15", '=IFERROR(B12/B11,"")', None, points / n if n else ""
        )
        summary.write("A18", "Accuracy basis")
        summary.write("B18", "Scored rubric questions" if t["step"] == "rubric" else "Scored transcription questions")
    else:
        scoring_range = "Accuracy!C2:" + xl_rowcol_to_cell(len(units), last)
        has_matrix = f'COUNTIF({scoring_range},"Yes")+COUNTIF({scoring_range},"No")>0'
        stage_n, stage_yes = scored(t, labels)
        any_answers = any(any(k in u["answers"] for k in labels) for u in units)
        legacy = [v[0] for v in t["legacy"].values() if v[0]]
        for row, idx, label_count, legacy_count in [
            (10, last + 1, stage_n, len(legacy)),
            (11, last + 2, stage_yes, legacy.count("Correct")),
        ]:
            ltr = xl_col_to_name(idx)
            verdicts = (
                ["Correct", "Minor error", "Major error", "Unusable"]
                if row == 10
                else ["Correct"]
            )
            old = "+".join(
                f'COUNTIF(Reviews!C2:C{len(units) + 1},"{label}")' for label in verdicts
            )
            summary.write_formula(
                row,
                1,
                f"=IF({has_matrix},SUM(Accuracy!{ltr}2:{ltr}{len(units) + 1}),{old})",
                None,
                label_count if any_answers else legacy_count,
            )
        checked, yes = (
            (stage_n, stage_yes)
            if any_answers
            else (len(legacy), legacy.count("Correct"))
        )
        summary.write_formula(
            "B13", '=IF(B11>0,B12/B11,"")', pct, yes / checked if checked else ""
        )
        prices = [u["cost"] for u in units if u["cost"] is not None]
        summary.write_formula(
            "B15",
            '=IF(AND(B11=B9,B12>0,ISNUMBER(B14)),B14/B12,"")',
            money,
            sum(prices) / yes if checked == len(units) == len(prices) and yes else "",
        )
        summary.write("A18", "Accuracy basis")
        summary.write_formula(
            "B18",
            f'=IF({has_matrix},"Step criteria","Overall verdicts")',
            None,
            "Step criteria" if any_answers else "Overall verdicts",
        )
    chartrow = 5 + len(peers)
    if markers:
        scatter.set_title({"name": "Mean cost vs mean time"})
        scatter.set_x_axis({"name": "Mean cost (INR)", "min": 0})
        scatter.set_y_axis({"name": "Mean time (seconds)", "min": 0})
        scatter.set_legend({"position": "bottom"})
        comp.insert_chart(chartrow, 0, scatter)
    metrics = wb.add_worksheet("Run charts")
    head(metrics, 0, ["Worksheet or key", "Cost INR", "Seconds"], [26, 19, 19])
    for i, u in enumerate(units, 1):
        metrics.write(
            i, 0, ("Key " + str(i)) if t["step"] == "rubric" else u["copyLabel"]
        )
        metrics.write(i, 1, u["cost"], money)
        metrics.write(i, 2, u["time"], sec)
    for col, what, color, cell, f in [
        (1, "Cost (INR)", "#C65B25", "E2", big_money),
        (2, "Time (s)", "#3478B6", "M2", big_time),
    ]:
        chart = wb.add_chart({"type": "column"})
        chart.add_series(
            {
                "name": what,
                "categories": ["Run charts", 1, 0, len(units), 0],
                "values": ["Run charts", 1, col, len(units), col],
                "fill": {"color": color},
                "border": {"none": True},
            }
        )
        chart.set_title(
            {"name": what + " per " + ("key" if t["step"] == "rubric" else "worksheet")}
        )
        chart.set_legend({"none": True})
        chart.set_size({"width": 476, "height": 245})
        metrics.insert_chart(cell, chart)
        target = 4 if col == 1 else 12
        metrics.write(15, target, "Average " + what)
        letter = xl_col_to_name(col)
        vals = [
            u["cost" if col == 1 else "time"]
            for u in units
            if u["cost" if col == 1 else "time"] is not None
        ]
        metrics.merge_range(16, target, 16, target + 3, "", f)
        metrics.write_formula(
            16,
            target,
            f'=IFERROR(AVERAGE({letter}2:{letter}{len(units) + 1}),"")',
            f,
            sum(vals) / len(vals) if vals else "",
        )
        metrics.set_row(16, 31)


def workbook_edits(book, tid, expected):
    from .lab_comparison import Rating

    if "Accuracy" not in book.sheetnames:
        return []
    base = book["Accuracy base"]
    sheet = book["Accuracy"]
    if (
        sheet.max_column > 12
        or sheet.max_row != len(expected) + 1
        or base.max_row != sheet.max_row
    ):
        raise ValueError("Keep the original accuracy sheet structure.")
    headers = next(base.values)
    width = len(headers)
    if not 3 <= width <= 10 or list(next(sheet.values))[:width] != list(headers):
        raise ValueError("Keep the exported accuracy criteria.")

    def read(ws):
        vals = {}
        for row in ws.iter_rows(min_row=2, max_col=width, values_only=True):
            if row[0] not in expected or row[0] in vals:
                raise ValueError("Invalid accuracy result ID.")
            vals[row[0]] = row[2:]
        return vals

    before = read(base)
    after = read(sheet)
    changes = []
    for aid, end in after.items():
        for label, a, b in zip(headers[2:], before[aid], end):
            values = {None: None, "": None, "Yes": True, "No": False}
            if a not in values or b not in values:
                raise ValueError("Use Yes, No or an empty accuracy cell.")
            if values[a] != values[b]:
                changes.append(
                    Rating(
                        trial=tid,
                        result=aid,
                        criterion=label,
                        previous=values[a],
                        value=values[b],
                    )
                )
    return changes
