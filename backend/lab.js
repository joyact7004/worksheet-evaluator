"use strict";
const $ = id => document.getElementById(id);
const stages = ["identify", "rubric", "transcribe", "grade"];
const names = {identify:"Identify worksheet", rubric:"Prepare rubric", transcribe:"Transcribe answers", grade:"Grade answers"};
let token = sessionStorage.getItem("alc.lab.token") || "";
let config, runId, state, copies = [], stage = "identify", poll, messageTimer;
let opened = 0, listVersion = 0, pendingClick, busy = false;
const modelChoice = {}, objectURLs = new Map();
function modelsForStage(step) {
  return config.stage_models[step].map(id => [id, config.models[id]]);
}
const batchMode = !["single","school"].includes(new URLSearchParams(location.search).get("view"));

function node(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function note(text) {
  clearTimeout(messageTimer);
  $("status").textContent = text;
  $("status").hidden = !text;
  if (text) messageTimer = setTimeout(() => $("status").hidden = true, 8500);
}
function safe(fn) {
  return async (...args) => { try { await fn(...args); } catch (err) { note(err.message); } };
}
function button(title, click) {
  const e = node("button", title);
  e.type = "button"; e.onclick = safe(click);
  return e;
}
function signOut() {
  clearTimeout(poll); opened++; listVersion++; runId = null; state = null;
  token = ""; sessionStorage.removeItem("alc.lab.token");
  $("desk").hidden = true; $("stageNav").hidden = true; $("login").hidden = false;
  document.querySelector(".ws-drawer[open]")?.close();document.body.classList.add("signed-out");
  releaseURLs();
  if (typeof stopBatch === "function") stopBatch();
}
async function api(path, options = {}) {
  const headers = {...options.headers};
  if (token) headers.Authorization = "Bearer " + token;
  if (options.json !== undefined) {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(options.json);
  }
  const r = await fetch(path, {...options, headers, cache:"no-store"});
  if (!r.ok) {
    if (r.status === 401 && token) signOut();
    const data = await r.json().catch(() => ({}));
    if (data.ocr_error) throw Error(data.ocr_error.message + " " + data.ocr_error.action);
    throw Error(typeof data.detail === "string" ? data.detail : "Request failed (" + r.status + ").");
  }
  if (options.blob) return r.blob();
  return r.status === 204 ? null : r.json();
}
const base = () => "/lab/api/runs/" + runId;
function releaseURLs() {
  for (const pending of objectURLs.values()) pending.then(src=>URL.revokeObjectURL(src)).catch(()=>{});
  objectURLs.clear();
}
async function attachBlob(element, url) {
  let pending = objectURLs.get(url);
  if (!pending) {
    pending = api(url, {blob:true}).then(blob=>URL.createObjectURL(blob));
    objectURLs.set(url,pending);
  }
  element.dataset.preview=url;
  try {
    const src=await pending;
    if(element.isConnected && element.dataset.preview===url)element.src=src;
  } catch(error) {
    if(objectURLs.get(url)===pending)objectURLs.delete(url);
    throw error;
  }
}
function show(title, body) {
  $("viewTitle").textContent = title; $("viewBody").replaceChildren(body);
  if (!$("viewer").open) $("viewer").showModal();
}
function currentSource() { return state.catalog.find(s => s.sha === state.selection.source); }
const rupees = n => n == null ? "Unavailable" : "₹" + n.toLocaleString("en-IN",
  n!==0 && Math.abs(n)<0.0001 ? {maximumSignificantDigits:4} : {maximumFractionDigits:4});
function metricCost(a) {
  const usd = a.provider === "Desktop Codex" ? a.usage?.estimated_usd : a.usage?.cost;
  return usd == null ? null : usd * a.fx;
}
function resultView(output) {
  const box = node("div");
  if(output.identity_state){
    box.append(node("p",output.test),node("p",[output.identity_state,output.detected_roll,output.student_name].filter(Boolean).join(" · ")));
    if(output.ocr_error)box.append(node("p",output.ocr_error.code+" · "+output.ocr_error.action,"hint"));
    else if(output.reason)box.append(node("p",output.reason,"warning"));
    return box;
  }
  if (typeof output === "string") { box.append(node("pre", output, "out")); return box; }
  if (output.heading) {
    const h = output.heading;
    box.append(node("p", [h.class_label,h.subject,h.chapter,h.worksheet_title,h.worksheet_number].filter(Boolean).join(" · ")));
    box.append(node("pre", h.header_text || "No legible header text.", "out"));
    box.append(node("p", output.matching_titles?.length === 1 ? "Matched · " + output.matching_titles[0] :
      (output.matching_titles?.length ? "Multiple keys match. Choose a source manually." : "No matching key. Choose a source manually."), "summary"));
    if (h.uncertainties?.length) box.append(node("p", h.uncertainties.join(" · "), "warning"));
  } else if (Array.isArray(output.items)) {
    const grading = output.score !== undefined;
    box.append(node("p", (grading ? output.score + " / " : "") + output.max_score + " marks · " + output.items.length + " items", "badge"));
    const items = node("div", undefined, "out");
    for (const item of output.items) {
      const details = node("details", undefined, "detail");
      details.append(node("summary", "Q " + item.question_id + "  ·  " + (grading ? item.awarded_marks + "/" : "") + item.max_marks + (item.review_required ? "  ·  Flagged" : "")));
      for (const [k,label] of [["question_summary","Question"],["student_answer","Student"],["expected_answer","Expected"],["scoring_guidance","Marking guidance"],["reason","Feedback"],["evidence","Evidence"],["review_reason","Review"]]) {
        if (item[k]) details.append(node("p", label + " · " + item[k]));
      }
      items.append(details);
    }
    box.append(items);
  }
  return box;
}
function options(select, entries, value) {
  select.replaceChildren(...entries.map(([v,n]) => new Option(n,v)));
  if (entries.some(([v]) => v === value)) select.value = value;
}
async function refresh(id = runId) {
  if (!id) return;
  const fresh = await api("/lab/api/runs/" + id);
  if (id !== runId) return;
  state = fresh; render();
  clearTimeout(poll);
  if (state.attempts.some(a => ["queued","running"].includes(a.status))) {
    poll = setTimeout(safe(() => refresh(id)), 1800);
  }
}
async function openCopy() {
  const ticket = ++opened; clearTimeout(poll); runId = null; state = null; pendingClick = null; busy = false;
  delete modelChoice.schoolRoll;
  releaseURLs();
  $("worksheet").hidden = $("stageNav").hidden = true;
  const copy = copies.find(x => x.submission_id === $("sub").value);
  if (!copy) return;
  const result = await api("/lab/api/open/" + copy.submission_id, {method:"POST"});
  if (ticket !== opened) return;
  runId = result.id; stage = "identify";
  $("student").textContent = copy.student_name;
  $("subject").textContent = [copy.class_name, copy.subject, copy.worksheet_title].filter(Boolean).join(" · ");
  await refresh();
  if (ticket === opened) $("worksheet").hidden = $("stageNav").hidden = false;
}
async function loadCopies() {
  const ticket = ++listVersion; opened++; clearTimeout(poll); runId = null; state = null; $("worksheet").hidden = $("stageNav").hidden = true;
  const list = await api("/admin/submissions?date=" + $("date").value);
  if (ticket !== listVersion) return;
  copies = list.filter(x => x.status !== "UPLOADING");
  if (batchMode) {
    $("batchDesk").hidden=false;$("singleFilter").hidden=true;$("empty").hidden=true;
    await loadBatchPage();return;
  }
  options($("sub"), copies.map(x=>[x.submission_id,x.student_name + " · " + (x.subject || x.worksheet_title)]));
  $("empty").hidden = !!copies.length; await openCopy();
}
async function start() {
  config = await api("/lab/api/config");
  if (new URLSearchParams(location.search).get("view") === "school") {
    location.replace("/lab/school"+location.hash);
    return;
  }
  $("login").hidden = true; $("desk").hidden = false; document.body.classList.remove("signed-out");
  $("connection").hidden = config.configured;
  $("connection").textContent = config.configuration_error || "Model calls need an OpenRouter key on the server.";
  $("date").value = config.latest_upload_date || new Intl.DateTimeFormat("en-CA",{timeZone:"Asia/Kolkata",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());
  await loadCopies();
}
async function choose(which, ref, next) {
  const id = runId;
  await api(base()+"/selection",{method:"PUT",json:{stage:which,ref,revision:state.revision}});
  if (id !== runId) return;
  if (next) stage = next;
  await refresh(id);
}
function addSourceUI(box) {
  const src = currentSource(), select = node("select");
  options(select, [["","Select an answer key"],...state.catalog.map(s=>[s.sha,s.title])], src?.sha || "");
  select.onchange = safe(async()=>{if (select.value) await choose("source",select.value);});
  const label = node("label","Answer-key source"); label.append(select); box.append(label);
  const actions = node("div",undefined,"actions");
  if (src?.page_count) actions.append(button("View PDF",async()=>{
    const frame = node("iframe"); frame.title = src.title; show(src.title,frame); await attachBlob(frame,base()+"/pdf?sha="+src.sha);
  }));
  const upload = (attach) => {
    const field = node("input");field.type="file";field.accept="application/pdf";
    const id = runId, expected = attach ? src.sha : "";
    field.onchange = safe(async()=>{
      const file = field.files[0]; if (!file || id !== runId) return;
      const title = attach ? src.title : window.prompt("Worksheet title including class, subject and chapter",file.name.replace(/\.pdf$/i,""));
      if (!title?.trim()) return;
      const added = await api("/lab/api/sources?" + new URLSearchParams({title,expected_sha:expected}),{method:"POST",body:file,headers:{"Content-Type":"application/pdf"}});
      if (id === runId) await choose("source",added.sha);
    });
    field.click();
  };
  if (src && !src.page_count) actions.append(button("Attach original PDF",()=>upload(true)));
  actions.append(button("Add a new PDF",()=>upload(false))); box.append(actions);
  if (!src) return;
  const refs = [...src.versions.map(v=>["registered:"+v.id,v.label]),...state.variants.map(v=>[v.id,(config.models[v.model]||v.model)+" · "+v.created_at])];
  if (refs.length) {
    const r = node("select"); options(r,refs,state.selection.rubric);
    const l=node("label","Saved rubric versions");l.append(r);box.append(l);
    const buttons=node("div",undefined,"actions");
    buttons.append(button("Inspect rubric",async()=>show("Saved rubric",resultView(await api(base()+"/rubric?ref="+encodeURIComponent(r.value))))),
      button("Use saved rubric & continue",()=>choose("rubric",r.value,"transcribe")));
    box.append(buttons,node("p","Reusing a saved version makes no model call.","hint"));
  }
  if(src.page_count){
    box.append(button("Import cached JSON",()=>{
      const file=node("input");file.type="file";file.accept=".json,application/json";
      const id=runId;
      file.onchange=safe(async()=>{
        if(!file.files[0] || id!==runId)return;
        const key=JSON.parse(await file.files[0].text());
        await api(base()+"/import-rubric?source_sha="+src.sha,{method:"POST",json:key});
        await refresh(id);
      });file.click();
    }));
  }
}
function renderInput() {
  const box=$("input");box.replaceChildren();
  if (stage==="identify" || stage==="transcribe") {
    const crop=stage==="identify", img=node("img",undefined,"preview");
    img.alt=crop?"Exact first-page header crop":"Student worksheet page";
    const url=page=>base()+"/image/"+page+(crop?"?crop=true":"");
    box.append(node("p",crop?"Top "+config.crop_percent+"% of page 1, after orientation correction.":state.page_count+" student pages · blind transcription","hint"));
    if(!crop && state.page_count>1){
      const sel=node("select");sel.setAttribute("aria-label","Preview page");
      options(sel,Array.from({length:state.page_count},(_,i)=>[String(i+1),"Page "+(i+1)]));
      sel.onchange=safe(()=>attachBlob(img,url(sel.value)));box.append(sel);
    }
    box.append(img); safe(()=>attachBlob(img,url(1)))();
    if(crop && state.school)box.append(node("p","The test and answer key were selected at upload. Identification reads the roll number.","hint"));
    else if(crop)box.append(node("p",state.catalog.length+" answer-key sources available for matching.","hint"),
      button("Manage answer-key sources",()=>{stage="rubric";render();}));
  } else if(stage==="rubric" && state.school){
    box.append(node("p","Teacher-published rubric pinned at upload.","hint"),
      button("Inspect published rubric",async()=>show("Published rubric",resultView(await api(base()+"/rubric?ref="+encodeURIComponent(state.selection.rubric))))),
      button("Use published rubric & continue",()=>choose("rubric",state.selection.rubric,"transcribe")));
  } else if(stage==="rubric") addSourceUI(box);
  else {
    const src=currentSource(), s=state.selection;
    box.append(node("p",src?.title || "Choose an answer-key source under Prepare rubric.","hint"));
    if(s.rubric) box.append(button("Inspect selected rubric",async()=>show("Pinned rubric",resultView(await api(base()+"/rubric?ref="+encodeURIComponent(s.rubric))))));
    if(s.transcribe) box.append(button("Inspect selected transcript",()=>show("Pinned transcript",resultView(state.attempts.find(a=>a.id===s.transcribe).output))));
    if(!s.rubric || !s.transcribe)box.append(node("p","Select a saved rubric and a transcript to enable grading.","hint"));
  }
}
function render(){
  if(!state)return;
  const attempts=state.attempts, selected=state.selection, here=attempts.filter(a=>a.stage===stage);
  const setup=state.teacher_setup;
  $("teacherSetup").hidden=!setup;
  if(setup){
    const costs=setup.events.map(metricCost).filter(n=>n!=null);
    const times=setup.events.map(e=>e.elapsed).filter(n=>n!=null);
    const partial=setup.history_unknown || costs.length!==setup.events.length || times.length!==setup.events.length;
    const cost=costs.length||!partial?rupees(costs.reduce((a,b)=>a+b,0)):"Unavailable";
    const duration=times.length||!partial?times.reduce((a,b)=>a+b,0).toFixed(2)+" s":"Unavailable";
    $("teacherSetup").textContent="Teacher rubric setup · "+cost+" recorded · "+duration+" measured · "+
      setup.events.length+" recorded "+(setup.events.length===1?"attempt":"attempts")+". Reusing this version adds ₹0 in model charges."+(partial?" Some setup measurements are unavailable.":"");
  }
  const known=attempts.map(metricCost).filter(n=>n!=null);
  $("spend").textContent=known.length?rupees(known.reduce((a,b)=>a+b,0)):(attempts.length?"Unavailable":"₹0");
  $("count").textContent=attempts.length+" attempts"+(known.length<attempts.length?" · partial cost":"");
  $("stages").replaceChildren(...stages.map((s,i)=>{
    const b=button("",()=>{stage=s;render();});b.append(node("b",String(i+1).padStart(2,"0")),document.createTextNode(names[s]));
    if(stage===s)b.setAttribute("aria-current","step");return b;
  }));
  $("stageTitle").textContent=names[stage];renderInput();
  const schoolRoll=Boolean(state.school && stage==="identify");
  const models=modelsForStage(stage);
  if(schoolRoll)models.unshift(["local","Local OCR · section roster (₹0)"]);
  options($("model"),models,modelChoice[schoolRoll?"schoolRoll":stage]);
  const localRoll=schoolRoll && $("model").value==="local";
  $("model").disabled=busy;
  $("run").textContent=localRoll && state.school.retry_token ? "Retry local OCR" : "Run this step";
  $("run").disabled = busy || !config.configured || (stage==="rubric" && !currentSource()?.page_count) ||
    (stage==="grade" && !(selected.rubric && selected.transcribe));
  $("runHint").textContent = "Runs only "+names[stage].toLowerCase()+". Choose another model here to compare the same inputs.";
  if(localRoll){
    const issue=state.school.ocr_error;
    $("run").disabled=busy || (state.school.identity_state==="review" && !state.school.retry_token);
    $("runHint").textContent=issue ? issue.code+" · "+issue.message+" "+issue.action+" You can also choose a model to read this header." :
      "The selected test supplies the key. Only the roll number is read, at ₹0 model cost.";
    if(issue){
      const review=node("a","Open Roll review","ws-action");
      review.href="/lab/school#roll-review";$("input").append(review);
    }
  }else if(schoolRoll){
    $("runHint").textContent="Sends only the first-page header to "+config.models[$("model").value]+". OpenRouter usage and cost appear on this attempt.";
  }else if(state.school && ["grade","transcribe"].includes(stage) && !["matched","confirmed"].includes(state.school.identity_state)){
    $("run").disabled=true;$("runHint").textContent="Identify the student or confirm the roll in Class & teacher management.";
  }
  $("pinned").textContent = selected[stage]?"An output is selected for this stage.":"";
  $("compCount").textContent=here.length+" attempt"+(here.length===1?"":"s");
  const cards=here.slice().reverse().map(a=>{
    const card=node("article",undefined,"paper result"+(selected[stage]===a.id?" selected":""));
    const model=config.models[a.model]||a.model;
    card.append(node("h3",model),node("p",[a.status,selected[stage]===a.id?"Selected":"",a.provider,a.created_at].filter(Boolean).join(" · "),"meta"));
    const m=node("div",undefined,"metrics"), cost=metricCost(a);
    m.append(node("b",rupees(cost)),node("span",a.elapsed==null?"Time pending":a.elapsed.toFixed(2)+" s"),
      node("span",a.usage?.total_tokens==null?"Tokens —":a.usage.total_tokens.toLocaleString()+" tokens"));card.append(m);
    if(cost!=null && a.model!=="Imported JSON" && a.model!=="Local roll OCR")card.append(node("p","Converted at ₹"+a.fx+" / USD","meta"));
    if(a.error)card.append(node("p",a.error,"warning"));
    if(a.output!=null)card.append(resultView(a.output));
    card.append(button("Inspect attempt",()=>show(model+" · "+names[a.stage],node("pre",JSON.stringify({
      attempt:a.id,model:a.model,provider:a.provider,inputs:a.input,source_pdf_sha256:a.source_sha,
      generation_id:a.generation_id,usage:a.usage,output:a.output,raw_output:a.raw_output,error:a.error},null,2)))));
    if(a.status==="done"){
      if(schoolRoll && (a.input.identification_mode==="school_roll" || a.output?.identity_state==="candidate")){
        const resolved=["matched","confirmed"].includes(state.school.identity_state);
        if(a.output?.identity_state==="candidate" && (!resolved || a.output.detected_roll===state.school.detected_roll)){
          card.append(button(resolved?"Use output & continue":"Confirm student & continue",()=>choose(stage,a.id,"rubric")));
        }else if(a.output?.identity_state==="candidate"){
          card.append(node("p","This roll differs from the recorded student.","warning"));
        }else{
          const review=node("a","Open Roll review","ws-action");review.href="/lab/school#roll-review";card.append(review);
        }
        return card;
      }
      if (stage==="rubric" && state.school) {
        card.append(node("p","Comparison only. Grading uses the teacher’s published rubric.","hint"));
        return card;
      }
      const next=stages[stages.indexOf(stage)+1];
      const valid=stage!=="rubric"||a.source_sha===selected.source;
      const sameGrade=stage!=="grade"||(a.input.rubric_ref===selected.rubric && a.input.transcript_ref===selected.transcribe);
      const b=button(next?"Use output & continue":"Select this evaluation",()=>choose(stage,a.id,next));b.disabled=!valid||!sameGrade;card.append(b);
      if(!valid || !sameGrade)card.append(node("p","This attempt used different selected inputs.","hint"));
    }
    return card;
  });
  $("results").replaceChildren(...(cards.length?cards:[node("p","No attempts for this step yet.","paper")]));
}
$("loginForm").onsubmit=safe(async(e)=>{
  e.preventDefault();
  const result=await api("/auth/login",{method:"POST",json:{email:$("email").value,password:$("password").value}});
  $("password").value="";
  if(result.role!=="ADMIN")throw Error("Sign in with an administrator account.");
  token=result.access_token;sessionStorage.setItem("alc.lab.token",token);await start();
});
$("date").onchange=safe(loadCopies);$("sub").onchange=safe(openCopy);
$("exportBenchmark").onclick=safe(async()=>{
  const id=runId, blob=await api(base()+"/benchmark.html",{blob:true});
  const a=node("a"), url=URL.createObjectURL(blob);
  a.href=url;a.download="lab-benchmark-"+id+".html";a.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
});
$("model").onchange=()=>{
  modelChoice[state.school && stage==="identify"?"schoolRoll":stage]=$("model").value;
  render();
};
$("close").onclick=()=>$("viewer").close();
$("run").onclick=safe(async()=>{
  if(busy || !runId)return;
  busy=true;$("run").disabled=true;
  const id=runId, signature=[id,stage,$("model").value,state.revision].join("|");
  if(pendingClick?.signature!==signature)pendingClick={signature,key:crypto.randomUUID()};
  try{
    if(state.school && stage==="identify" && $("model").value==="local"){
      const retry=state.school.retry_token;
      const resolved=["matched","confirmed"].includes(state.school.identity_state);
      const query=resolved?"?compare_id="+encodeURIComponent(pendingClick.key):(retry?"?retry_of="+encodeURIComponent(retry):"");
      await api(base()+"/roll"+query,{method:"POST"});
    }
    else await api(base()+"/attempts",{method:"POST",json:{stage,model:$("model").value,revision:state.revision,request_id:pendingClick.key}});
    pendingClick=null;
  }finally{
    busy=false;if(id===runId)await refresh(id);
  }
});
if(token)window.addEventListener("DOMContentLoaded",safe(start),{once:true});
