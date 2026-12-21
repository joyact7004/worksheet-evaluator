"""Render a teacher-approved snapshot; all user-supplied content is escaped."""
from html import escape
from datetime import datetime, timezone


def render_report(detail, metadata):
    if detail['approval_status'] != 'APPROVED':
        raise ValueError('Only approved evaluations can be exported')
    def e(value):
        return escape(str(value or ''), quote=True)
    score, maximum = detail['final_score'], detail['max_score']
    pct = round(100 * score / maximum) if maximum else 0
    feedback = e(detail['final_remarks']).replace('\n', '<br>') or 'No additional remarks provided.'
    breakdown = ''
    marks = detail.get('final_question_marks')
    if marks is not None and detail.get('ai_raw_json', {}).get('items'):
        question_rows = ''.join(
            f'<tr><td>{e(item["question_id"])}</td><td>{marks[item["question_id"]]:g} / {item["max_marks"]:g}</td></tr>'
            for item in detail['ai_raw_json']['items']
        )
        breakdown = ('<section class="card"><h2>Question marks</h2><table><thead><tr>'
                     '<th>Question</th><th>Marks awarded</th></tr></thead><tbody>' + question_rows +
                     '</tbody></table></section>')
    generated = datetime.now(timezone.utc).strftime('%d %b %Y, %H:%M UTC')
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Worksheet report</title><style>
    *{{box-sizing:border-box}}body{{margin:0;background:#F5F5FA;color:#211D35;font:16px/1.55 Segoe UI,Arial,sans-serif}}.wrap{{max-width:900px;margin:40px auto;padding:0 20px}}.hero{{background:linear-gradient(125deg,#29213F,#5D46C6);color:white;border-radius:22px;padding:40px;box-shadow:0 16px 40px #29213F25}}.eyebrow{{text-transform:uppercase;letter-spacing:.16em;font-weight:700;font-size:12px;opacity:.8}}h1{{font-size:clamp(26px,5vw,40px);line-height:1.15;margin:14px 0}}.hero p{{margin:8px 0;color:#E5DFF8}}.grid{{display:grid;grid-template-columns:1fr 2fr;gap:20px;margin:20px 0}}.card{{background:white;border:1px solid #E4E1EE;border-radius:18px;padding:26px;box-shadow:0 5px 20px #29213F0d}}.score{{font-size:44px;font-weight:750;color:#5D46C6;line-height:1}}.score small{{font-size:21px;color:#666379}}.track{{height:10px;background:#EAE5FC;border-radius:10px;margin-top:20px}}.fill{{height:100%;width:{pct}%;background:#6D56D5;border-radius:10px}}h2{{font-size:18px;margin:0 0 14px}}.tag{{display:inline-block;background:#E7F5EF;color:#23664E;border-radius:20px;padding:5px 12px;font-size:12px;font-weight:700}}.foot{{color:#666379;font-size:12px;margin:24px 0}}@media(max-width:600px){{.grid{{grid-template-columns:1fr}}.hero{{padding:28px}}}}@media print{{body{{background:white}}.wrap{{margin:0 auto}}}}
    table{{width:100%;border-collapse:collapse}}th,td{{text-align:left;padding:10px 12px;border-bottom:1px solid #E4E1EE}}th{{background:#F5F5FA}}td:last-child,th:last-child{{text-align:right}}
    </style></head><body><main class="wrap"><header class="hero"><div class="eyebrow">ALC · Learning report</div><h1>{e(detail.get('worksheet_title'))}</h1><p>{e(metadata.get('student_name', 'Student'))} · {e(detail.get('subject'))}</p><span class="tag">Teacher approved</span></header><div class="grid"><section class="card"><h2>Final score</h2><div class="score">{score:g} <small>/ {maximum:g}</small></div><div class="track"><div class="fill"></div></div><p>{pct}% of available marks</p></section><section class="card"><h2>Teacher-approved feedback</h2><p>{feedback}</p></section></div>{breakdown}<section class="card"><h2>About this report</h2><p>The score and feedback above are the final result approved by the teacher. This report is a snapshot of the evaluation at approval.</p></section><p class="foot">Approved: {e(detail.get('approved_at'))} · Report generated: {generated} · Revision {e(detail.get('revision'))}</p></main></body></html>'''
