'use strict';
const $ = (id) => document.getElementById(id),
  payload = JSON.parse($('report-payload').textContent);
const template = document.documentElement.cloneNode(true),
  query = new URLSearchParams(location.search);
const online = !payload.data,
  bid = online ? query.get('batch') : payload.data.batch;
const endpoint = '/lab/api/batches/' + encodeURIComponent(bid) + '/comparison';
let data,
  step,
  group,
  current,
  saving = false;
const preferred = new Map(),
  addedQuestions = new Map(),
  changes = new Map(),
  urls = new Set();
let responseMode = query.get('view')==='responses' || payload.responseView?.active === true;
const responseSelections = {...payload.responseView?.selections};
const el = (tag, text, cls) => {
  const e = document.createElement(tag);
  if (text != null) e.textContent = text;
  if (cls) e.className = cls;
  return e;
};
const svg = (tag, attrs = {}, text) => {
  const e = document.createElementNS('http://www.w3.org/2000/svg', tag);
  Object.entries(attrs).forEach(([a, v]) => e.setAttribute(a, v));
  if (text != null) e.textContent = text;
  return e;
};
function note(text) {
  $('msg').textContent = text;
}
function guard(fn) {
  return async (...args) => {
    try {
      await fn(...args);
    } catch (e) {
      note(e.message);
    }
  };
}
async function request(path, body) {
  const token = sessionStorage.getItem('alc.lab.token');
  if (!token) throw Error('Open the report from your signed-in Worksheet Lab.');
  const r = await fetch(path, {
    method: body ? 'PUT' : 'GET',
    cache: 'no-store',
    headers: { Authorization: 'Bearer ' + token, ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) {
    let msg;
    try {
      msg = (await r.json()).detail;
    } catch {}
    throw Error(typeof msg === 'string' ? msg : 'Request failed (' + r.status + ').');
  }
  return r.json();
}
const fieldKey = (t, u, k) => JSON.stringify([t.id, u.id, k]);
function answer(t, u, k) {
  const cell = changes.get(fieldKey(t, u, k));
  return cell ? cell.value : (u.answers[k] ?? null);
}
const done = (t) => t.units.length > 0 && t.units.every((u) => !['running', 'queued'].includes(u.status));
const usesQuestionScores = step => step === 'transcribe' || step === 'rubric';
const teacherKey = (member, question, maximum) => JSON.stringify(['teacher',member,question,maximum]);
let savedTeacherMarks = new Map();
const alignedTeacherItems = new Map();
function loadReport(report) {
  data = report;
  savedTeacherMarks = new Map((report.teacherMarks || []).map(r => [teacherKey(r.member,r.question,r.maximum), r.mark]));
  alignedTeacherItems.clear();
  for (const trial of report.trials) {
    if (trial.step !== 'grade') continue;
    for (const unit of trial.units) {
      if (unit.status !== 'done') continue;
      for (const item of unit.output?.items || []) {
        const key = teacherKey(unit.member,responseQuestionId(item.question_id),item.max_marks);
        if (!alignedTeacherItems.has(key)) alignedTeacherItems.set(key,new Map());
        alignedTeacherItems.get(key).set(item.question_id,item);
      }
    }
  }
}
function teacherMark(member, item) {
  const key = teacherKey(member,item.question_id,item.max_marks);
  return changes.has(key) ? changes.get(key).value : (savedTeacherMarks.get(key) ?? null);
}
const markText = n => Number(n.toFixed(6)).toString();
function signedDifference(ai, teacher) {
  if (teacher == null) return '—';
  const d = Number((ai-teacher).toFixed(6));
  return (d > 0 ? '+' : '') + d;
}
function questionAccuracy(item, teacher) {
  return pct({p: teacher == null ? null : 1 - Math.abs(item.awarded_marks-teacher)/item.max_marks});
}

function teacherMarkInput(member, item, label, onUpdate, keepInvalid=false) {
  // Keep the original output IDs for the save API and share equivalent IDs across runs.
  const key = teacherKey(member,responseQuestionId(item.question_id),item.max_marks);
  const items = [...(alignedTeacherItems.get(key)?.values() || [item])];
  const marks = () => items.map(q => teacherMark(member,q));
  const input = el('input');
  Object.assign(input,{type:'number',min:'0',max:String(item.max_marks),step:'any',disabled:saving});
  input.setAttribute('aria-label',label);
  function display(values) {
    const mixed = values.some(v => v !== values[0]);
    input.value = mixed ? '' : values[0] ?? '';
    input.placeholder = mixed ? 'Mixed' : '—';
    input.title = mixed ? 'Previous reviews differ. Enter one mark to apply to these graders.' : label;
  }
  let original = marks();
  display(original);
  input.onfocus = () => {original = marks();};
  input.oninput = () => {
    const valid = input.validity.valid;
    const value = input.value === '' ? null : input.valueAsNumber;
    items.forEach((q,i) => {
      const id = teacherKey(member,q.question_id,q.max_marks);
      const previous = savedTeacherMarks.get(id) ?? null;
      const next = valid ? value : original[i];
      if (next === previous) changes.delete(id);
      else changes.set(id,{member,question:q.question_id,maximum:q.max_marks,previous,value:next});
    });
    $('save').disabled = !changes.size || saving;
    $('refresh').disabled = changes.size>0 || saving;
    onUpdate();
    if (!valid) note('Enter a teacher mark between 0 and '+item.max_marks+'.');
    else note(online ? 'Teacher mark updated across graders. Save accuracy to Lab to keep it.' :
      'Download reviewed HTML to keep your teacher marks.');
  };
  input.onblur = () => {if (!keepInvalid && !input.validity.valid) display(marks());};
  return input;
}
function gradeAgreement(units) {
  let n=0, total=0, error=0, maximum=0, exact=0;
  for (const u of units) for (const q of u.output?.items || []) {
    total++;
    const teacher = teacherMark(u.member,q);
    if (teacher == null) continue;
    n++; maximum+=q.max_marks; error+=Math.abs(q.awarded_marks-teacher);
    if (q.awarded_marks===teacher) exact++;
  }
  return {n,total,error,maximum,exact,p: maximum ? Math.max(0,1-error/maximum) : null};
}
const gradeRule = 'Grading accuracy = 100 × (1 − total absolute mark difference ÷ total maximum marks on compared questions). Enter a teacher mark once per copy, question and maximum. Zero counts. Blanks and missing AI grades are excluded.';
function score(t) {
  if (t.step === 'grade') return gradeAgreement(t.units);
  if (usesQuestionScores(t.step)) return questionScore(t, t.units);
  let yes = 0,
    n = 0;
  for (const u of t.units) {
    const a = data.criteria[t.step].map((k) => answer(t, u, k));
    if (a.every((v) => v !== null)) {
      n++;
      if (a.every((v) => v === true)) yes++;
    }
  }
  return { yes, n, total: t.units.length, p: n ? yes / n : null };
}
const reviewKey = (t, u, q) => JSON.stringify([t.id, u.id, 'question', q]);
function questionIds(t, u) {
  if (t.step === 'rubric') return (u.output?.items || []).map(item => item.question_id);
  return [...new Set([...Object.keys(u.questions || {}), ...(addedQuestions.get(u.id) || [])])];
}
function questionReview(t, u, q) {
  const edit = changes.get(reviewKey(t, u, q));
  return edit ? edit.value : u.questionReviews?.[q];
}
function questionScore(t, units) {
  let points = 0, n = 0, total = 0;
  for (const u of units) for (const q of questionIds(t, u)) {
    total++;
    const v = questionReview(t, u, q)?.score;
    if (v != null) { n++; points += v; }
  }
  return { points, n, total, p: n ? points / (5 * n) : null };
}
function reviewCoverage(t, sc) {
  if (t.step === 'grade') return sc.n + '/' + sc.total + ' questions compared' +
    (sc.n ? ' · ' + sc.exact + ' exact · ' + markText(sc.error) + ' marks absolute difference' : '');
  if (usesQuestionScores(t.step)) return (sc.n ? (sc.points / sc.n).toFixed(2) + '/5 · ' : '') +
    sc.n + '/' + sc.total + ' questions scored';
  return sc.yes + ' correct · ' + sc.n + '/' + sc.total + ' reviewed';
}
function measure(t, k) {
  const a = t.units.map((u) => u[k]).filter((v) => Number.isFinite(v));
  return { n: a.length, avg: a.length ? a.reduce((s, v) => s + v, 0) / a.length : null };
}
function money(v) {
  return v == null
    ? 'Unavailable'
    : '₹' + (v === 0 ? '0' : v.toLocaleString('en-IN', { maximumSignificantDigits: 4 }));
}
const seconds = (v) =>
  v == null ? 'Unavailable' : v.toLocaleString('en-IN', { maximumFractionDigits: 2 }) + ' s';
const pct = (s) => (s.p == null ? 'Unscored' : Math.round(s.p * 1000) / 10 + '%');
const timeLabel = (t) =>
  new Date(t.date).toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  }) + ' IST';
const key = (s, g, m) => JSON.stringify([s, g, m]);
function cohorts(s) {
  return [...new Set(data.trials.filter((t) => t.step === s).map((t) => t.group))];
}
function runs(s, g) {
  const by = new Map();
  for (const t of data.trials.filter((x) => x.step === s && (!g || x.group === g))) {
    if (!by.has(t.model)) by.set(t.model, []);
    by.get(t.model).push(t);
  }
  return [...by.values()].map(
    (a) => a.find((t) => t.id === preferred.get(key(s, g, a[0].model))) || a.filter(done).at(-1) || a.at(-1),
  );
}
function choose(t) {
  step = t.step;
  current = t.id;
  preferred.set(key(step, group, t.model), t.id);
}
function view(s) {
  step = s;
  group = '';
  current = runs(s, group)[0]?.id;
  render();
}
function labelUnit(t, u, i) {
  return t.step === 'rubric' ? 'Key ' + (i + 1) : copyNames(u.copies);
}
function button(text, fn, cls) {
  const b = el('button', text, cls);
  b.type = 'button';
  b.onclick = guard(fn);
  return b;
}
function select(label, entries, value, change) {
  const l = el('label', label),
    sel = el('select');
  sel.setAttribute('aria-label', label);
  entries.forEach(([v, text]) => sel.add(new Option(text, v)));
  sel.value = value;
  sel.onchange = () => change(sel.value);
  l.append(sel);
  return l;
}
function draw(w, h, title) {
  const s = svg('svg', { viewBox: '0 0 ' + w + ' ' + h, class: 'plot', role: 'img', 'aria-label': title });
  s.append(svg('title', {}, title));
  return s;
}
function line(s, x1, y1, x2, y2, stroke = '#dbe5ed', extra = {}) {
  s.append(svg('line', { x1, y1, x2, y2, stroke, ...extra }));
}
function txt(s, x, y, text, opts = {}) {
  s.append(svg('text', { x, y, fill: '#38526b', 'font-size': 12, ...opts }, text));
}
function scaleMax(n) {
  if (!n) return 1;
  const d = 10 ** Math.floor(Math.log10(n));
  return (Math.ceil((n / d) * 2) / 2) * d;
}
function tick(v) {
  return v === 0 ? '0' : Number(v.toPrecision(3)).toString();
}
function scatter(ts, id, print = false) {
  const points = ts.map(t => {
    const paired = t.units.filter(u => Number.isFinite(u.cost) && Number.isFinite(u.time));
    return { t, n: paired.length, c: measure({units:paired}, 'cost').avg, sec: measure({units:paired}, 'time').avg };
  });
  const width = 560, h = 230;
  const figure = el('figure', null, 'scatterFigure');
  const s = draw(width, h, 'Mean cost in rupees versus mean time in seconds');
  figure.append(s);
  const legend = el('figcaption', null, 'modelLegend');
  legend.setAttribute('aria-label', 'Model colors');
  const x0 = 62, y0 = h - 46, x1 = width - 22, y1 = 16,
    dx = x1 - x0, dy = y0 - y1;
  const xmax = scaleMax(Math.max(0, ...points.map(p => p.c || 0))),
    ymax = scaleMax(Math.max(0, ...points.map(p => p.sec || 0)));
  for (let i = 0; i <= 4; i++) {
    const x = x0 + (dx * i) / 4,
      y = y0 - (dy * i) / 4;
    line(s, x, y1, x, y0);
    line(s, x0, y, x1, y);
    txt(s, x, y0 + 16, tick((xmax * i) / 4), { 'text-anchor': 'middle' });
    txt(s, x0 - 8, y + 4, tick((ymax * i) / 4), { 'text-anchor': 'end' });
  }
  txt(s, (x0 + x1) / 2, h - 4, 'Mean cost (INR)', { 'text-anchor': 'middle' });
  txt(s, 14, (y0 + y1) / 2, 'Mean time (s)', {
    transform: 'rotate(-90 14 ' + (y0 + y1) / 2 + ')',
    'text-anchor': 'middle',
  });
  if (!points.some(p => p.n))
    txt(s, (x0 + x1) / 2, (y0 + y1) / 2, 'Awaiting paired cost and time', { 'text-anchor': 'middle' });
  const marks = [];
  for (const {t, n, c, sec} of points) {
    const x = x0 + (dx * c) / xmax,
      y = y0 - (dy * sec) / ymax,
      sc = score(t),
      active = t.id === id;
    function pick() {
      choose(t);
      render();
      const selected = $('scatter').querySelector('.modelKey[aria-pressed="true"]');
      selected?.focus({ preventScroll: true });
    }
    const item = print ? el('span', null, 'modelKey') : button('', pick, 'modelKey');
    if (!print) item.setAttribute('aria-pressed', String(active));
    const swatch = el('i', null, 'dot');
    swatch.style.backgroundColor = t.color;
    item.append(swatch, el('span', t.name));
    const groups = cohorts(t.step);
    if (groups.length > 1) item.append(el('small', 'Set ' + (groups.indexOf(t.group) + 1)));
    if (!n) {
      const missing = ['cost','time'].filter(k => !t.units.some(u => Number.isFinite(u[k])));
      item.append(el('small', missing.length ? missing.join(' and ') + ' unavailable' : 'No paired measurements'));
    }
    else if (n < t.units.length) item.append(el('small', n + '/' + t.units.length + ' measured'));
    legend.append(item);
    if (!n) continue;
    // Paint wider outer rings first so coincident models remain visible at their true coordinates.
    const neighbors = marks.filter(m => Math.hypot(m.x - x, m.y - y) < 10);
    const radius = neighbors.length ? Math.max(...neighbors.map(m => m.radius)) + 3 : 6;
    const p = svg('circle', {
      cx: x,
      cy: y,
      r: radius,
      fill: t.color,
      stroke: active ? '#162d49' : 'white',
      'stroke-width': 2,
      ...(print ? {} : { tabindex: 0, role: 'button', 'aria-pressed': active }),
      'aria-label': t.name + ' · ' + money(c) + ' · ' + seconds(sec) + ' · ' + pct(sc),
    });
    p.append(svg('title', {}, t.name + ' · ' + money(c) + ' · ' + seconds(sec) + ' · ' + pct(sc)));
    if (!print) {
      p.onclick = pick;
      p.onkeydown = (e) => {
        if (['Enter', ' '].includes(e.key)) {
          e.preventDefault();
          pick();
        }
      };
      p.style.cursor = 'pointer';
    }
    marks.push({x, y, radius, p});
  }
  marks.sort((a,b) => b.radius - a.radius).forEach(m => s.append(m.p));
  figure.append(legend);
  return figure;
}
function accuracy(ts, id, print = false) {
  const box = el('div');
  ts.forEach((t) => {
    const sc = score(t),
      b = print
        ? el('div', null, 'legendItem')
        : button(
            '',
            () => {
              choose(t);
              render();
            },
            'legendItem' + (t.id === id ? ' active' : ''),
          );
    const row = el('span', null, 'legendLine'),
      name = el('span'),
      dot = el('i', null, 'dot');
    dot.style.background = t.color;
    name.append(dot, t.name);
    row.append(name, el('b', pct(sc)));
    const tr = el('span', null, 'track'),
      fill = el('span', null, 'fill');
    fill.style.width = (sc.p || 0) * 100 + '%';
    fill.style.background = t.color;
    tr.append(fill);
    b.append(row, tr, el('small', reviewCoverage(t, sc)));
    box.append(b);
  });
  return box;
}
function bars(t, k) {
  const isCost = k === 'cost',
    format = isCost ? money : seconds,
    panel = el('div', null, 'panel'),
    m = measure(t, k);
  panel.append(el('h3', (isCost ? 'Cost' : 'Time') + ' per ' + (t.step === 'rubric' ? 'key' : 'worksheet')));
  const max = scaleMax(Math.max(0, ...t.units.map((u) => u[k] || 0)));
  if (t.step!=='rubric' && data.copyLabels) {
    for (const u of t.units) {
      const row=el('div',null,'namedBar'), label=el('div',null,'barLabel'), track=el('div',null,'track'), fill=el('span',null,'fill');
      label.append(el('span',copyNames(u.copies)),el('b',format(u[k])));
      fill.style.width=(max && u[k]!=null ? 100*u[k]/max : 0)+'%';
      fill.style.background=isCost ? '#c65b25' : '#3478b6';
      track.append(fill);row.append(label,track);panel.append(row);
    }
  } else for (let start = 0; start < t.units.length; start += 12) {
    const units = t.units.slice(start, start + 12),
      w = 550,
      h = 170,
      s = draw(w, h, (isCost ? 'Cost' : 'Time') + ' by unit'),
      x0 = 48,
      y0 = 143,
      dy = 114,
      dx = (w - x0 - 10) / units.length;
    for (let i = 0; i <= 2; i++) {
      const y = y0 - (dy * i) / 2;
      line(s, x0, y, w - 5, y);
      txt(s, x0 - 5, y + 4, tick((max * i) / 2), { 'text-anchor': 'end', 'font-size': 11 });
    }
    units.forEach((u, i) => {
      const x = x0 + dx * (i + 0.5),
        v = u[k],
        height = v == null ? 0 : (dy * v) / max,
        ww = Math.min(dx * 0.55, 44);
      if (v != null) {
        const r = svg('rect', {
          x: x - ww / 2,
          y: y0 - Math.max(1.5, height),
          width: ww,
          height: Math.max(1.5, height),
          rx: 2,
          fill: isCost ? '#c65b25' : '#3478b6',
        });
        r.append(svg('title', {}, labelUnit(t, u, start + i) + ' · ' + format(v)));
        s.append(r);
      }
      txt(s, x, v == null ? y0 - 8 : y0 - height - 5, v == null ? '—' : tick(v), {
        'text-anchor': 'middle',
        'font-size': 11,
      });
      txt(s, x, y0 + 16, labelUnit(t, u, start + i), { 'text-anchor': 'middle', 'font-size': 11 });
    });
    panel.append(s);
  }
  const avg = el('div', null, 'avg' + (isCost ? '' : ' time'));
  avg.append(
    el(
      'small',
      'Average ' + (isCost ? 'cost' : 'time') + ' per ' + (t.step === 'rubric' ? 'key' : 'worksheet'),
    ),
    el('strong', format(m.avg), 'big'),
    el('small', m.n + ' of ' + t.units.length + ' measured'),
  );
  panel.append(avg);
  return panel;
}
function flatten(v) {
  if (v == null) return '';
  if (typeof v === 'string') return v.replace(/\*\*([^\n]+?)\*\*/g, '$1');
  if (typeof v !== 'object') return String(v);
  if (Array.isArray(v)) return v.map(flatten).join('\n\n');
  return Object.entries(v)
    .map(([k, x]) => k.replaceAll('_', ' ') + ' · ' + flatten(x))
    .join('\n');
}
function valueText(t, u) {
  if (t.step === 'identify') {
    const o = u.output || {};
    return o.detected_roll != null
      ? 'Read roll ' + o.detected_roll
      : o.reason || o.heading?.header_text || u.error || 'No roll returned';
  }
  return t.step === 'grade' && u.output?.score != null
    ? 'Awarded ' + u.output.score + ' / ' + u.output.max_score
    : u.status;
}
function rating(t, u, k, v) {
  const id = fieldKey(t, u, k),
    old = u.answers[k] ?? null;
  if (v === old) changes.delete(id);
  else changes.set(id, { trial: t.id, result: u.id, criterion: k, previous: old, value: v });
  $('save').disabled = !changes.size || saving;
  note(
    online
      ? 'Review edited. Save accuracy to Lab to keep these changes.'
      : 'Review edited. Download reviewed HTML to keep this copy.',
  );
}
function editQuestion(t, u, q, draft) {
  const previous = u.questionReviews?.[q] || null;
  const value = draft.wrong_words || draft.remarks || draft.score != null ? draft : null;
  const id = reviewKey(t, u, q);
  if (['wrong_words','remarks','score'].every(k => (previous?.[k] ?? null) === (value?.[k] ?? null))) changes.delete(id);
  else changes.set(id, {trial:t.id, result:u.id, question:q, previous, value});
  $('save').disabled = !changes.size || saving;
  $('refresh').disabled = changes.size > 0 || saving;
  note(online ? 'Review edited. Save accuracy to Lab to keep these changes.' : 'Review edited. Download reviewed HTML to keep this copy.');
}
function rubricDecision(row, item) {
  row.append(el('p', item.question_summary, 'questionSummary'));
  const facts = el('dl', null, 'rubricDecision');
  for (const [label, value] of [['Expected answer', item.expected_answer], ['Marking guidance', item.scoring_guidance]]) {
    facts.append(el('dt', label), el('dd', value || 'Unspecified'));
  }
  row.append(facts, el('p', [item.max_marks + ' marks (' + item.marks_source + ')',
    item.question_type.replaceAll('_',' '), 'Key page ' + item.source_page].join(' · '), 'hint'));
  if (item.review_required) row.append(el('p', 'Flagged for review · ' + item.review_reason, 'rubricFlag'));
}
function questionEditor(t, u, tag, print) {
  const box = el('div', null, 'questionReviews');
  const rubric = t.step === 'rubric';
  const draft = q => ({wrong_words:'', remarks:'', score:null, ...questionReview(t,u,q)});
  const addRow = (q, item) => {
    const row = el('fieldset'), title = el('legend', 'Question ' + q);
    row.append(title);
    const excerpt = u.questions?.[q];
    if (rubric) rubricDecision(row, item);
    else if (excerpt) row.append(el('p', excerpt, 'out'));
    else row.append(el('small', 'No matching transcript excerpt. See the full response.'));
    const fields = el('div', null, rubric ? 'questionFields rubricFields' : 'questionFields');
    const inputs = rubric ? [['score','Rubric accuracy / 5'],['remarks','Reviewer note (optional)']] :
      [['wrong_words','Wrongly transcribed words'],['remarks','Remarks'],['score','Score out of 5']];
    for (const [key, name] of inputs) {
      const label = el('label', name), value = draft(q)[key];
      if (print) label.append(el('span', key === 'score' ? (value == null ? 'Unscored' : value + ' / 5') : (value || '—'), 'out'));
      else {
        const input = el(key === 'score' ? 'select' : 'textarea');
        if (key === 'score') {
          input.add(new Option('Unscored',''));
          for (let v=0; v<=5; v++) input.add(new Option(v + ' / 5', String(v)));
        } else { input.rows=2; input.maxLength=key==='remarks'?10000:4000; }
        input.value = value ?? '';
        input.setAttribute('aria-label', tag + ' · Question ' + q + ' · ' + name);
        input.disabled = saving || ['running','queued'].includes(u.status);
        input[key === 'score' ? 'onchange' : 'oninput'] = () => {
          const v = key === 'score' ? (input.value === '' ? null : Number(input.value)) : input.value;
          editQuestion(t,u,q,{...draft(q),[key]:v});
          if (key === 'score') refreshCharts(runs(step,group));
        };
        label.append(input);
      }
      fields.append(label);
    }
    row.append(fields);
    return row;
  };
  const rows = el('div');
  if (rubric) {
    for (const item of u.output?.items || []) rows.append(addRow(item.question_id,item));
    if (!rows.childElementCount) rows.append(el('p', u.error || 'No generated questions to score.', 'hint'));
  } else questionIds(t,u).forEach(q => rows.append(addRow(q)));
  box.append(rows);
  if (!rubric && !print && !['running','queued'].includes(u.status)) {
    const label = el('label', 'Question number or ID'), input=el('input');
    input.maxLength=120; label.append(input);
    const add=button('Add question', () => {
      const q=input.value.trim().toLowerCase();
      if (!q || questionIds(t,u).includes(q)) { input.setCustomValidity('Enter a new question ID.'); input.reportValidity(); return; }
      const ids=addedQuestions.get(u.id) || new Set(); ids.add(q); addedQuestions.set(u.id,ids);
      rows.append(addRow(q)); input.value=''; refreshCharts(runs(step,group));
      rows.lastElementChild.querySelector('textarea').focus();
    });
    input.oninput=()=>input.setCustomValidity('');
    const controls=el('div', null, 'addQuestion'); controls.append(label,add); box.append(controls);
  }
  return box;
}
function gradeEditor(u, tag, print, first) {
  const items = u.output?.items || [];
  if (!items.length) return el('p', u.error || 'No AI marks available for this copy.', 'hint');
  const wrap = el(print ? 'div' : 'details');
  if (!print) {
    wrap.open = first;
    wrap.append(el('summary','Compare ' + items.length + ' question marks'));
  }
  const grid = el('table',null,'gradeMarks'), header=grid.createTHead().insertRow(), body=grid.createTBody();
  for (const label of ['Question','Max','AI','Teacher','AI − teacher','Agreement']) header.append(el('th',label));
  for (const q of items) {
    const row=body.insertRow(), teacher=teacherMark(u.member,q);
    if (print) row.insertCell().textContent=q.question_id;
    else {
      const evidence=el('details');
      evidence.append(el('summary',q.question_id),el('p','Student answer · '+q.student_answer,'out'),
        el('p','Expected answer · '+q.expected_answer,'out'),el('p','AI reasoning · '+q.reason,'out'));
      row.insertCell().append(evidence);
    }
    row.insertCell().textContent=q.max_marks;
    row.insertCell().textContent=q.awarded_marks;
    const cell=row.insertCell(), delta=row.insertCell(), agreement=row.insertCell();
    function showDifference() {
      const mark=teacherMark(u.member,q);
      delta.textContent=signedDifference(q.awarded_marks,mark);
      agreement.textContent=questionAccuracy(q,mark);
    }
    showDifference();
    if (print) {cell.textContent=teacher==null ? 'Unmarked' : teacher;continue;}
    const input=teacherMarkInput(u.member,q,tag+' · Question '+q.question_id+' · Teacher mark out of '+q.max_marks,()=>{
      showDifference();
      refreshCharts(runs(step,group));
    });
    cell.append(input);
  }
  wrap.append(grid);
  return wrap;
}
function table(t, print = false) {
  const table = el('table'),
    head = table.createTHead().insertRow(),
    keys = data.criteria[t.step];
  ['Unit', 'Result', ...(t.step==='grade' ? ['Grading accuracy'] : usesQuestionScores(t.step) ? ['Question reviews'] : keys)].forEach((x) => head.append(el('th', x)));
  const body = table.createTBody();
  t.units.forEach((u, i) => {
    const row = body.insertRow(),
      tag = labelUnit(t, u, i);
    row.insertCell().textContent = tag;
    const col = row.insertCell();
    col.append(el('span', valueText(t, u)));
    if (u.calls != null) col.append(el('p',[u.calls+' model calls', u.tokens==null?'Usage incomplete':u.tokens.toLocaleString('en-IN')+' tokens', money(u.cost)+' estimated', seconds(u.time)].join(' · '),'hint'));
    if (t.step === 'rubric') {
      col.append(el('p', u.output?.worksheet_title || u.key || tag, 'questionSummary'), el('small', copyNames(u.copies)));
      if (u.output?.max_score != null) col.append(el('p', u.output.max_score + ' total marks · ' + u.output.marking_basis, 'hint'));
      if (u.output?.marking_notes) col.append(el('p', u.output.marking_notes, 'out'));
    }
    if (t.step === 'identify' && u.recordedRoll != null)
      col.append(el('p', 'Roster record · ' + u.recordedRoll, 'hint'));
    const prev = t.legacy[u.id];
    if (prev?.[0]) col.append(el('small', ' · Prior Excel verdict: ' + prev[0]));
    if (!print) {
      const d = el('details'),
        v = el('div', null, 'evidence');
      d.append(el('summary', 'Inspect response'), v);
      v.append(el('div', flatten(u.output) || u.error || u.status, 'out'));
      if (online && u.pages) {
        const b = button('View ' + (t.step === 'identify' ? 'header' : 'pages'), async () => {
          b.disabled = true;
          try {
            for (let p = 1; p <= u.pages; p++) {
              const token = sessionStorage.getItem('alc.lab.token');
              const res = await fetch(
                '/lab/api/runs/' + u.member + '/image/' + p + (t.step === 'identify' ? '?crop=true' : ''),
                { headers: { Authorization: 'Bearer ' + token } },
              );
              if (!res.ok) throw Error('Could not load the source page.');
              const url = URL.createObjectURL(await res.blob());
              if (!v.isConnected) {
                URL.revokeObjectURL(url);
                return;
              }
              urls.add(url);
              const im = el('img');
              im.src = url;
              im.alt = tag + ' page ' + p;
              v.append(im);
            }
            b.remove();
          } finally {
            b.disabled = false;
          }
        });
        v.append(b);
      }
      if (Object.keys(u.reference || {}).length) {
        const inputs = el('details');
        inputs.append(el('summary', 'Frozen grading inputs'), el('div', flatten(u.reference), 'out'));
        v.append(inputs);
      }
      if (online && u.hasPdf) {
        const b = button('View answer key PDF', async () => {
          const res = await fetch(endpoint + '/trials/' + t.id + '/results/' + u.id + '/key.pdf', {
            headers: { Authorization: 'Bearer ' + sessionStorage.getItem('alc.lab.token') },
          });
          if (!res.ok) throw Error('Could not retrieve the answer key.');
          const url = URL.createObjectURL(await res.blob());
          if (!v.isConnected) {
            URL.revokeObjectURL(url);
            return;
          }
          urls.add(url);
          const frame = el('iframe');
          frame.title = 'Original answer key PDF';
          frame.src = url;
          frame.style.cssText = 'width:100%;height:55vh';
          v.append(frame);
          b.remove();
        });
        v.append(b);
      }
      if (!online)
        for (const path of payload.assets?.[u.id] || []) {
          if (path.endsWith('.pdf')) {
            const a = el('a', 'Open answer key PDF');
            a.href = path;
            v.append(a);
          } else {
            const im = el('img');
            im.loading = 'lazy';
            im.src = path;
            im.alt = tag + ' source';
            v.append(im);
          }
        }
      col.append(d);
    }
    if (usesQuestionScores(t.step)) {
      for (const [label,value] of Object.entries(u.answers))
        col.append(el('p','Earlier review · ' + label + ': ' + (value ? 'Yes' : 'No'),'hint'));
      const cell = row.insertCell(), editor = questionEditor(t,u,tag,print);
      if (t.step === 'rubric' && !print && u.output?.items?.length) {
        const details = el('details'); details.open = i === 0;
        details.append(el('summary', 'Review ' + u.output.items.length + ' question rubrics'), editor);
        cell.append(details);
      } else cell.append(editor);
      return;
    }
    let checks;
    if (t.step==='grade') {
      row.insertCell().append(gradeEditor(u,tag,print,i===0));
      checks=el(print?'div':'details');
      if (!print) checks.append(el('summary','Qualitative checks'));
      col.append(checks);
    }
    for (const [j, k] of keys.entries()) {
      const cell = checks ? el('div') : row.insertCell(), val = answer(t, u, k);
      if (checks) {checks.append(cell);cell.append(el('small',k+' · '));}
      if (print) {
        cell.append(document.createTextNode(val == null ? 'Unreviewed' : val ? 'Yes' : 'No'));
        continue;
      }
      const choice = el('div', null, 'answer');
      for (const value of [true, false]) {
        const word = value ? 'Yes' : 'No',
          b = button(word, () => {
            rating(t, u, k, answer(t, u, k) === value ? null : value);
            render();
            document.getElementById('r-' + i + '-' + j + '-' + word)?.focus();
          });
        b.id = 'r-' + i + '-' + j + '-' + word;
        b.dataset.v = word.toLowerCase();
        b.setAttribute('aria-label', tag + ' · ' + k + ' · ' + word);
        b.setAttribute('aria-pressed', String(val === value));
        b.disabled = saving || ['running', 'queued'].includes(u.status);
        choice.append(b);
      }
      cell.append(choice);
    }
  });
  return table;
}
function matrix(ts, print = false) {
  const tab = el('table');
  if (!ts.length) return tab;
  const header = tab.createTHead().insertRow();
  header.append(el('th', ts[0].step === 'rubric' ? 'Key' : 'Worksheet'));
  for (const t of ts) {
    const th = el('th');
    if (print) th.textContent = t.name;
    else
      th.append(
        button(
          t.name,
          () => {
            choose(t);
            render();
          },
          'modelbtn' + (t.id === current ? ' active' : ''),
        ),
      );
    th.style.borderTop = '3px solid ' + t.color;
    header.append(th);
  }
  const body = tab.createTBody(),
    labels = data.criteria[ts[0].step];
  const copies = [...new Set(ts.flatMap(t => t.units.map(u => u.copies.join(', '))))];
  copies.forEach((copy, i) => {
    const row = body.insertRow();
    row.insertCell().textContent = (ts[0].step === 'rubric' ? 'Key · ' : '') + copyNames(copy.split(', '));
    for (const t of ts) {
      const target = t.units.find(u => u.copies.join(', ') === copy), cell = row.insertCell();
      if (!target) { cell.textContent = '—'; continue; }
      if (t.step==='grade') {
        const sc=gradeAgreement([target]);
        cell.textContent=pct(sc)+' · '+sc.n+'/'+sc.total+' questions'; continue;
      }
      if (usesQuestionScores(t.step)) { cell.textContent=reviewCoverage(t,questionScore(t,[target])); continue; }
      const a = labels.map((k) => answer(t, target, k)),
        n = a.filter((v) => v !== null).length;
      cell.textContent =
        n === labels.length
          ? a.every((v) => v === true)
            ? 'Yes'
            : 'No'
          : n
            ? n + '/' + labels.length + ' checked'
            : 'Unreviewed';
      if (n === labels.length) cell.style.color = a.every((v) => v === true) ? '#12684f' : '#982f26';
    }
  });
  return tab;
}
function revoke() {
  for (const u of urls) URL.revokeObjectURL(u);
  urls.clear();
}
function marksTable(trials) {
  const rows = new Map(), table = el('table'), head = table.createTHead().insertRow();
  for (const name of ['Copy', 'Question', 'Max', 'Teacher', ...trials.map(t => t.name)]) head.append(el('th', name));
  for (const t of trials) for (const u of t.units) for (const q of u.output?.items || []) {
    const copy = copyNames(u.copies), id = q.question_id, key = teacherKey(u.member,id,q.max_marks);
    if (!rows.has(key)) rows.set(key, {copy, id, maximum:q.max_marks, teacher:teacherMark(u.member,q), marks:new Map()});
    rows.get(key).marks.set(t.id, q.awarded_marks);
  }
  const body = table.createTBody();
  for (const {copy,id,maximum,teacher,marks} of [...rows.values()].sort((a,b) => a.copy.localeCompare(b.copy) || a.id.localeCompare(b.id, 'en', {numeric:true}))) {
    const row = body.insertRow();
    for (const v of [copy,id,maximum,teacher ?? '—',...trials.map(t => marks.get(t.id) ?? '—')]) row.insertCell().textContent = v;
  }
  return table;
}
function refreshCharts(ts) {
  $('marksPanel').hidden = step !== 'grade';
  $('questionMarks').replaceChildren(...(step === 'grade' ? [marksTable(ts)] : []));
  $('matrix').replaceChildren(matrix(ts));
  $('scatter').replaceChildren(scatter(ts,current));
  $('accuracy').replaceChildren(accuracy(ts,current));
}
function render() {
  revoke();
  $('screen').dataset.mode=responseMode?'responses':'benchmark';
  $('benchmarkMode').setAttribute('aria-pressed',String(!responseMode));
  $('responseMode').setAttribute('aria-pressed',String(responseMode));
  $('responsePanel').hidden=!responseMode;
  $('tabs').replaceChildren(
    ...Object.entries(data.steps).map(([s, name]) => {
      const b = button(name, () => view(s));
      b.setAttribute('aria-pressed', String(step === s));
      return b;
    }),
  );
  const ts = runs(step, group),
    t = ts.find((v) => v.id === current) || ts[0];
  current = t?.id;
  $('title').textContent = data.title;
  $('subtitle').textContent = 'Model benchmarks across the same worksheet batch';
  $('stepTitle').textContent = data.steps[step];
  $('scopeHint').textContent = ts.length + ' model' + (ts.length === 1 ? '' : 's');
  $('editor').hidden = true;
  $('config').hidden = !online || step !== 'grade';
  $('config').textContent = 'Edit qualitative checks';
  $('save').hidden = !online;
  $('save').disabled = !changes.size || saving;
  $('import').hidden = !online;
  $('back').hidden = !online;
  $('back').href = '/lab?view=batch&batch=' + encodeURIComponent(bid);
  $('refresh').hidden = !online;
  $('refresh').disabled = saving || changes.size > 0;
  $('config').disabled = saving;
  $('import').disabled = saving;
  const sels = $('selectors');
  sels.replaceChildren();
  const groups = cohorts(step);
  if (groups.length > 1)
    sels.append(
      select(
        'Matching inputs',
        [['','All input sets'], ...groups.map((g, i) => [g, 'Input set ' + (i + 1) + ' · ' + g.slice(0, 6)])],
        group,
        (v) => {
          group = v;
          current = null;
          render();
        },
      ),
    );
  if (t && !responseMode) {
    sels.append(
      select(
        'Model',
        ts.map((v) => [v.id, v.name]),
        t.id,
        (v) => {
          choose(ts.find((x) => x.id === v));
          render();
        },
      ),
    );
    const history = data.trials
      .filter((v) => v.step === step && (!group || v.group === group) && v.model === t.model)
      .reverse();
    sels.append(
      select(
        'Run',
        history.map((v) => [v.id, timeLabel(v) + ' · ' + v.id.slice(0, 7)]),
        t.id,
        (v) => {
          choose(history.find((x) => x.id === v));
          render();
        },
      ),
    );
  }
  if (responseMode) {renderResponses(ts);return;}
  refreshCharts(ts);
  $('plotHint').textContent =
    (groups.length > 1 ? 'Filter by input set for a like-for-like comparison. ' : '') +
    'Points average copies with both cost and time. Overlapping points use rings. Select a model in the legend to inspect its run.';
  $('runTitle').textContent = t ? t.name + ' · per-unit results' : 'No runs for this step';
  $('runDate').textContent = t ? [timeLabel(t), t.id.slice(0, 8), t.costBasis].filter(Boolean).join(' · ') : '';
  $('runDownload').hidden = !online || !t;
  $('sourceFile').hidden = online || !payload.packaged || payload.focus !== current;
  $('bars').replaceChildren(...(t ? [bars(t, 'cost'), bars(t, 'time')] : []));
  $('review').replaceChildren(...(t ? [table(t)] : []));
  $('rule').textContent =
    step === 'identify'
      ? 'Yes means the model identified the correct roll number. Select the same answer again to clear it. Unreviewed copies are excluded.'
      : step === 'rubric' ? 'Compare each generated rubric with the original answer key. Score its expected answer, marks and marking guidance together from 0 to 5. Each scored question counts once per key. Blank scores stay unreviewed.'
      : step === 'transcribe' ? 'Score each question from 0 to 5. Each scored question has equal weight. A blank score stays unreviewed. Add any missing question by ID.'
      : gradeRule;
}
function start(focus) {
  group = payload.responseView?.group || '';
  const t = data.trials.find((t) => t.id === focus) || data.trials.at(-1);
  if (t) choose(t);
  else step = 'identify';
  if (!focus && online && Object.hasOwn(data.steps, query.get('step'))) view(query.get('step'));
  else render();
}
function setReportMode(value) {
  responseMode=value;
  const scope=$('printScope');
  scope.querySelector('[value="selection"]')?.remove();
  if (value) {scope.add(new Option('Current comparison','selection'),0);scope.value='selection';}
  render();
}
$('benchmarkMode').onclick=()=>setReportMode(false);
$('responseMode').onclick=()=>setReportMode(true);
$('runDownload').onclick = guard(async () => {
  const t = data.trials.find((v) => v.id === current),
    token = sessionStorage.getItem('alc.lab.token');
  const res = await fetch('/lab/api/batches/' + encodeURIComponent(bid) + '/trials/' + t.id + '/download', {
    headers: { Authorization: 'Bearer ' + token },
  });
  if (!res.ok) throw Error('Could not download the workbook. Reopen the report from your signed-in Lab.');
  const url = URL.createObjectURL(await res.blob()),
    a = el('a');
  a.href = url;
  a.download = t.step + '-' + t.id.slice(0, 8) + '.zip';
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
});
function snapshot() {
  const clone = template.cloneNode(true),
    p = clone.querySelector('#report-payload');
  p.textContent = JSON.stringify({ ...payload, packaged:false, data, focus: current, edits: [...changes.values()],
    responseView:{active:responseMode,group,selections:responseSelections,preferred:[...preferred]} }).replace(
    /</g,
    '\\u003c',
  );
  const url = URL.createObjectURL(
    new Blob(['<!doctype html>\n' + clone.outerHTML], { type: 'text/html;charset=utf-8' }),
  );
  const link = el('a');
  link.href = url;
  link.download = 'worksheet-comparison-' + data.batch.slice(0, 8) + '.html';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
async function saveCells(cells, {advanceQuestion=false}={}) {
  if (!cells.length || saving) return;
  saving = true;
  render();
  try {
    await request(endpoint + '/ratings', {
      changes: cells.filter(c => 'criterion' in c),
      questions: cells.filter(c => 'question' in c && !('member' in c)),
      teacher_marks: cells.filter(c => 'member' in c),
    });
    if (advanceQuestion && cells.every(c=>'member' in c)) {
      // The server has accepted these exact edits. Keep the comparison and its frozen model outputs in place.
      const marks=new Map((data.teacherMarks || []).map(r=>[teacherKey(r.member,r.question,r.maximum),r]));
      for (const {member,question,maximum,value} of cells) {
        const key=teacherKey(member,question,maximum);
        if (value==null) marks.delete(key);
        else marks.set(key,{member,question,maximum,mark:value});
      }
      loadReport({...data,teacherMarks:[...marks.values()]});
    } else loadReport(await request(endpoint));
    for (const cell of cells) {
      const k = 'member' in cell ? teacherKey(cell.member,cell.question,cell.maximum)
        : JSON.stringify('question' in cell ? [cell.trial,cell.result,'question',cell.question] : [cell.trial, cell.result, cell.criterion]);
      if (changes.get(k)?.value === cell.value) changes.delete(k);
    }
    note('Manual accuracy saved to the Lab.');
  } finally {
    saving = false;
    render();
  }
}
$('save').onclick = guard(() => {
  const invalid=responseMode && $('responseControls').querySelector('.sharedTeacherMark input:invalid');
  if (invalid) {invalid.reportValidity(); return;}
  return saveCells([...changes.values()]);
});
$('snapshot').onclick = guard(snapshot);
$('refresh').onclick = guard(async () => {
  if (changes.size) throw Error('Save your current edits before refreshing.');
  const focus = current;
  loadReport(await request(endpoint));
  start(focus);
  note('Comparison refreshed.');
});
$('import').onclick = () => $('importFile').click();
$('importFile').onchange = guard(async () => {
  const file = $('importFile').files[0];
  $('importFile').value = '';
  if (!file) return;
  if (changes.size) throw Error('Save your current edits before importing.');
  const text = await file.text(),
    m = text.match(/<script id="report-payload" type="application\/json">([\s\S]*?)<\/script>/i);
  if (!m) throw Error('Choose a downloaded comparison HTML report.');
  const p = JSON.parse(m[1]);
  if (p.data?.batch !== data.batch) throw Error('This report belongs to another batch.');
  if (!p.edits?.length) {
    note('This file has no offline edits to import.');
    return;
  }
  await saveCells(p.edits);
});
$('config').onclick = () => {
  $('labels').value = data.criteria[step].join('\n');
  $('editor').hidden = false;
  $('labels').focus();
};
$('cancel').onclick = () => ($('editor').hidden = true);
$('apply').onclick = guard(async () => {
  if (changes.size) throw Error('Save the pending reviews before changing criteria.');
  const labels = $('labels')
    .value.split('\n')
    .map((x) => x.trim())
    .filter(Boolean);
  await request(endpoint + '/criteria/' + step, { previous: data.criteria[step], labels });
  loadReport(await request(endpoint));
  render();
  note('Criteria saved for this step. Unchanged criteria retain their scores.');
});
function preparePrint() {
  if (!data) return;
  const area = $('printArea');
  area.replaceChildren();
  if (responseMode) {printResponses(area,$('printScope').value);return;}
  for (const s of $('printScope').value === 'all' ? Object.keys(data.steps) : [step])
    for (const g of (s === step && group ? [group] : (cohorts(s).length ? [''] : []))) {
      const ts = runs(s, g),
        part = el('section', null, 'printStep');
      part.append(
        el('small', data.title + (g ? ' · Input set ' + (cohorts(s).indexOf(g)+1) : ' · All input sets')),
        el('h1', data.steps[s]),
        el(
          'p',
          'Mean INR and seconds for units with both measurements. ' + (s === 'grade' ? gradeRule : usesQuestionScores(s) ? 'Accuracy uses scored questions out of five.' : 'Accuracy uses fully reviewed units.'),
        ),
      );
      const comp = el('div', null, 'compare'),
        side = el('div');
      side.append(el('h3', 'Manual accuracy'), accuracy(ts, null, true));
      comp.append(scatter(ts, null, true), side);
      part.append(comp, el('h3', 'Accuracy by unit'), matrix(ts, true));
      if (s === 'grade') part.append(el('h3','Marks by question'), marksTable(ts));
      area.append(part);
      for (const t of ts) {
        const r = el('article', null, 'printRun'),
          sc = score(t);
        r.append(
          el('small', data.title + ' · ' + data.steps[s] + ' · ' + timeLabel(t) + ' · ' + t.id.slice(0, 8)),
          el('h2', t.name + ' · ' + pct(sc) + ' accuracy'),
          el('p', [reviewCoverage(t,sc), t.costBasis].filter(Boolean).join(' · ')),
        );
        const d = el('div', null, 'duo');
        d.append(bars(t, 'cost'), bars(t, 'time'));
        r.append(d, table(t, true));
        if (s !== 'rubric') {
          r.append(el('h3', 'Model responses'));
          t.units.forEach((u, j) => {
            r.append(el('h4', labelUnit(t, u, j)), el('p', flatten(u.output) || u.error || u.status, 'printEvidence'));
          });
        }
        area.append(r);
      }
    }
  if (!area.children.length) area.append(el('h2', data.title), el('p', 'No runs available for this step.'));
}
$('pdf').onclick = () => {
  preparePrint();
  window.print();
};
window.addEventListener('beforeprint', preparePrint);
window.addEventListener('afterprint', () => $('printArea').replaceChildren());
window.addEventListener('beforeunload', (e) => {
  if (online && changes.size) {
    e.preventDefault();
    e.returnValue = '';
  }
});
guard(async () => {
  loadReport(payload.data || (await request(endpoint)));
  for (const [key,value] of payload.responseView?.preferred || []) preferred.set(key,value);
  if (responseMode) {
    const scope=$('printScope');scope.add(new Option('Current comparison','selection'),0);scope.value='selection';
  }
  for (const c of payload.edits || []) {
    if ('member' in c) changes.set(teacherKey(c.member,c.question,c.maximum),c);
    else if ('question' in c) {
      const ids=addedQuestions.get(c.result) || new Set(); ids.add(c.question); addedQuestions.set(c.result,ids);
      changes.set(JSON.stringify([c.trial,c.result,'question',c.question]), c);
    } else changes.set(JSON.stringify([c.trial,c.result,c.criterion]), c);
  }
  start(payload.focus || query.get('run'));
  note(
    online
      ? ''
      : (changes.size ? changes.size + ' offline edits. ' : '') +
          'Offline report · Download reviewed HTML after editing. You can import that file in the live comparison.',
  );
  if (!data.trials.length) note('Run a model on this batch to start comparing outputs.');
})();
