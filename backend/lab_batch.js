"use strict";
let cohort=null, trial=null, batchTimer, batchVersion=0, batchBusy=false, trialRequest=null, createRequest=null;
const batchRoot="/lab/api/batches";
const batchNames={identify:"Identification",transcribe:"Transcription",grade:"Grading",rubric:"Rubric generation"};
const batchURL=()=>batchRoot+"/"+cohort.id;
const copyTag=m=>"C"+String(m.position).padStart(2,"0");
const modelLabel=id=>config.models[id]||id;
const isDesktop=t=>t?.request_id?.startsWith("desktop:");
function stopBatch(){clearTimeout(batchTimer);batchVersion++;cohort=trial=null;trialRequest=createRequest=null;}
function renderPicker(){
  const box=$("batchCopies");
  box.replaceChildren(...copies.map(c=>{
    const label=node("label"),check=node("input");check.type="checkbox";check.value=c.submission_id;check.checked=c.status==="PENDING";
    label.append(check,document.createTextNode([c.student_name,c.subject,c.worksheet_title,c.status].filter(Boolean).join(" · ")));return label;
  }));
  if(!copies.length)box.append(node("p","No uploaded worksheets for this date."));
  $("batchName").value="Worksheet batch · "+$("date").value;
}
async function loadBatchPage(preferred){
  renderPicker();const version=++batchVersion;
  const list=await api(batchRoot);if(version!==batchVersion)return;
  options($("batchList"),[["","Select a batch"],...list.map(b=>[b.id,b.title+" · "+b.copies+" copies · "+b.id.slice(0,6)])],preferred||cohort?.id||list.find(b=>b.id===new URLSearchParams(location.search).get("batch"))?.id||list[0]?.id);
  $("batchCreate").open=!list.length;
  await openBatch();
}
async function openBatch(){
  clearTimeout(batchTimer);const version=++batchVersion,id=$("batchList").value;
  cohort=trial=null;trialRequest=null;$("batchWork").hidden=true;if(!id)return;
  const data=await api(batchRoot+"/"+id);if(version!==batchVersion)return;cohort=data;
  $("batchTitle").textContent=cohort.title+" · "+cohort.members.length+" copies";$("batchWork").hidden=false;
  options($("batchStage"),Object.entries(batchNames),"identify");
  options($("batchReviewStage"),[...Object.entries(batchNames),["source","Answer key for legacy worksheets"]],"identify");
  await selectBatchStage();
}
function renderBatchHistory(selected){
  const step=$("batchStage").value;
  const list=cohort.trials.filter(t=>t.stage===step);
  options($("batchHistory"),[["","Pending · new run"],...list.map(t=>[t.id,modelLabel(t.model)+" · "+t.created_at+" · "+t.id.slice(0,6)])],selected||"");
}
async function selectBatchStage(){
  const s=$("batchStage").value;
  const models=modelsForStage(s);
  if(s==="identify" && cohort.members.every(m=>m.school))models.unshift(["Local roll OCR","Local roll OCR · ₹0"]);
  options($("batchModel"),models,$("batchModel").value);
  $("batchReviewStage").value=s;await selectBatchModel();
}
async function selectBatchModel(){
  trialRequest=null;const row=cohort.trials.find(t=>t.stage===$("batchStage").value && t.model===$("batchModel").value);
  renderBatchHistory(row?.id);await openTrial();
}
async function openTrial(){
  const version=++batchVersion;clearTimeout(batchTimer);trial=null;const tid=$("batchHistory").value;
  if(tid){
    const t=await api(batchURL()+"/trials/"+tid);if(version!==batchVersion)return;
    trial=t;$("batchModel").value=t.model;
  }
  renderTrial();renderChoices();
  if(trial?.results.some(r=>["queued","running"].includes(r.status)))scheduleTrialPoll(version,tid);
}
function scheduleTrialPoll(version,tid){
  batchTimer=setTimeout(safe(async()=>{
    if(version!==batchVersion)return;
    const [t,b]=await Promise.all([api(batchURL()+"/trials/"+tid),api(batchURL())]);
    if(version!==batchVersion)return;
    trial=t;cohort=b;renderTrial();renderChoices(true);
    if(t.results.some(r=>["queued","running"].includes(r.status)))scheduleTrialPoll(version,tid);
  }),2200);
}
function renderTrial(){
  const step=$("batchStage").value, members=cohort.members, model=$("batchModel").value;
  const active=trial?.results.some(r=>["queued","running"].includes(r.status));
  $("batchRun").textContent=(trial?"Run again":"Run "+batchNames[step].toLowerCase())+(step==="rubric"?" on shared keys":" on "+members.length+" copies");
  const required={identify:[],rubric:["source"],transcribe:["identify"],grade:["identify","source","transcribe","rubric"]}[step];
  const labels={identify:"Identification",source:"Answer key",transcribe:"Transcription",rubric:"Rubric"};
  const reasons=[];
  if(isDesktop(trial))reasons.push("Imported desktop run. Select a web model to start another run.");
  for (const input of required) {
    const missing=members.filter(m=>!m.selection[input]);
    if (missing.length) reasons.push(labels[input]+" missing for "+missing.map(copyTag).join(", ")+".");
  }
  if (reasons.length) reasons.push("Choose the missing inputs under Carry reviewed outputs forward, then click Save reviewed selections.");
  if (!config.configured && model!=="Local roll OCR") reasons.push(config.configuration_error || "Configure OpenRouter to run this model.");
  if (active) reasons.push("The displayed run is still in progress.");
  $("batchRun").disabled=batchBusy||reasons.length>0;
  $("batchHint").textContent=reasons.join(" ") || (step==="rubric"?"Each distinct PDF is processed once.":"Only this step runs. Every copy uses the selected model.");
  const unique=[...new Map((trial?.results||[]).map(r=>[r.id,r])).values()];
  const costs=unique.map(metricCost).filter(x=>x!=null),times=unique.filter(x=>x.elapsed!=null);
  $("batchMetrics").textContent=trial?[
    unique.filter(x=>x.status==="done").length+" / "+unique.length+" successful results",
    unique.filter(x=>["failed","interrupted"].includes(x.status)).length+" failed or interrupted",
    (costs.length?rupees(costs.reduce((a,b)=>a+b,0)):"Cost unavailable")+(costs.length&&costs.length<unique.length?" · partial":""),
    times.length?times.reduce((s,x)=>s+x.elapsed,0).toFixed(1)+" cumulative seconds":"Timing pending"
  ].join(" · "):members.length+" worksheets pending";
  $("batchComparison").href="/lab/comparison?"+new URLSearchParams({batch:cohort.id,step,...(trial?{run:trial.id}:{})});
  $("batchDownload").disabled=!trial || batchBusy;
  $("batchUpload").disabled=!trial||batchBusy;
  const b=s=>s==null?"—":s.toFixed(1)+" s";
  const compares=cohort.trials.filter(t=>t.stage===step).map(t=>{
    const scores=Object.values(t.ratings),correct=t.manual_accuracy?.correct??scores.filter(v=>v==="Correct").length,reviewed=t.manual_accuracy?.reviewed??scores.length;
    const perCorrect=reviewed===t.units&&correct&&t.cost!=null?rupees(t.cost/correct):"—";
    if(t.stage==="grade"){
      const s=t.grade_score;
      const accuracy=s?.maximum ? (100*(1-s.error/s.maximum)).toFixed(1)+"% grading accuracy · "+s.reviewed+" questions compared" : "Awaiting teacher marks";
      return node("p",modelLabel(t.model)+" · "+t.id.slice(0,8)+" · "+accuracy+" · "+rupees(t.cost)+" · "+b(t.seconds)+" cumulative","batchRow");
    }
    if(t.stage==="transcribe" || t.stage==="rubric"){
      const q=t.question_scores;
      return node("p",modelLabel(t.model)+" · "+t.id.slice(0,8)+" · "+(q?.scored?
        (q.points/q.scored).toFixed(2)+"/5 · "+q.scored+" questions scored":"Question scores pending")+
        " · "+rupees(t.cost)+" · "+b(t.seconds)+" cumulative · "+t.errors+" logged issues","batchRow");
    }
    return node("p",modelLabel(t.model)+" · "+t.id.slice(0,8)+" · inputs rev "+t.revision+" · "+
      reviewed+"/"+t.units+" reviewed · "+(reviewed?(100*correct/reviewed).toFixed(1)+(t.manual_accuracy?"% step accuracy":"% overall verdict"):"Accuracy pending")+
      " · "+rupees(t.cost)+" · "+perCorrect+" per correct · "+b(t.seconds)+" cumulative · "+t.errors+" logged issues","batchRow");
  });
  $("batchCompare").replaceChildren(...(compares.length?compares:[node("p","No runs for this step yet.","hint")]));
  $("batchResults").replaceChildren(...members.map(m=>{
    const r=trial?.results.find(v=>v.member_id===m.id), d=node("details",undefined,"batchRow");
    d.append(node("summary",copyTag(m)+" · "+(m.selection.identity_label||m.student)+" · "+(r?.status||"Pending")));
    if(r){
      d.append(node("p",[r.id,modelLabel(r.model),rupees(metricCost(r)),r.elapsed==null?"Timing pending":r.elapsed.toFixed(2)+" s"].join(" · "),"meta"));
      if(r.error)d.append(node("p",r.error,"warning"));
      if(r.output!=null)d.append(resultView(r.output));
      if(r.input.rubric_ref)d.append(node("p","Graded with rubric "+r.input.rubric_ref+" and transcript "+r.input.transcript_ref,"hint"));
    }return d;
  }));
}
function reviewOptions(m,s){
  const list=cohort.options.filter(o=>o.run_id===m.id&&o.stage===s&&o.status==="done"&&(s!=="rubric"||o.source_sha===m.selection.source));
  const entries=list.map(o=>[o.id,[modelLabel(o.model),"run "+o.trial_id.slice(0,8),cohort.trials.find(t=>t.id===o.trial_id)?.ratings[o.id]].filter(Boolean).join(" · ")]);
  const source=cohort.catalog.find(v=>v.sha===m.selection.source);
  if(s==="rubric")entries.unshift(...(source?.versions||[]).map(v=>["registered:"+v.id,(m.published==="registered:"+v.id?"Published teacher rubric":"Registered rubric")+" · "+v.label+" · "+v.id.slice(0,8)]));
  if(s==="identify"&&m.confirmed)entries.unshift(["confirmed-roster","Reviewed school roster match"]);
  if(s==="source"&&!m.school)entries.push(...cohort.catalog.map(k=>[k.sha,k.title||k.sha]));
  return entries;
}
function renderChoices(preserve=false){
  const box=$("batchChoices"),s=$("batchReviewStage").value;
  const old=preserve?new Map([...box.querySelectorAll("select")].map(x=>[x.dataset.id,x.value])):new Map();
  box.replaceChildren(...cohort.members.map(m=>{
    const label=node("label",copyTag(m)+" · "+(m.selection.identity_label||m.student),"batchRow batchChoice"),select=node("select");
    select.dataset.id=m.id;const choices=reviewOptions(m,s),selected=m.selection[s];
    options(select,[["","Choose reviewed output"],...choices],old.get(m.id)||selected);
    if(s==="source"&&m.school){options(select,[[m.selection.source||"","Pinned school test key"]]);select.disabled=true;}
    label.append(select);return label;
  }));
  $("batchFill").disabled=!trial||trial.stage!==s||isDesktop(trial);
}
$("batchAll").onclick=()=>$("batchCopies").querySelectorAll("input").forEach(e=>e.checked=true);
$("desktopImport").onclick=()=>$("desktopFile").click();
$("desktopFile").onchange=safe(async()=>{
  const file=$("desktopFile").files[0], url=batchURL();$("desktopFile").value="";
  if(!file)return;
  $("desktopImport").disabled=true;
  try {
    const ids=await api(url+"/desktop-import",{method:"POST",body:file,headers:{"Content-Type":"application/json"}});
    const updated=await api(url);if(updated.id!==cohort?.id)return;
    cohort=updated;
    const step=ids[$("batchStage").value]?$("batchStage").value:Object.keys(ids)[0];
    $("batchStage").value=step;await selectBatchStage();renderBatchHistory(ids[step]);await openTrial();
    note("Desktop results available in model comparison: "+Object.keys(ids).map(s=>batchNames[s]).join(", ")+".");
  }finally{$("desktopImport").disabled=false;}
});
$("batchNone").onclick=()=>$("batchCopies").querySelectorAll("input").forEach(e=>e.checked=false);
$("batchNew").onclick=safe(async()=>{
  const ids=[...$("batchCopies").querySelectorAll("input:checked")].map(i=>i.value),title=$("batchName").value.trim();
  if(!ids.length||!title)throw Error("Select uploaded copies and enter a batch name.");
  const signature=JSON.stringify([ids,title]);if(createRequest?.signature!==signature)createRequest={signature,id:crypto.randomUUID()};
  $("batchNew").disabled=true;
  try{const b=await api(batchRoot,{method:"POST",json:{request_id:createRequest.id,title,submissions:ids}});
    createRequest=null;await loadBatchPage(b.id);
  }finally{$("batchNew").disabled=false;}
});
$("batchList").onchange=safe(openBatch);$("batchStage").onchange=safe(selectBatchStage);
$("batchModel").onchange=safe(selectBatchModel);$("batchHistory").onchange=safe(openTrial);
$("batchReviewStage").onchange=()=>renderChoices();
$("batchFill").onclick=()=>{
  for(const input of $("batchChoices").querySelectorAll("select")){
    const r=trial.results.find(a=>a.member_id===input.dataset.id);
    if(r?.status==="done"&&r.output?.identity_state!=="review"&&[...input.options].some(o=>o.value===r.id))input.value=r.id;
  }
  note("Review the choices, then save them.");
};
$("batchSave").onclick=safe(async()=>{
  const s=$("batchReviewStage").value,choices={};
  for(const input of $("batchChoices").querySelectorAll("select")){
    if(input.value&&!input.disabled&&input.value!==cohort.members.find(m=>m.id===input.dataset.id).selection[s])choices[input.dataset.id]=input.value;
  }
  if(!Object.keys(choices).length)throw Error("Select at least one new output to save.");
  const url=batchURL();$("batchSave").disabled=true;
  try{await api(url+"/review",{method:"PUT",json:{stage:s,revision:cohort.revision,choices}});
    const data=await api(url);if(cohort?.id!==data.id)return;cohort=data;renderChoices();renderTrial();note("Reviewed outputs saved.");
  }finally{$("batchSave").disabled=false;}
});
$("batchRun").onclick=safe(async()=>{
  if(batchBusy)return;const url=batchURL(),stage=$("batchStage").value,model=$("batchModel").value,revision=cohort.revision;
  const sig=JSON.stringify([url,stage,model,revision]);
  if(trialRequest?.sig!==sig)trialRequest={sig,id:crypto.randomUUID()};
  batchBusy=true;renderTrial();
  try{const t=await api(url+"/trials",{method:"POST",json:{stage,model,revision,request_id:trialRequest.id}});
    const b=await api(url);if(b.id!==cohort?.id)return;
    cohort=b;trialRequest=null;$("batchStage").value=stage;$("batchModel").value=model;
    renderBatchHistory(t.id);await openTrial();
  }finally{batchBusy=false;if(cohort)renderTrial();}
});
$("batchDownload").onclick=safe(async()=>{
  if(!trial)return;const t=trial,link=node("a");
  const blob=await api(batchURL()+"/trials/"+t.id+"/download",{blob:true});
  const url=URL.createObjectURL(blob);link.href=url;link.download=[t.stage,t.model.replace(/[^a-z0-9-]+/gi,"-"),t.id.slice(0,8)].join("-")+".zip";
  link.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
});
$("batchUpload").onclick=()=>$("batchFile").click();
$("batchFile").onchange=safe(async()=>{
  const file=$("batchFile").files[0];$("batchFile").value="";if(!file||!trial)return;
  const url=batchURL(),tid=trial.id;
  await api(url+"/trials/"+tid+"/scores",{method:"POST",body:file,headers:{"Content-Type":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}});
  const b=await api(url);if(b.id!==cohort?.id)return;
  cohort=b;renderTrial();renderChoices(true);note("Excel verdicts and error log saved.");
});
