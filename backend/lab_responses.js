'use strict';

function copyName(code) {
  return data.copyLabels?.[code] || code.replace(/^C0*(\d+)$/, 'Worksheet $1');
}
function copyNames(codes) {
  return codes.map(copyName).join(' / ');
}
function responseQuestionId(id) {
  return String(id).trim().toLowerCase().replace(/^(?:question|ques|q)\s*[.:]?\s*(?=\d)/,'')
    .replace(/\s*\(\s*([a-z0-9]+)\s*\)/g,'.$1').replace(/\s*\.\s*/g,'.').replace(/[.):]+$/,'');
}

// The PDF is the unit of rubric generation. A student worksheet is the unit of every other stage.
function comparisonUnits(stage, trials) {
  const units = new Map();
  for (const t of trials) for (const u of t.units) {
    const isKey = stage === 'rubric';
    const id = isKey ? (u.sourceSha || JSON.stringify(u.copies)) : u.copies[0];
    if (!units.has(id)) units.set(id, {id, copies:new Set(), byModel:new Map(), title:null});
    const entry = units.get(id);
    u.copies.forEach(c => entry.copies.add(c));
    entry.byModel.set(t.id,u);
    if (isKey && !entry.title) entry.title = u.key || u.output?.worksheet_title;
  }
  return [...units.values()].map((entry,i) => ({
    ...entry, label:stage === 'rubric' ? 'Key '+(i+1)+(entry.title ? ' · '+entry.title : '') : copyName(entry.id),
  }));
}
function responseQuestions(stage, unit) {
  const ids = new Map();
  if (stage !== 'identify') for (const u of unit.byModel.values()) {
    const questions = stage === 'transcribe' ? Object.keys(u.questions || {}) : (u.output?.items || []).map(q=>q.question_id);
    for (const id of questions) if (!ids.has(responseQuestionId(id))) ids.set(responseQuestionId(id),String(id));
  }
  return [...ids].sort(([a],[b])=>a.localeCompare(b,'en',{numeric:true}));
}
function responseFacts(card, pairs) {
  const dl=el('dl');
  for (const [label,value] of pairs) {
    if (value == null || value === '') continue;
    dl.append(el('dt',label),el('dd',value));
  }
  card.append(dl);
}
function inlineQuestionScore(t, u, id, print) {
  const review = questionReview(t,u,id);
  if (print) return el('p',review?.score == null ? 'Unscored' : 'Reviewer score · '+review.score+' / 5','hint');
  const choices = [['','Unscored'], ...[0,1,2,3,4,5].map(score=>[String(score),score+' / 5'])];
  const field = select('Reviewer score',choices,String(review?.score ?? ''),v=>{
    const latest = questionReview(t,u,id);
    editQuestion(t,u,id,{wrong_words:'',remarks:'',...latest,score:v==='' ? null : Number(v)});
  });
  field.querySelector('select').setAttribute('aria-label',t.name+' · '+id+' · Reviewer score');
  field.querySelector('select').disabled=saving;
  return field;
}

function sharedTeacherFields(unit, question, redraw) {
  const scales = new Map();
  for (const u of unit.byModel.values()) {
    if (u.status !== 'done') continue;
    for (const item of u.output?.items || []) {
      if (responseQuestionId(item.question_id)===question) scales.set(item.max_marks,{member:u.member,item});
    }
  }
  const fields = [];
  for (const [maximum,{member,item}] of [...scales].sort(([a],[b])=>a-b)) {
    const label = 'Teacher mark out of '+maximum;
    const field = el('label',label,'sharedTeacherMark');
    field.append(teacherMarkInput(member,item,label,redraw,true));
    fields.push(field);
  }
  return fields;
}
function modelResponseCard(t, unit, question, print) {
  const u=unit.byModel.get(t.id), card=el('article',null,'responseCard');
  card.style.setProperty('--model-color',t.color);
  card.append(el('h3',t.name));
  const history=print ? [] : data.trials.filter(v=>v.step===t.step && v.model===t.model && (!group || v.group===group)).reverse();
  if (history.length>1) {
    const run=select('Run for '+t.name,history.map(v=>[v.id,timeLabel(v)+' · '+v.id.slice(0,7)]),t.id,id=>{
      choose(history.find(v=>v.id===id)); render();
    });
    card.append(run);
  } else card.append(el('small',timeLabel(t)+' · '+t.id.slice(0,7)));
  if (!u) {card.append(el('p','No run result for this '+(t.step==='rubric'?'key.':'worksheet.'),'hint'));return card;}
  if (u.status!=='done' || u.output==null) {
    card.append(el('p','Run status · '+u.status,'hint'));
    if (u.error) card.append(el('p',u.error,'out'));
    if (u.output!=null) card.append(el('p',flatten(u.output),'out'));
    return card;
  }
  if (!group && cohorts(t.step).length>1) card.append(el('small',' · Input set '+(cohorts(t.step).indexOf(t.group)+1)));
  if (t.step==='identify') {
    const o=u.output, h=o.heading || {};
    responseFacts(card,[['Student',o.student_name || h.student_name],['Roll number',o.detected_roll || h.roll_number || 'No roll returned'],
      ['Subject',h.subject],['Test',o.test || h.worksheet_title],['Identification',o.identity_state],['Reason',o.reason]]);
    const full=el(print?'div':'details');
    if (!print) full.append(el('summary','Full identification response'));
    full.append(el('div',flatten(o),'out'));card.append(full);
    const criterion = data.criteria.identify[0], value = answer(t,u,criterion);
    if (print) card.append(el('p',criterion+' · '+(value==null ? 'Unscored' : value ? 'Yes' : 'No'),'hint'));
    else {
      const field = select(criterion,[['','Unscored'],['yes','Yes'],['no','No']],value==null?'':value?'yes':'no',v=>{
        rating(t,u,criterion,v==='' ? null : v==='yes');
        $('refresh').disabled=changes.size>0 || saving;
      });
      field.querySelector('select').disabled=saving;
      card.append(field);
    }
    return card;
  }
  if (!question) {
    card.append(el('div',flatten(u.output),'out'));
    return card;
  }
  if (t.step==='transcribe') {
    const matches=Object.entries(u.questions || {}).filter(([id])=>responseQuestionId(id)===question);
    if (!matches.some(([,v])=>v.trim())) card.append(el('p','No aligned excerpt. Select Full response to inspect the original transcript.','hint'));
    for (const [id,v] of matches) {
      if (v.trim()) card.append(el('div',v,'out'));
      card.append(inlineQuestionScore(t,u,id,print));
    }
    return card;
  }
  const items=(u.output.items || []).filter(q=>responseQuestionId(q.question_id)===question);
  if (!items.length) card.append(el('p','Question absent from this response.','hint'));
  for (const q of items) {
    if (t.step==='rubric') {
      rubricDecision(card,q);
      card.append(inlineQuestionScore(t,u,q.question_id,print));
    }
    else {
      const teacher=teacherMark(u.member,q);
      const rubricItem=u.reference?.rubric?.items?.find(v=>v.question_id===q.question_id);
      if (rubricItem?.question_summary) card.append(el('p',rubricItem.question_summary,'hint'));
      const metrics=el('dl',null,'responseMarkMetrics');
      for (const [label,value] of [['AI mark',q.awarded_marks+' / '+q.max_marks],['Teacher mark',teacher ?? '—'],
        ['AI − teacher',signedDifference(q.awarded_marks,teacher)],['Question accuracy',questionAccuracy(q,teacher)]]) {
        const metric=el('div');
        metric.append(el('dt',label),el('dd',value));
        metrics.append(metric);
      }
      card.append(metrics);
      responseFacts(card,[['Student answer',q.student_answer || 'No answer recorded'],['Expected answer',q.expected_answer],
        ['Reason for marks',q.reason],['Evidence',q.evidence],
        ['Review flag',q.review_required ? (q.review_reason || 'Flagged') : 'Clear']]);
    }
  }
  return card;
}
function responseGrid(ts,unit,q,print) {
  return ts.map(t=>modelResponseCard(t,unit,q,print));
}
function renderResponses(ts) {
  const units=comparisonUnits(step,ts);
  const selection=responseSelections[step] || {};
  const unit=units.find(v=>v.id===selection.unit) || units[0];
  const controls=$('responseControls'), cards=$('responseCards');
  controls.replaceChildren(); cards.replaceChildren();
  $('responseContext').textContent='';
  if (!unit) {cards.append(el('p','No model responses for this step yet.','hint'));return;}
  const options=responseQuestions(step,unit);
  const wanted=options.some(([id])=>id===selection.question) || selection.question==='' ? selection.question : options[0]?.[0] || '';
  responseSelections[step]={unit:unit.id,question:wanted};
  controls.append(select(step==='rubric'?'Answer key':'Worksheet',units.map(v=>[v.id,v.label]),unit.id,id=>{
    responseSelections[step]={unit:id,question:wanted};renderResponses(ts);
  }));
  let hint='';
  if (step!=='identify') {
    const stage=step;
    const go=q=>{responseSelections[stage].question=q;renderResponses(runs(stage,group));};
    const index=options.findIndex(([id])=>id===wanted);
    const last=index>=0 && index===options.length-1;
    controls.append(select('Question',[...options.map(([id,label])=>[id,'Question '+label]),['','Full response']],wanted,go));
    if (stage==='grade' && wanted) {
      const fields=sharedTeacherFields(unit,wanted,()=>{
        cards.replaceChildren(...responseGrid(ts,unit,wanted,false));
        next.disabled=saving || (last && !online) || Boolean(controls.querySelector('.sharedTeacherMark input:invalid'));
      });
      controls.append(...fields);
      if (fields.length>1) hint='Graders used different maxima. Each teacher mark applies to its own scale. ';
      if (fields.length) hint+=online ? (last ? 'Save scores to finish this worksheet.' : 'Next question saves pending scores to the Lab.')
        : 'Download reviewed HTML to keep your scores after closing this report.';
    }
    const prev=button('Previous question',()=>go(options[index-1][0]));
    const next=button(last && online ? 'Save scores' : 'Next question',async()=>{
      if (saving) return;
      if (online && changes.size) await saveCells([...changes.values()],{advanceQuestion:true});
      else if (last && online) note('All scores are saved to the Lab.');
      const selected=responseSelections[stage];
      if (!last && responseMode && step===stage && selected.unit===unit.id && selected.question===wanted)
        go(options[index+1][0]);
    });
    prev.disabled=saving || index<=0; next.disabled=saving || index<0 || (last && !online);
    controls.append(prev,next);
  }
  $('responseContext').textContent=step==='rubric' ? 'Used by '+copyNames([...unit.copies]) :
    (step==='identify' ? 'Each model’s identification for this worksheet.' : hint);
  cards.replaceChildren(...responseGrid(ts,unit,wanted,false));
}
function printResponses(area, scope) {
  const stages=scope==='all' ? Object.keys(data.steps) : [step];
  for (const stage of stages) {
    const ts=runs(stage,stage===step ? group : '');
    const selection=responseSelections[stage] || {};
    for (const unit of comparisonUnits(stage,ts)) {
      if (scope==='selection' && unit.id!==selection.unit) continue;
      const part=el('section',null,'printStep');
      part.append(el('small',data.title),el('h1',data.steps[stage]),el('h2',unit.label));
      if (stage==='rubric') part.append(el('p',copyNames([...unit.copies])));
      let questions=responseQuestions(stage,unit);
      if (scope==='selection') questions=questions.filter(([id])=>id===selection.question);
      if (!questions.length) questions=[['','Full response']];
      for (const [id,label] of questions) {
        if (id) part.append(el('h3','Question '+label,'responseQuestion'));
        const grid=el('div',null,'responseGrid');
        grid.append(...responseGrid(ts,unit,id,true));part.append(grid);
      }
      area.append(part);
    }
  }
  if (!area.children.length) area.append(el('p','No model responses for this selection.'));
}
