"""Add the same stage-specific reviews and model comparison to an existing run workbook."""

from xlsxwriter.utility import xl_col_to_name, xl_rowcol_to_cell


def scored(trial, labels):
    complete = [u for u in trial["units"] if all(k in u["answers"] for k in labels)]
    return len(complete), sum(all(u["answers"][k] for k in labels) for u in complete)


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
            "font_color": "#15385A",
            "bg_color": "#E7F1FA",
            "num_format": '"₹"0.0000',
        }
    )
    big_time = wb.add_format(
        {
            "font_size": 19,
            "bold": True,
            "font_color": "#145E4D",
            "bg_color": "#E5F4EE",
            "num_format": "0.00",
        }
    )

    def head(sheet, row, names, widths):
        sheet.write_row(row, 0, names, fmt)
        sheet.set_row(row, 34)
        sheet.hide_gridlines(2)
        for i, w in enumerate(widths):
            sheet.set_column(i, i, w)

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
            {True: "Yes", False: "No", None: ""}[u["answers"].get(k)] for k in labels
        ]
        ids = [u["id"], ", ".join(u["copies"])]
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
        "Same inputs · latest completed run of each model, plus the exported run. Edit this run on Accuracy.",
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
    head(comp, 3, cols, [24, 35, 10, 12, 10, 17, 18, 17, 16])
    peers = {}
    for v in data["trials"]:
        if (v["step"], v["group"]) != (t["step"], t["group"]):
            continue
        if v["model"] not in peers or all(
            u["status"] not in ("running", "queued") for u in v["units"]
        ):
            peers[v["model"]] = v
    peers[t["model"]] = t
    scatter = wb.add_chart({"type": "scatter", "subtype": "straight_with_markers"})
    series = 0
    for i, v in enumerate(peers.values(), 4):
        us = v["units"]
        n, yes = scored(v, labels)
        size = len(us)
        excel = i + 1
        comp.write_row(i, 0, [v["name"], v["id"], size, n, yes])
        if v["id"] == t["id"]:
            for idx, column, cached in [(3, last + 1, n), (4, last + 2, yes)]:
                col = xl_col_to_name(column)
                comp.write_formula(
                    i, idx, f"=SUM(Accuracy!{col}2:{col}{size + 1})", None, cached
                )
        comp.write_formula(
            i, 5, f'=IF(D{excel}=0,"",E{excel}/D{excel})', pct, yes / n if n else ""
        )
        complete = all(u["status"] not in ("queued", "running") for u in us)
        for j, k, f in [(6, "cost", money), (7, "time", sec)]:
            vals = [u[k] for u in us if u[k] is not None]
            if len(vals) == size and vals:
                comp.write_number(i, j, sum(vals) / size, f)
            else:
                complete = False
        comp.write_formula(i, 8, f"=D{excel}/C{excel}", pct, n / size if size else 0)
        if complete:
            scatter.add_series(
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
                }
            )
            series += 1
    per_copy = wb.add_worksheet("By worksheet")
    per_copy.freeze_panes(2, 1)
    per_copy.hide_gridlines(2)
    per_copy.set_column(0, 0, 20)
    per_copy.write(1, 0, "Key" if t["step"] == "rubric" else "Worksheet", fmt)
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
        per_copy.write_row(1, first, ["INR", "Seconds", "All criteria correct"], fmt)
        per_copy.set_column(first, first + 2, 18)
        for i, u in enumerate(peer["units"], 2):
            if j == 0:
                per_copy.write(
                    i,
                    0,
                    "Key " + str(i - 1)
                    if t["step"] == "rubric"
                    else ", ".join(u["copies"]),
                )
            per_copy.write(i, first, u["cost"], money)
            per_copy.write(i, first + 1, u["time"], sec)
            ready = all(k in u["answers"] for k in labels)
            result = (
                ("Yes" if all(u["answers"][k] for k in labels) else "No")
                if ready
                else "Unreviewed"
            )
            if peer["id"] == t["id"]:
                resolved = xl_rowcol_to_cell(i - 1, last + 1)
                correct = xl_rowcol_to_cell(i - 1, last + 2)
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
        (stage_n, stage_yes) if any_answers else (len(legacy), legacy.count("Correct"))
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
    if series:
        scatter.set_title({"name": "Mean cost vs mean time"})
        scatter.set_x_axis({"name": "Mean cost (INR)", "min": 0})
        scatter.set_y_axis({"name": "Mean time (seconds)", "min": 0})
        scatter.set_legend({"position": "bottom"})
        comp.insert_chart(chartrow, 0, scatter)
    metrics = wb.add_worksheet("Run charts")
    head(metrics, 0, ["Worksheet or key", "Cost INR", "Seconds"], [26, 19, 19])
    for i, u in enumerate(units, 1):
        metrics.write(
            i, 0, ("Key " + str(i)) if t["step"] == "rubric" else ", ".join(u["copies"])
        )
        metrics.write(i, 1, u["cost"], money)
        metrics.write(i, 2, u["time"], sec)
    for col, what, color, cell, f in [
        (1, "Cost (INR)", "#2969B1", "E2", big_money),
        (2, "Time (s)", "#23836C", "M2", big_time),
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
