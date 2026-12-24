"""Render a teacher-approved snapshot; all user-supplied content is escaped."""
from datetime import datetime, timezone
from html import escape

from .report_data import report_questions


def e(value):
    return escape(str(value if value is not None else ''), quote=True)


STATUS = {
    'correct': ('✓', 'Correct'),
    'incorrect': ('×', 'Incorrect'),
    'partial': ('◐', 'Partially correct'),
    'unavailable': ('—', 'Marks unavailable'),
}


def render_question(question):
    status = question['status']
    icon, label = STATUS[status]
    final = question['final_marks']
    marks = f'{final:g} / {question["max_marks"]:g}' if final is not None else '—'
    summary = question['question_summary']
    title = f'<span class="question-text">{e(summary)}</span>' if summary else ''
    feedback = ''
    if question.get('feedback_source') == 'teacher':
        feedback = f'<section class="explanation"><h3>Teacher feedback</h3><p>{e(question["feedback"])}</p></section>'
    elif status in ('incorrect', 'partial'):
        explanation = question['feedback'] or 'Compare your answer with the expected answer.'
        heading = 'Why marks were lost' if status == 'partial' else 'Why this answer was marked incorrect'
        feedback = f'<section class="explanation"><h3>{heading}</h3><p>{e(explanation)}</p></section>'
    return f'''<details class="question {status}">
        <summary><span class="status-icon" aria-hidden="true">{icon}</span>
            <span class="question-heading"><span class="question-id">Question {e(question['question_id'])}</span>
            {title}<span class="status-text">{label}</span></span>
            <span class="marks">{marks}</span><span class="chevron" aria-hidden="true"></span>
        </summary>
        <div class="question-body"><div class="answers">
            <section class="answer"><h3>Your answer</h3><p>{e(question['student_answer']) or 'No answer recorded.'}</p></section>
            <section class="answer expected"><h3>Expected answer</h3><p>{e(question['expected_answer']) or 'No expected answer recorded.'}</p></section>
            </div>{feedback}</div>
        </details>'''


def render_report(detail, metadata):
    if detail['approval_status'] != 'APPROVED':
        raise ValueError('Only approved evaluations can be exported')
    score, maximum = detail['final_score'], detail['max_score']
    pct = round(100 * score / maximum) if maximum else 0
    feedback = e(detail['final_remarks']) or 'No additional remarks provided.'
    questions = report_questions(detail.get('ai_raw_json') or {}, detail.get('final_question_marks'),
                                 detail.get('question_summaries'), detail.get('final_question_feedback'))
    breakdown = ''
    controls = ''
    if questions:
        counts = ''.join(f'<span class="count {status}">{sum(q["status"] == status for q in questions)} {label.lower()}</span>'
                         for status, (_, label) in STATUS.items() if any(q['status'] == status for q in questions))
        breakdown = f'''<section class="card review"><div class="review-heading"><div><h2>Question-by-question feedback</h2>
            <p class="hint">Select a question to see your answer and the expected answer.</p></div>
            <div class="actions"><button type="button" id="expand">Expand all</button><button type="button" id="collapse">Collapse all</button><button type="button" id="print">Print report</button></div></div>
            <div class="counts">{counts}</div>{''.join(render_question(q) for q in questions)}</section>'''
        controls = '''<script>
            const questions = document.querySelectorAll('details.question');
            document.getElementById('expand').onclick = () => questions.forEach(q => q.open = true);
            document.getElementById('collapse').onclick = () => questions.forEach(q => q.open = false);
            document.getElementById('print').onclick = () => window.print();
            let printState = [];
            window.addEventListener('beforeprint', () => {
                printState = Array.from(questions, q => q.open);
                questions.forEach(q => q.open = true);
            });
            window.addEventListener('afterprint', () => questions.forEach((q, i) => q.open = printState[i]));
        </script>'''
    generated = datetime.now(timezone.utc).strftime('%d %b %Y, %H:%M UTC')
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Worksheet report</title><style>
    *{{box-sizing:border-box}}body{{margin:0;background:#F5F5FA;color:#211D35;font:16px/1.55 Segoe UI,Arial,sans-serif}}
    .wrap{{max-width:900px;margin:40px auto;padding:0 20px}}
    .hero{{background:linear-gradient(125deg,#29213F,#5D46C6);color:white;border-radius:22px;padding:40px;box-shadow:0 16px 40px #29213F25}}
    .eyebrow{{text-transform:uppercase;letter-spacing:.16em;font-weight:700;font-size:12px;opacity:.8}}
    h1{{font-size:clamp(26px,5vw,40px);line-height:1.15;margin:14px 0;overflow-wrap:anywhere}}
    .hero p{{margin:8px 0;color:#E5DFF8;overflow-wrap:anywhere}}
    .grid{{display:grid;grid-template-columns:1fr 2fr;gap:20px;margin:20px 0}}
    .card{{min-width:0;background:white;border:1px solid #E4E1EE;border-radius:18px;padding:26px;box-shadow:0 5px 20px #29213F0d}}
    .score{{font-size:44px;font-weight:750;color:#5D46C6;line-height:1}}.score small{{font-size:21px;color:#666379}}
    .track{{height:10px;background:#EAE5FC;border-radius:10px;margin-top:20px}}.fill{{height:100%;width:{pct}%;background:#6D56D5;border-radius:10px}}
    h2{{font-size:18px;margin:0 0 14px}}.tag{{display:inline-block;background:#E7F5EF;color:#23664E;border-radius:20px;padding:5px 12px;font-size:12px;font-weight:700}}
    .remarks{{white-space:pre-wrap;overflow-wrap:anywhere}}.foot{{color:#666379;font-size:12px;margin:24px 0}}
    .review-heading{{display:flex;justify-content:space-between;align-items:flex-start;gap:16px;flex-wrap:wrap}}
    .review-heading h2{{margin-bottom:4px;font-size:22px}}.hint{{color:#666379;font-size:14px;margin:0 0 14px}}
    .actions{{display:flex;gap:8px;flex-wrap:wrap}}button{{font-family:inherit;font-size:13px;font-weight:600;color:#5140A7;background:#F5F2FF;border:1px solid #E1DAFA;border-radius:8px;padding:8px 12px;cursor:pointer}}
    button:hover{{background:#EAE4FF}}button:focus-visible,summary:focus-visible{{outline:3px solid #7660D5;outline-offset:-3px}}
    .counts{{display:flex;flex-wrap:wrap;gap:8px;margin:4px 0 20px}}
    .correct{{--status:#18764A;--tint:#E6F5EC}}.incorrect{{--status:#AD263C;--tint:#FDECEF}}
    .partial{{--status:#875400;--tint:#FFF1D7}}.unavailable{{--status:#625E74;--tint:#F1EFF6}}
    .count{{color:var(--status);background:var(--tint);padding:4px 12px;border-radius:20px;font-size:13px;font-weight:650}}
    .question{{border:1px solid #E4E1EE;border-radius:12px;margin:10px 0;overflow:hidden}}
    .question summary{{list-style:none;cursor:pointer;display:grid;grid-template-columns:36px minmax(0,1fr) auto 12px;align-items:center;gap:12px;padding:15px 16px}}
    .question summary::-webkit-details-marker{{display:none}}.question summary:hover{{background:#FAF9FD}}
    .status-icon{{display:grid;place-items:center;width:34px;height:34px;border-radius:50%;background:var(--tint);color:var(--status);font-size:23px;font-weight:750;line-height:1}}
    .question-heading{{display:flex;flex-direction:column;gap:2px;overflow-wrap:anywhere}}.question-id{{font-size:13px;color:#666379;font-weight:650}}.question-text{{font-weight:650;line-height:1.35}}
    .status-text{{font-size:13px;font-weight:650;color:var(--status)}}.marks{{font-size:14px;white-space:nowrap;font-weight:750;color:var(--status)}}
    .chevron{{width:8px;height:8px;border-right:2px solid #776F89;border-bottom:2px solid #776F89;transform:rotate(45deg);margin-top:-4px}}
    .question[open] .chevron{{transform:rotate(225deg);margin-top:4px}}.question[open] summary{{background:#FAF9FD; border-bottom:1px solid #E4E1EE}}
    .question-body{{padding:18px}}.answers{{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:12px}}
    .answer,.explanation{{border-radius:10px;padding:14px 16px;background:#F6F5FA}}.answer.expected{{background:#EEF5F1}}
    .answer h3,.explanation h3{{margin:0 0 7px;font-size:13px;font-weight:750;color:#514B63}}
    .answer p,.explanation p{{margin:0;white-space:pre-wrap;overflow-wrap:anywhere}}
    .explanation{{margin-top:12px;background:var(--tint);border-left:3px solid var(--status)}}.explanation h3{{color:var(--status)}}
    @media(max-width:600px){{.wrap{{margin:16px auto;padding:0 12px}}.grid{{grid-template-columns:1fr;gap:12px;margin:12px 0}}.hero{{padding:24px}}.card{{padding:18px}}.answers{{grid-template-columns:1fr}}.question summary{{grid-template-columns:30px minmax(0,1fr) auto 10px;gap:8px;padding:12px 10px}}.question-body{{padding:12px}}.status-icon{{width:28px;height:28px;font-size:19px}}}}
    @media print{{body{{background:white}}.wrap{{margin:0 auto;padding:0}}.actions,.chevron{{display:none}}.hero,.card{{box-shadow:none}}.question{{break-inside:avoid}}.hero,.status-icon,.count,.answer,.explanation{{print-color-adjust:exact;-webkit-print-color-adjust:exact}}}}
    </style></head><body><main class="wrap"><header class="hero"><div class="eyebrow">ALC · Learning report</div><h1>{e(detail.get('worksheet_title'))}</h1><p>{e(metadata.get('student_name', 'Student'))} · {e(detail.get('subject'))}</p><span class="tag">Teacher approved</span></header>
    <div class="grid"><section class="card"><h2>Final score</h2><div class="score">{score:g} <small>/ {maximum:g}</small></div><div class="track"><div class="fill"></div></div><p>{pct}% of available marks</p></section><section class="card"><h2>Teacher-approved feedback</h2><p class="remarks">{feedback}</p></section></div>
    {breakdown}<p class="foot">Approved: {e(detail.get('approved_at'))} · Report generated: {generated} · Revision {e(detail.get('revision'))}</p></main>{controls}</body></html>'''
