"""Self-contained desktop benchmark reports from recorded batch evidence."""

import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import hashlib
from html import escape
import json
import math
from pathlib import Path
import re
import sqlite3
from statistics import median
from tempfile import NamedTemporaryFile
from time import monotonic, sleep

from batch_telemetry import BatchTelemetry, STEP_LABELS, TRACE_FILE, reported_usage
from backend.rubric_metrics import setup_section
from backend.desktop_pricing import ASTRA, ASTRA_RATES, REFERENCE, REFERENCE_RATES, token_usd


# Standard USD rates per million tokens (uncached input, cached input, output).
# Source links are included beside the assumptions in the exported report.
RATES = {
    REFERENCE: REFERENCE_RATES,
    ASTRA: ASTRA_RATES,
    "gpt-5.3-codex": (1.75, .175, 14),
    "gpt-5.4": (2.50, .25, 15),
    "gpt-5.4-mini": (.75, .075, 4.50),
}
INR_PER_USD = 92.31  # Federal Reserve H.10, 18 December 2026; fixed for comparisons.
LEGACY_FILES = {
    "heading": "heading", "heading-v2": "heading", "key-candidate": "key",
    "blind-transcript": "transcript", "evaluation": "grade",
}
CHART_LABELS = {"download": "Photo download", "heading": "Worksheet identification",
                "key": "Answer-key preparation", "transcript": "Handwriting transcription",
                "grade": "Grading and validation", "sync": "Backend sync"}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def legacy_steps(directory):
    """Recover only fields actually present in retained events and worker logs."""
    rows = []
    for path in directory.rglob("*.events.jsonl"):
        name = path.name.removesuffix(".events.jsonl")
        stage = LEGACY_FILES.get(name)
        if stage is None:
            continue
        elapsed = None
        log = path.parent / "runner.log"
        if log.is_file():
            match = re.search(rf"^{re.escape(name)}\.(?:json|txt): ([\d.]+)s$",
                              log.read_text(encoding="utf-8", errors="replace"), re.MULTILINE)
            if match:
                elapsed = float(match[1])
        rows.append({"stage": stage, "state": "historical", "elapsed": elapsed,
                     "model_called": 1, **(reported_usage(path) or {})})
    return rows


def workload_id(directory):
    """Same input PDFs and ordered page bytes across batches share this label."""
    path = directory / "batch.sqlite3"
    if not path.is_file():
        return None
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            pairs = db.execute("SELECT key_hash,input_hash FROM submissions ORDER BY key_hash,input_hash").fetchall()
    except sqlite3.Error:
        return None
    if pairs and all(key and inputs for key, inputs in pairs):
        return hashlib.sha256(json.dumps(pairs).encode()).hexdigest()[:10]
    return None


def metrics(rows):
    observed = [r for r in rows if r.get("input_tokens") is not None]
    durations = sorted(r["elapsed"] for r in rows if r["elapsed"] is not None)
    return dict(calls=sum(r["model_called"] for r in rows), observed=len(observed),
                inputs=sum(r["input_tokens"] for r in observed),
                cached=sum(r["cached_input_tokens"] or 0 for r in observed),
                outputs=sum(r["output_tokens"] for r in observed),
                reused=sum(r["state"] == "reused" for r in rows),
                failed=sum(r["state"] in ("failed", "interrupted") for r in rows),
                measured=len(durations), count=len(rows),
                seconds=sum(durations) if durations else None,
                median=median(durations) if durations else None,
                p95=durations[math.ceil(.95 * len(durations)) - 1] if durations else None)


def collect(directory):
    summary = read_json(directory / "summary.json")
    model, trace = BatchTelemetry(directory / TRACE_FILE).snapshot()
    if (directory / TRACE_FILE).exists() and not trace:
        return None
    runs = [r for r in trace if r["stage"] == "run"]
    if runs and runs[-1]["state"] == "running":
        return None
    if not (runs or summary):
        return None
    if runs:
        rows = [r for r in trace if r["stage"] != "run"]
        last = runs[-1]
        date = datetime.fromtimestamp(last["started"], timezone.utc).isoformat(timespec="seconds")
        wall = metrics(runs)["seconds"]
        wall_complete = all(r["elapsed"] is not None for r in runs)
    else:
        rows = legacy_steps(directory)
        date = summary.get("updated_at", "")
        wall = summary.get("elapsed_seconds_this_run")
        wall_complete = False
    stages = stage_metrics(rows)
    sessions = []
    if len(runs) > 1:
        for row in trace:
            if row["stage"] == "run":
                sessions.append({"wall": row["elapsed"], "steps": [], "state": row["state"]})
            elif sessions:
                sessions[-1]["steps"].append(row)
        for session in sessions:
            session["stages"] = stage_metrics(session.pop("steps"))
    counts = summary.get("counts", {})
    evaluated = [s for s in summary.get("submissions", []) if s["state"] == "EVALUATED"]
    return dict(batch=directory.name, model=model or ("Codex default" if runs else "Unrecorded"),
                date=date, wall=wall, wall_complete=wall_complete, legacy=not runs,
                status=runs[-1]["state"] if runs else "historical", invocations=len(runs),
                teacher_rubrics=read_json(directory / "teacher-rubrics.json") or [],
                counts=counts, review=sum(bool(s.get("review_required")) for s in evaluated),
                unknown_review=sum(s.get("review_required") is None for s in evaluated),
                retries=sum(max(0, s["attempts"]-1) for s in summary.get("submissions", [])),
                settings=(last.get("detail") if runs else None), sessions=sessions,
                workload=workload_id(directory), all=metrics(rows), stages=stages)


def token_cost(m, rates):
    if not m["observed"]:
        return None
    return token_usd(m["inputs"], m["cached"], m["outputs"], rates)


def fmt(value, spec=",.0f"):
    return "—" if value is None else format(value, spec)


def seconds(value):
    return "—" if value is None else f"{value:,.1f} s"


def inr(usd_value):
    return "—" if usd_value is None else f"₹{usd_value * INR_PER_USD:,.2f}"


def stage_metrics(rows):
    return {s: metrics(matches) for s in CHART_LABELS
            if (matches := [row for row in rows if row["stage"] == s])}


def available_sum(values):
    values = [v for v in values if v is not None]
    return sum(values) if values else None


def chart_step_data(runs):
    """Sum recorded cost in USD and worker seconds, retaining missing observations."""
    data = []
    for stage, label in CHART_LABELS.items():
        costs, times = [], []
        partial_cost = partial_time = False
        for run in runs:
            m = run["stages"].get(stage)
            if m is None:
                continue
            cost = token_cost(m, RATES.get(run["model"], RATES[REFERENCE]))
            if m["calls"] == 0 and not m["failed"] and not run["legacy"]:
                cost = 0.0
            costs.append(cost)
            times.append(m["seconds"])
            partial_cost |= cost is None or m["observed"] < m["calls"]
            partial_time |= m["measured"] < m["count"]
        if costs:
            data.append((label, available_sum(costs), available_sum(times), partial_cost, partial_time, None))
    return data


def paired_chart(data, time_title):
    """Two zero-based scales keep unlike units separate while aligning each row."""
    if not data:
        return "<p>No step measurements available.</p>"
    maxima = [max((r[col] or 0 for r in data), default=0) for col in (1, 2)]
    body = []
    for label, cost, elapsed, part_cost, part_time, target in data:
        title = escape(label)
        if target:
            title = f'<a href="#{escape(target, quote=True)}">{title}</a>'
        cells = []
        for value, maximum, partial, kind in zip((cost, elapsed), maxima, (part_cost, part_time), ("cost","time")):
            if value is None:
                cells.append("<div class='measure missing'>Unrecorded</div>")
                continue
            width = 100 * value / maximum if maximum else 0
            amount = inr(value) if kind == "cost" else seconds(value)
            cells.append(f"<div class='measure {kind}'><span class='track'><i style='width:{width:.4f}%'></i></span>"
                         f"<b>{amount}{' *' if partial else ''}</b></div>")
        body.append(f"<div class='chartrow'><span class='rowname'>{title}</span>{''.join(cells)}</div>")
    return ("<div class='chart'><div class='charthead'><span></span><span class='costkey'>Estimated cost · INR</span>"
            f"<span class='timekey'>{escape(time_title)} · seconds</span></div>{''.join(body)}</div>")


def table(headers, rows, caption):
    head = "".join(f"<th scope='col'>{escape(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in row) + "</tr>" for row in rows)
    return f"<div class='scroll'><table aria-label='{escape(caption)}'><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f4f5f0;color:#193635;font:16px/1.5 'Segoe UI',Arial,sans-serif}
main{max-width:1410px;margin:auto;padding:38px clamp(16px,4vw,66px) 70px}header{border-top:6px solid #21725c;padding-top:18px}
h1,h2,p{margin:0}h1{font:500 clamp(34px,5vw,64px)/1.12 Georgia,serif;letter-spacing:-.035em}h2{font:500 32px/1.25 Georgia,serif}
section{margin-top:32px}p{max-width:100ch;margin:.6em 0;color:#465c57}.meta,small{color:#53665f;font-size:14px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));gap:20px;padding:20px 0;border-block:1px solid #bdccc1;margin:22px 0}
.kpis strong{display:block;font-size:30px;letter-spacing:-.04em}.kpis span{color:#53665f}
.scroll{overflow:auto;margin:15px 0}table{border-collapse:collapse;width:100%;font-size:14px;font-variant-numeric:tabular-nums}
th,td{padding:10px 9px;text-align:right;border-bottom:1px solid #d2dbd2}th{background:#e1eae2;color:#315248;font-weight:600}td:first-child,th:first-child{text-align:left}
td{vertical-align:top}details{background:#fff;border:1px solid #d1dbd3;border-radius:8px;padding:16px 20px;margin:12px 0}
summary{font-size:18px;font-weight:650;cursor:pointer}.bar{display:flex;align-items:center;gap:12px;margin:8px 0}
.bar span{width:220px}.bar i{background:#38856e;display:inline-block;height:11px;border-radius:2px}.bar b{font-size:13px}
a{color:#17654e}button{float:right;color:#174c3e;background:white;border:1px solid #a3b6a9;border-radius:5px;padding:8px 14px;cursor:pointer}
.finding{font:500 clamp(20px,2.4vw,31px)/1.35 Georgia,serif;max-width:60ch;color:#214d40}
.scenario{padding:20px;background:#e5eee7;border-radius:8px}.inputs{display:flex;gap:16px;flex-wrap:wrap;align-items:end}
.inputs label{font-size:13px;color:#35554a}.inputs input,.inputs select{display:block;padding:8px;margin-top:4px;
border:1px solid #9cb7a8;border-radius:4px;font:inherit;background:white}.inputs input{width:110px}.scenario output{font-weight:650}
:root{--cost:#b54817;--time:#2461a4;--ink:#172c46}
body{background:#f6f8fb;color:var(--ink)}main{max-width:1350px;padding-top:24px}
header{border:0;border-radius:18px;padding:clamp(22px,4vw,48px);color:white;
background:radial-gradient(ellipse at 105% -30%,#326987 0%,transparent 56%),linear-gradient(105deg,#112039,#1b3555)}
header .meta,header p{color:#cee0ef}header button{background:#ffffff12;color:white;border-color:#ffffff55}
h1{font-family:'Segoe UI',Arial,sans-serif;font-weight:690;line-height:1.06;max-width:18ch;margin-top:18px}
h2{font-family:'Segoe UI',Arial,sans-serif;font-weight:670;letter-spacing:-.035em}
.kpis{margin:24px 0 0;padding:21px 0 0;border:0;border-top:1px solid #ffffff38}
.kpis span{color:#dbe7f2}.kpis strong{font-size:clamp(26px,3vw,42px);font-variant-numeric:tabular-nums}
.kpis div:first-child strong{color:#ffba83}.kpis div:nth-child(2) strong{color:#9cd4ff}
.takeaways{display:flex;gap:18px;flex-wrap:wrap;margin-top:18px}
.take{flex:1;min-width:210px;padding:15px 20px;border-left:4px solid var(--cost);background:#fff0e6;border-radius:0 10px 10px 0}
.take.time{background:#e6f1ff;border-color:var(--time)}.take small,.take span{display:block;color:#384e60}
.take strong{display:block;font-size:21px;letter-spacing:-.025em;margin:3px 0}
.chart{padding:16px clamp(10px,2vw,24px);margin:16px 0;background:white;border:1px solid #d8e1e9;border-radius:12px}
.charthead,.chartrow{display:grid;grid-template-columns:minmax(150px,1fr) repeat(2,minmax(140px,1.25fr));gap:24px;align-items:center}
.charthead{font-weight:700;font-size:13px;padding-bottom:8px}.costkey{color:var(--cost)}.timekey{color:var(--time)}
.chartrow{border-top:1px solid #e5ebf0;padding:11px 0}.rowname{font-weight:560;font-size:14px}
.rowname a{color:#244966;text-underline-offset:3px}.measure{display:flex;gap:8px;align-items:center;font-variant-numeric:tabular-nums}
.measure b{min-width:80px;text-align:right;font-size:14px}.track{flex:1;height:12px;background:#f4ede7;border-radius:3px;overflow:hidden}
.track i{display:block;height:100%;background:linear-gradient(90deg,#eb9a54,#c15124);border-radius:3px}
.time .track{background:#ebf1f8}.time .track i{background:linear-gradient(90deg,#65b7e6,#3471b5)}
.missing{color:#667480;font-size:13px}.batchbadges{display:inline-flex;gap:8px;margin-left:14px}
.batchbadges b{color:var(--cost);background:#fff0e6;padding:2px 8px;border-radius:5px;font-size:14px}
.batchbadges b+b{color:var(--time);background:#e6f1ff}details{scroll-margin-top:14px}
@media(max-width:720px){.charthead,.chartrow{grid-template-columns:1fr 1fr;gap:8px 14px}
.charthead>span:first-child{display:none}.rowname{grid-column:1/-1}.measure{gap:4px}.measure b{min-width:54px;font-size:12px}
.kpis{grid-template-columns:1fr 1fr}.take{min-width:0;flex-basis:100%}.batchbadges{margin-left:0}}
@media print{body{background:white}main{padding:0}button{display:none}.scroll{overflow:visible}table{font-size:9pt}
header,.chart,.take,.batchbadges{print-color-adjust:exact;-webkit-print-color-adjust:exact}
.chartrow,.take,.charthead{break-inside:avoid}details[open]{break-inside:auto}.charthead,.chartrow{gap:10px}
details{break-inside:avoid}thead{display:table-header-group}h2,summary{break-after:avoid}.bar i,th{print-color-adjust:exact}}
"""


def detail(run, index):
    stages, total = run["stages"], run["all"]
    model = run["model"]
    price_model = model if model in RATES else REFERENCE
    rates = RATES[price_model]
    basis = "Model rate" if model in RATES else "Reference rate"
    stage_rows = []
    for label, m in stages.items():
        stage_rows.append([STEP_LABELS[label], m["count"], m["reused"], m["failed"] if not run["legacy"] else "—",
                           f'{m["observed"]}/{m["calls"]}', fmt(m["inputs"]) if m["observed"] else "—",
                           fmt(m["cached"]) if m["observed"] else "—", fmt(m["outputs"]) if m["observed"] else "—",
                           seconds(m["seconds"]), f'{m["measured"]}/{m["count"]}',
                           seconds(m["median"]), seconds(m["p95"]),
                           inr(token_cost(m, rates))])
    stage_table = table(["Step", "Events", "Reused", "Failed / interrupted", "Metered / calls",
                         "Input", "Cached subset", "Output", "Worker time", "Timed / events", "Median", "P95",
                         f"{basis} INR"], stage_rows, "Step performance")
    counts = run["counts"]
    done = counts.get("EVALUATED", 0)
    costs = token_cost(total, rates)
    cost_per = inr(costs / done) if done and costs is not None else "—"
    stats = (f'{done} evaluated · {counts.get("FAILED",0)} failed · '
             f'{counts.get("QUEUED",0)+counts.get("PENDING",0)} pending · '
             f'{run["review"]} flagged copies · {run["retries"]} extra attempts'
             if counts else "Completion counts unavailable")
    if run["unknown_review"]:
        stats += f' · {run["unknown_review"]} review flags unavailable'
    usage = total["inputs"] + total["outputs"]
    share = []
    for stage, m in stages.items():
        if usage and m["observed"]:
            percent = 100 * (m["inputs"] + m["outputs"]) / usage
            share.append(f"<div class='bar'><span>{STEP_LABELS[stage]}</span><i style='width:{percent*.48:.2f}%'></i><b>{percent:.1f}%</b></div>")
    note = ("Legacy evidence covers retained Codex event files. Worker logs supply available task times. "
            "Wall time is the last invocation only. Earlier attempts or unlogged stages may be missing."
            if run["legacy"] else f'{run["invocations"]} invocation(s), including resumes. Timings cover recorded durations. '
            'An interrupted event may have an unknown duration or token count.')
    session_charts = []
    for idx, session in enumerate(run["sessions"], 1):
        data = chart_step_data([{**run, "stages": session["stages"]}])
        session_charts.append(f"<h4>Invocation {idx} · {escape(session['state'])} · {seconds(session['wall'])} elapsed</h4>"
                              + paired_chart(data, "Step time"))
    return f"""<details id="batch-{index}" {'open' if index == 0 else ''}><summary>{escape(model)} · {escape(run['date'][:16].replace('T',' '))} UTC
<span class="batchbadges"><b>{inr(costs)}</b> <b>{seconds(run['wall'])}</b></span></summary>
<p class='meta'>Batch {escape(run['batch'])} · Input set {escape(run['workload'] or 'unavailable')} · {escape(run['status'])}
 · {escape(run['settings'] or 'Worker settings unrecorded')}</p>
<p>{stats}. {cost_per} estimated per evaluated copy at the {basis.lower()}.</p>
{paired_chart(chart_step_data([run]), "Step time")}{''.join(session_charts)}
<h3>Step measurements</h3>{stage_table}<h3>Share of recorded tokens</h3>{''.join(share) or '<p>Token usage unavailable.</p>'}
<p>{note}</p><small>{basis} assumption per million tokens: ${rates[0]:g} input, ${rates[1]:g} cached input,
 ${rates[2]:g} output. <a href="https://developers.openai.com/api/docs/models/{price_model}">{price_model} price source</a>.
 Standard short-context estimate. The estimate covers uncached input, cache reads and output.
 Cache-write premiums, tools and subscription billing are excluded.</small></details>"""


def scenario(runs):
    options = []
    for run in runs:
        m = run["all"]
        done = run["counts"].get("EVALUATED", 0)
        if not done or not m["observed"]:
            continue
        rates = RATES.get(run["model"], RATES[REFERENCE])
        values = [done, m["inputs"] - m["cached"], m["cached"], m["outputs"],
                  *(round(rate * INR_PER_USD, 8) for rate in rates)]
        label = f'{run["model"]} · {run["date"][:10]} · {run["batch"][:8]}'
        options.append(f'<option value="{",".join(map(str, values))}">{escape(label)}</option>')
    if not options:
        return ""
    return """<section class="scenario"><h2>Budget a repeat run</h2>
<p>Project the recorded tokens per evaluated worksheet at a different volume or token price.
Rates are INR per million tokens. For unknown models the starting rates are the reference scenario.
This assumes the same workload and cache mix.</p><div class="inputs">
<label>Observed batch<select id="workload">""" + "".join(options) + """</select></label>
<label>Worksheets<input id="volume" type="number" min="1" step="1" value="1000"></label>
<label>Uncached input<input id="uncached" type="number" min="0" step="any"></label>
<label>Cached input<input id="cache" type="number" min="0" step="any"></label>
<label>Output<input id="out" type="number" min="0" step="any"></label></div><p><output id="projection" aria-live="polite"></output></p>
</section><script>(()=>{const field=id=>document.getElementById(id), select=field('workload'),
prices=['uncached','cache','out'].map(field), volume=field('volume');
function update(){const [n,input,cached,output]=select.value.split(',').map(Number);
const unit=[input,cached,output].reduce((sum,v,i)=>sum+v*prices[i].valueAsNumber,0)/n/1e6;
field('projection').textContent=Number.isFinite(unit)&&[volume,...prices].every(e=>e.value!==''&&e.validity.valid)
? '₹'+(unit*volume.valueAsNumber).toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2})+' projected · ₹'+unit.toFixed(4)+' per worksheet'
:'Enter a positive worksheet count and nonnegative prices.'}
function reset(){select.value.split(',').slice(4).forEach((v,i)=>prices[i].value=v);update()}
select.onchange=reset;[volume,...prices].forEach(e=>e.oninput=update);reset()})();</script>"""


def render(runs):
    runs = sorted(runs, key=lambda r: r["date"], reverse=True)
    known = {r["model"] for r in runs if r["model"] not in ("Unrecorded", "Codex default")}
    total = sum(r["all"]["inputs"] + r["all"]["outputs"] for r in runs)
    by_stage = Counter()
    for r in runs:
        for stage, m in r["stages"].items():
            by_stage[stage] += m["inputs"] + m["outputs"]
    finding = "No metered calls in the available batches."
    if total:
        top, quantity = by_stage.most_common(1)[0]
        finding = f'The “{STEP_LABELS[top]}” step accounted for {quantity/total:.0%} of recorded tokens ({quantity:,}).'
    if runs and not known:
        finding += " Model IDs were unavailable for these runs."
    copies = sum(r["counts"].get("EVALUATED", 0) for r in runs)
    batch_data = []
    for i, r in enumerate(runs):
        mix = chart_step_data([r])
        cost = available_sum(row[1] for row in mix)
        name = f'{r["date"][:16].replace("T"," ")} · {r["model"]} · {r["batch"][:8]}'
        batch_data.append((name, cost, r["wall"], any(row[3] for row in mix),
                           not r["wall_complete"], f"batch-{i}"))
    overall = chart_step_data(runs)
    cards = [(inr(available_sum(row[1] for row in batch_data)), "Estimated cost"),
             (seconds(available_sum(r["wall"] for r in runs)), "Summed batch wall time"),
             (f"{copies:,}", "Evaluated copies"), (f"{total:,}", "Recorded tokens")]
    takeaways = []
    for column, name, unit, color in [(1, "Highest estimated step cost", inr, "cost"),
                                      (2, "Most recorded worker time", seconds, "time")]:
        measured = [row for row in overall if row[column] is not None]
        if measured:
            leader = max(measured, key=lambda row: row[column])
            subtotal = sum(row[column] for row in measured)
            if subtotal > 0:
                takeaways.append(f"<div class='take {color}'><small>{name}</small><strong>{escape(leader[0])}</strong>"
                                 f"<span>{unit(leader[column])} · {leader[column]/subtotal:.0%} of the recorded total</span></div>")
    kpis = "".join(f"<div><strong>{value}</strong><span>{label}</span></div>" for value, label in cards)
    rows = []
    for r in runs:
        m = r["all"]
        count = r["counts"].get("EVALUATED")
        price = RATES.get(r["model"])
        rows.append([r["model"], r["date"][:16].replace("T"," "), r["workload"] or "—",
                     fmt(count), seconds(r["wall"]), fmt(m["inputs"]+m["outputs"]) if m["observed"] else "—",
                     fmt((m["inputs"]+m["outputs"])/count) if count and m["observed"] else "—",
                     inr(token_cost(m, price)) if price else "—", inr(token_cost(m, RATES[REFERENCE]))])
    comparison = table(["Model", "Run (UTC)", "Input set", "Evaluated", "Wall time", "Recorded tokens",
                        "Tokens / copy", "Model est. INR", "Reference INR"], rows, "Batch comparison")
    now = datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Worksheet evaluation benchmark</title><style>{STYLE}</style></head><body><main><header><button onclick="window.print()">Print / PDF</button>
<div class="meta">Aveti Learning Centres · {now}</div><h1>Worksheet evaluation benchmark</h1>
<p>{len(runs)} batches · {len(known)} named models · recorded usage</p><div class="kpis">{kpis}</div></header>
{setup_section([setup for r in runs for setup in r.get("teacher_rubrics", [])])}
<section><h2>Overall cost and time by step</h2>
<p>Estimated cost uses each recorded model’s rate when available and the reference rate otherwise.
Step time sums worker durations, including parallel work. An asterisk marks partial timing or metering.</p>
<div class="takeaways">{''.join(takeaways)}</div>{paired_chart(overall, "Worker time")}</section>
<section><h2>Cost and elapsed time by batch</h2>
<p>Select a batch label to see its steps. Historical wall times cover the last invocation saved for each batch.</p>
{paired_chart(batch_data, "Wall time")}</section>
<section><h2>Run comparison</h2>
<p>Match input sets before comparing models. The input set groups identical key and student-page bytes.
Check rotations, rubric versions, cache reuse, retries and worker concurrency when interpreting differences.</p>
{comparison}<p>All cost estimates use a fixed exchange rate of ₹{INR_PER_USD:.2f} per US dollar
(18 December 2026, <a href="https://www.federalreserve.gov/releases/h10/hist/dat00_in.htm">Federal Reserve H.10</a>).
Reference INR prices every measured workload at the same GPT-5.2-Codex rates. Model estimates require a known model and rate.
Usage and cost cover recorded calls only. Cached input is already included in input tokens.</p></section>
<section><h2>Inside each batch</h2><p>{finding} Worker time sums measured step durations. Parallel work can exceed elapsed wall time.
Median and P95 use timed events, including retries and reused steps. Review flags measure review demand; grading accuracy requires teacher reference marks.</p>
{''.join(detail(r,i) for i,r in enumerate(runs))}</section>{scenario(runs)}</main>
<script>document.querySelectorAll('.rowname a').forEach(a=>a.addEventListener('click',()=>{{document.getElementById(a.hash.slice(1)).open=true}}));
let previous=[];onbeforeprint=()=>{{previous=[...document.querySelectorAll('details')].map(d=>d.open);document.querySelectorAll('details').forEach(d=>d.open=true)}};
onafterprint=()=>document.querySelectorAll('details').forEach((d,i)=>d.open=previous[i]);</script></body></html>"""


def save_report(path, runs):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        tmp.write(render(runs))
    temp = Path(tmp.name)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def write_overview(root, path):
    from batch_runner import batch_lock
    # Serialize snapshot collection and publication if different batches finish together.
    deadline = monotonic() + 30
    while True:
        try:
            with batch_lock(root / "benchmark.lock"):
                runs = []
                for directory in sorted(root.iterdir()):
                    if directory.is_dir():
                        run = collect(directory)
                        if run is not None:
                            runs.append(run)
                save_report(path, runs)
            return
        except RuntimeError as exc:
            if str(exc) != "This batch is already running." or monotonic() >= deadline:
                raise
            sleep(.1)


def write_batch_report(directory):
    run = collect(directory)
    if run is not None:
        save_report(directory / "report.html", [run])
    from app_paths import DATA_ROOT
    if directory.parent == DATA_ROOT / "output" / "desktop-batches":
        write_overview(directory.parent, DATA_ROOT / "report.html")


if __name__ == "__main__":
    from app_paths import DATA_ROOT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batches", type=Path, default=DATA_ROOT / "output" / "desktop-batches")
    parser.add_argument("--output", type=Path, default=DATA_ROOT / "report.html")
    args = parser.parse_args()
    write_overview(args.batches.resolve(), args.output.resolve())
