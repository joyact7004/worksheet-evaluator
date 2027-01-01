"""Attribution of shared rubric-generation attempts to published versions and benchmark reports."""
from datetime import datetime, timedelta, timezone
from html import escape
import json
import math
import os


def exchange_rate():
    rate = float(os.getenv("LAB_INR_PER_USD", "92.31"))
    if not math.isfinite(rate) or rate <= 0:
        raise ValueError("LAB_INR_PER_USD must be a positive finite rate.")
    return rate


def set_origin(conn, test_id, origin, source_key=None):
    conn.execute("""INSERT INTO school_rubric_draft_origin(test_id,origin,source_key) VALUES(?,?,?)
        ON CONFLICT(test_id) DO UPDATE SET origin=excluded.origin,source_key=excluded.source_key""",
        (test_id, origin, source_key))


def freeze(conn, key_id, test_id):
    draft = conn.execute("SELECT * FROM school_rubric_draft_origin WHERE test_id=?", (test_id,)).fetchone()
    origin = draft["origin"] if draft else "Previously saved rubric"
    unknown = not draft
    ids = {r["id"] for r in conn.execute("SELECT id FROM school_rubric_generations WHERE test_id=?", (test_id,))}
    if draft and draft["source_key"]:
        source = conn.execute("SELECT history_unknown,event_ids FROM school_rubric_version_metrics WHERE key_id=?",
                              (draft["source_key"],)).fetchone()
        unknown = not source or bool(source["history_unknown"])
        if source:
            ids.update(json.loads(source["event_ids"]))
    conn.execute("INSERT INTO school_rubric_version_metrics VALUES(?,?,?,?)",
                 (key_id, origin, int(unknown), json.dumps(sorted(ids))))


def recorded_setup(conn, key_id, center):
    row = conn.execute("""SELECT t.title,m.origin,m.history_unknown,m.event_ids FROM school_test_versions v
        JOIN school_tests t ON t.id=v.test_id JOIN school_courses c ON c.id=t.course_id
        JOIN school_sections s ON s.class_id=c.class_id LEFT JOIN school_rubric_version_metrics m ON m.key_id=v.key_id
        WHERE v.key_id=? AND s.center_id=?""", (key_id, center)).fetchone()
    if not row:
        return None
    events = []
    ids = json.loads(row["event_ids"] or "[]")
    if ids:
        placeholders = ",".join("?" for _ in ids)
        for event in conn.execute(f"""SELECT id,model,started_at,status,fx,elapsed,provider_seconds,provider,
                generation_id,usage_json FROM school_rubric_generations WHERE id IN ({placeholders}) ORDER BY started_at,id""", ids):
            event = dict(event)
            event["usage"] = json.loads(event.pop("usage_json") or "null") or {}
            if event["status"] == "running" and datetime.fromisoformat(event["started_at"]) < datetime.now(timezone.utc)-timedelta(minutes=20):
                event["status"] = "completion unconfirmed"
            events.append(event)
    return {"key_id":key_id, "title":row["title"], "origin":row["origin"] or "Previously saved rubric",
            "history_unknown":row["event_ids"] is None or bool(row["history_unknown"]), "events":events}


def event_inr(event):
    cost = (event.get("usage") or {}).get("cost")
    return cost * event["fx"] if isinstance(cost, (int,float)) and math.isfinite(cost) else None


def benchmark_inr(event):
    if event.get("provider") == "Desktop Codex":
        estimate = (event.get("usage") or {}).get("estimated_usd")
        return None if estimate is None else estimate * event["fx"]
    return event_inr(event)


def inr_text(amount):
    if amount is None:
        return "Unavailable"
    if 0 < abs(amount) < 0.0001:
        return f"{amount:.4g}"
    return f"{amount:,.4f}"


def metric_table(events):
    headings = ["Stage / model","Started (IST)","Status","Input tokens","Output tokens","Total tokens","Elapsed (s)","Provider (s)","Cost (₹)"]
    def number(n, precision=0):
        return f"{n:,.{precision}f}" if isinstance(n,(float,int)) and math.isfinite(n) else "Unavailable"
    rows = []
    for e in events:
        usage = e.get("usage") or {}
        when = datetime.fromisoformat(e["started_at"]).astimezone(timezone(timedelta(hours=5,minutes=30)))
        values = [e.get("stage","Teacher rubric")+" · "+e["model"],when.strftime("%d %b %Y %H:%M:%S"),e["status"],
                  number(usage.get("prompt_tokens")),number(usage.get("completion_tokens")),number(usage.get("total_tokens")),
                  number(e.get("elapsed"),2),number(e.get("provider_seconds"),2),inr_text(event_inr(e))]
        rows.append("<tr>"+"".join("<td>"+escape(x)+"</td>" for x in values)+"</tr>")
    return ('<div class="scroll"><table><thead><tr>'+''.join("<th>"+x+"</th>" for x in headings)
            +'</tr></thead><tbody>'+''.join(rows)+'</tbody></table></div>')


def setup_section(setups):
    if not setups:
        return ""
    unique = {e["id"]:e for setup in setups for e in setup["events"]}
    events = sorted(unique.values(),key=lambda e:(e["started_at"],e["id"]))
    costs = [event_inr(e) for e in events]
    known = [c for c in costs if c is not None]
    incomplete = any(s["history_unknown"] for s in setups) or len(known) != len(events)
    amount = f"₹{sum(known):,.4f}" if known or not incomplete else "Unavailable"
    durations = [e["elapsed"] for e in events if e.get("elapsed") is not None]
    elapsed = f"{sum(durations):,.2f} s" if durations or not incomplete and not events else "Unavailable"
    titles = ", ".join(sorted({setup["title"] for setup in setups}))
    warning = " Some generation measurements are unavailable." if incomplete or len(durations)!=len(events) else ""
    return ('<section><h2>Teacher rubric setup</h2><p>'+escape(titles)+'</p><p><strong>'+amount+' recorded · '
            +elapsed+' measured</strong> · '+str(len(events))+' recorded preparation '+('attempt. ' if len(events)==1 else 'attempts. ')
            +'Each shared attempt appears once. Reuse adds ₹0 in model charges. Setup occurred before evaluation and is excluded from evaluation wall time.'
            +warning+'</p>'+(metric_table(events) if events else '')+'</section>')
