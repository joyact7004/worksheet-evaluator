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
  changes = new Map(),
  urls = new Set();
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
function score(t) {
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
  for (const t of data.trials.filter((x) => x.step === s && x.group === g)) {
    if (!by.has(t.model)) by.set(t.model, []);
    by.get(t.model).push(t);
  }
  return [...by.values()].map(
    (a) => a.find((t) => t.id === preferred.get(key(s, g, a[0].model))) || a.filter(done).at(-1) || a.at(-1),
  );
}
function choose(t) {
  step = t.step;
  group = t.group;
  current = t.id;
  preferred.set(key(step, group, t.model), t.id);
}
function view(s) {
  step = s;
  group = data.trials.filter((t) => t.step === s).at(-1)?.group;
  current = runs(s, group)[0]?.id;
  render();
}
function labelUnit(t, u, i) {
  return t.step === 'rubric' ? 'Key ' + (i + 1) : u.copies.join(', ');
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
  const valid = ts.filter(
      (t) => done(t) && ['cost', 'time'].every((k) => measure(t, k).n === t.units.length),
    ),
    h = Math.max(250, valid.length * 28 + 65);
  const s = draw(
    720,
    h,
    'Mean cost in rupees versus mean time in seconds; select a model to inspect accuracy',
  );
  const x0 = 65,
    y0 = h - 44,
    x1 = print ? 480 : 505,
    y1 = 16,
    dx = x1 - x0,
    dy = y0 - y1;
  const xmax = scaleMax(Math.max(0, ...valid.map((t) => measure(t, 'cost').avg))),
    ymax = scaleMax(Math.max(0, ...valid.map((t) => measure(t, 'time').avg)));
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
  if (!valid.length) {
    txt(s, (x0 + x1) / 2, (y0 + y1) / 2, 'Awaiting complete cost and time', { 'text-anchor': 'middle' });
    return s;
  }
  const marks = [];
  valid.forEach((t, i) => {
    const c = measure(t, 'cost').avg,
      sec = measure(t, 'time').avg,
      x = x0 + (dx * c) / xmax,
      y = y0 - (dy * sec) / ymax,
      sc = score(t),
      active = t.id === id;
    if (active || print) {
      const boxX = x1 + 21,
        boxY = print ? 12 + (i * (h - 36)) / valid.length : Math.min(h - 55, Math.max(8, y - 20)),
        height = print ? 24 : 42;
      line(s, x, y, boxX, boxY + height / 2, t.color, { 'stroke-width': 1.4 });
      s.append(svg('rect', { x: boxX, y: boxY, width: 181, height, rx: 5, fill: 'white', stroke: t.color }));
      txt(s, boxX + 7, boxY + 16, print ? t.name + ' · ' + pct(sc) : t.name, {
        'font-size': print ? 11 : 13,
        fill: t.color,
        'font-weight': 700,
      });
      if (!print)
        txt(s, boxX + 7, boxY + 33, pct(sc) + ' · ' + sc.n + '/' + sc.total + ' reviewed', {
          'font-size': 12,
        });
    }
    const p = svg('circle', {
      cx: x,
      cy: y,
      r: active ? 7 : 6,
      fill: t.color,
      stroke: 'white',
      'stroke-width': 2,
      tabindex: print ? -1 : 0,
      role: 'button',
      'aria-label': t.name + ' · ' + money(c) + ' · ' + seconds(sec) + ' · ' + pct(sc),
    });
    p.append(svg('title', {}, t.name + ' · ' + money(c) + ' · ' + seconds(sec) + ' · ' + pct(sc)));
    if (!print) {
      const pick = () => {
        choose(t);
        render();
      };
      p.onclick = pick;
      p.onkeydown = (e) => {
        if (['Enter', ' '].includes(e.key)) {
          e.preventDefault();
          pick();
        }
      };
      p.style.cursor = 'pointer';
    }
    marks.push(p);
  });
  s.append(...marks);
  return s;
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
    b.append(row, tr, el('small', sc.yes + ' correct · ' + sc.n + '/' + sc.total + ' reviewed'));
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
  for (let start = 0; start < t.units.length; start += 12) {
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
          fill: isCost ? '#2969b1' : '#23836c',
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
function table(t, print = false) {
  const table = el('table'),
    head = table.createTHead().insertRow(),
    keys = data.criteria[t.step];
  ['Unit', 'Result', ...keys].forEach((x) => head.append(el('th', x)));
  const body = table.createTBody();
  t.units.forEach((u, i) => {
    const row = body.insertRow(),
      tag = labelUnit(t, u, i);
    row.insertCell().textContent = tag;
    const col = row.insertCell();
    col.append(el('span', valueText(t, u)));
    if (t.step === 'rubric') col.append(el('small', ' · ' + u.copies.join(', ')));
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
    for (const [j, k] of keys.entries()) {
      const cell = row.insertCell(),
        val = answer(t, u, k);
      if (print) {
        cell.textContent = val == null ? 'Unreviewed' : val ? 'Yes' : 'No';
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
  ts[0].units.forEach((u, i) => {
    const row = body.insertRow();
    row.insertCell().textContent = labelUnit(ts[0], u, i);
    for (const t of ts) {
      const target = t.units[i],
        cell = row.insertCell(),
        a = labels.map((k) => answer(t, target, k)),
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
function render() {
  revoke();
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
  $('config').hidden = !online || step === 'identify';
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
        groups.map((g, i) => [g, 'Input set ' + (i + 1) + ' · ' + g.slice(0, 6)]),
        group,
        (v) => {
          group = v;
          current = null;
          render();
        },
      ),
    );
  if (t) {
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
      .filter((v) => v.step === step && v.group === group && v.model === t.model)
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
  $('matrix').replaceChildren(matrix(ts));
  $('scatter').replaceChildren(scatter(ts, current));
  $('accuracy').replaceChildren(accuracy(ts, current));
  $('plotHint').textContent =
    (groups.length > 1 ? 'Runs with different model inputs are in separate comparison sets. ' : '') +
    'Points use mean INR and mean seconds per unit. Only finished runs with both metrics for every unit appear. Select a point or a model in the accuracy chart.';
  $('runTitle').textContent = t ? t.name + ' · per-unit results' : 'No runs for this step';
  $('runDate').textContent = t ? timeLabel(t) + ' · ' + t.id.slice(0, 8) : '';
  $('runDownload').hidden = !online || !t;
  $('sourceFile').hidden = online || !payload.packaged || payload.focus !== current;
  $('bars').replaceChildren(...(t ? [bars(t, 'cost'), bars(t, 'time')] : []));
  $('review').replaceChildren(...(t ? [table(t)] : []));
  $('rule').textContent =
    step === 'identify'
      ? 'Yes means the model identified the correct roll number. Select the same answer again to clear it. Unreviewed copies are excluded.'
      : 'A unit is correct when every criterion is Yes. Only fully reviewed units enter the percentage. Select an answer again to clear it.';
}
function start(focus) {
  const t = data.trials.find((t) => t.id === focus) || data.trials.at(-1);
  if (t) choose(t);
  else step = 'identify';
  if (!focus && online && Object.hasOwn(data.steps, query.get('step'))) view(query.get('step'));
  else render();
}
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
  p.textContent = JSON.stringify({ data, focus: current, edits: [...changes.values()] }).replace(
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
async function saveCells(cells) {
  if (!cells.length || saving) return;
  saving = true;
  render();
  try {
    await request(endpoint + '/ratings', { changes: cells });
    data = await request(endpoint);
    for (const cell of cells) {
      const k = JSON.stringify([cell.trial, cell.result, cell.criterion]);
      if (changes.get(k)?.value === cell.value) changes.delete(k);
    }
    note('Manual accuracy saved to the Lab.');
  } finally {
    saving = false;
    render();
  }
}
$('save').onclick = guard(() => saveCells([...changes.values()]));
$('snapshot').onclick = guard(snapshot);
$('refresh').onclick = guard(async () => {
  if (changes.size) throw Error('Save your current edits before refreshing.');
  const focus = current;
  data = await request(endpoint);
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
  data = await request(endpoint);
  render();
  note('Criteria saved for this step. Unchanged criteria retain their scores.');
});
function preparePrint() {
  if (!data) return;
  const area = $('printArea');
  area.replaceChildren();
  for (const s of $('printScope').value === 'all' ? Object.keys(data.steps) : [step])
    for (const [i, g] of cohorts(s).entries()) {
      const ts = runs(s, g),
        part = el('section', null, 'printStep');
      part.append(
        el('small', data.title + ' · Input set ' + (i + 1) + ' · ' + g.slice(0, 6)),
        el('h1', data.steps[s]),
        el(
          'p',
          'Mean INR per unit vs mean seconds per unit. Accuracy is calculated from fully reviewed units.',
        ),
      );
      const comp = el('div', null, 'compare'),
        side = el('div');
      side.append(el('h3', 'Manual accuracy'), accuracy(ts, null, true));
      comp.append(scatter(ts, null, true), side);
      part.append(comp, el('h3', 'Accuracy by unit'), matrix(ts, true));
      area.append(part);
      for (const t of ts) {
        const r = el('article', null, 'printRun'),
          sc = score(t);
        r.append(
          el('small', data.title + ' · ' + data.steps[s] + ' · ' + timeLabel(t) + ' · ' + t.id.slice(0, 8)),
          el('h2', t.name + ' · ' + pct(sc) + ' accuracy'),
          el('p', sc.n + '/' + sc.total + ' fully reviewed'),
        );
        const d = el('div', null, 'duo');
        d.append(bars(t, 'cost'), bars(t, 'time'));
        r.append(d, table(t, true), el('h3', 'Model responses'));
        t.units.forEach((u, j) => {
          r.append(
            el('h4', labelUnit(t, u, j)),
            el('p', flatten(u.output) || u.error || u.status, 'printEvidence'),
          );
        });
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
  data = payload.data || (await request(endpoint));
  for (const c of payload.edits || []) changes.set(JSON.stringify([c.trial, c.result, c.criterion]), c);
  start(payload.focus || query.get('run'));
  note(
    online
      ? ''
      : (changes.size ? changes.size + ' offline edits. ' : '') +
          'Offline report · Download reviewed HTML after editing. You can import that file in the live comparison.',
  );
  if (!data.trials.length) note('Run a model on this batch to start comparing outputs.');
})();
