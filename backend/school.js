"use strict";
const teacherMode = location.pathname === "/teacher/tests";
const $ = id => document.getElementById(id);
let data, teachers, courseId = "", testId = "", viewEpoch = 0, cropURL;
const rubricModelByTest = new Map();
const sections = {
  courses:["Courses","Manage class, section and subject combinations.",courseForm],
  teachers:["Teachers","Manage teacher accounts and their teaching assignments.",teacherAccounts],
  students:["Student roster","View and enroll students by class and section.",roster],
  "roll-review":["Roll review","Check worksheet headers and confirm student identities.",review]
};

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function message(value,error=false) { $("notice").textContent=value; $("notice").hidden=!value; $("notice").toggleAttribute("data-error",error); }
function safe(fn) { return async event => {
  const target=event?.currentTarget;
  if(target?.tagName==="BUTTON")target.disabled=true;
  try { await fn(); } catch(error){message(error.message,true);}
  finally {if(target?.tagName==="BUTTON")target.disabled=false;}
}; }
const btn=(title,fn,primary=false)=>{
  const b=el("button",title,primary?"primary":"");b.type="button";b.onclick=safe(fn);return b;
};
function group(cls,...children){const d=el("div",undefined,cls);d.append(...children);return d;}
function field(title,input){const l=el("label",title);l.append(input);return l;}
function input(value="", type="text"){const e=el("input");e.type=type;e.value=value;return e;}
function dropdown(entries,placeholder,selected=""){
  const s=el("select");s.append(new Option(placeholder,""),...entries.map(([v,k])=>new Option(k,v)));s.value=selected;return s;
}
function panel(title,...items){return group("paper stack",el("h2",title),...items);}
function layout(a,b){$("content").replaceChildren(group("columns",a,b));}
const nameOf=c=>[c.grade,c.section,c.subject].join(" · ");
const courses=()=>data.courses||[];
async function api(path,method="GET",payload,blob=false){
  const headers={};
  if(!teacherMode)headers.Authorization="Bearer "+(sessionStorage.getItem("alc.lab.token")||"");
  if(payload!==undefined)headers["Content-Type"]="application/json";
  const response=await fetch(path,{method,headers,body:payload===undefined?undefined:JSON.stringify(payload),cache:"no-store"});
  if(response.status===401){location.replace(teacherMode?"/?view=tests":"/lab?view=school"+location.hash);throw Error("Sign in to continue.");}
  if(!response.ok){
    const d=(await response.json().catch(()=>({}))).detail;
    throw Error(typeof d==="string"?d:Array.isArray(d)?d.map(i=>i.loc.slice(1).join(".")+" "+i.msg).join(" · "):"Request failed.");
  }
  if(blob)return response.blob();
  return response.status===204?null:response.json();
}
function rows(list,callback,empty,selected){
  const wrap=el("div",undefined,"list");if(!list.length)wrap.append(el("p",empty,"note"));
  for(const item of list){
    const row=btn(item[1],async()=>{
      await callback(item[0]);
      for(const other of wrap.querySelectorAll("button"))other.setAttribute("aria-pressed",String(other===row));
    });
    row.setAttribute("aria-pressed",String(selected===item[0]));wrap.append(row);
  }
  return wrap;
}
async function load(){
  $("content").setAttribute("aria-busy","true");
  if(cropURL){URL.revokeObjectURL(cropURL);cropURL=null;}
  const epoch=++viewEpoch;
  if(teacherMode){
    const latest=await api("/teacher/web/tests");if(epoch!==viewEpoch)return;
    data=latest;
    await teacherScreen();$("content").setAttribute("aria-busy","false");return;
  }
  const latest=await Promise.all([api("/admin/school"),api("/admin/teachers")]);
  if(epoch!==viewEpoch)return;
  [data,teachers]=latest;
  renderSection();
  $("content").setAttribute("aria-busy","false");
}
function renderSection(){
  const key=location.hash.slice(1);
  const [title,description,draw]=Object.hasOwn(sections,key)?sections[key]:sections.courses;
  $("area").textContent="School management";$("title").textContent=title;$("section-info").textContent=description;
  document.title=title+" · ALC Learn";draw();
}
window.addEventListener("hashchange",()=>{
  if(teacherMode)return;
  message("");safe(load)();
});
function courseForm(id){
  const c=courses().find(i=>i.id===id), g=input(c?.grade), s=input(c?.section), subject=input(c?.subject);
  const actions=group("row",btn(c?"Save combination":"Add combination",async()=>{
    await api("/admin/school/courses"+(c?"/"+c.id:""),c?"PUT":"POST",{grade:g.value,section:s.value,subject:subject.value});
    message("Course saved.");await load();
  },true));
  if(c)actions.append(btn("Archive combination",async()=>{
    if(!confirm("Remove this combination from new test creation and uploads?"))return;
    await api("/admin/school/courses/"+c.id,"DELETE");message("Combination archived.");await load();
  }));
  layout(panel("Class, section & subject",btn("New combination",()=>courseForm()),rows(courses().map(v=>[v.id,nameOf(v)]),courseForm,"No course combinations yet.",id)),
    panel(c?"Edit combination":"Add a combination",field("Class",g),field("Section",s),field("Subject",subject),actions));
}
function teacherAccounts(id){
  const t=teachers.find(v=>v.id===id);
  const name=input(t?.name),username=input(t?.username),password=input("","password");
  password.autocomplete="new-password";
  const assignments=t?.assignments||[];
  const scope=el("fieldset"),legend=el("legend","Assigned class, section and subject");scope.append(legend);
  const known=courses().map(c=>({class_id:c.class_id,subject:c.subject,label:nameOf(c)}));
  // Retain legacy memberships when an administrator edits a teacher's other subjects.
  for(const a of assignments)if(!known.some(c=>c.class_id===a.class_id && c.subject?.toLowerCase()===a.subject?.toLowerCase())){
    known.push({...a,label:(courses().find(c=>c.class_id===a.class_id)?.grade||a.class_id)+" · "+(a.subject||"All subjects (legacy)")});
  }
  const checks=known.map(c=>{
    const cb=input("","checkbox");cb.checked=assignments.some(a=>a.class_id===c.class_id&&a.subject?.toLowerCase()===c.subject?.toLowerCase());
    scope.append(field(c.label,cb));return {cb,c};
  });
  const save=btn(t?"Save teacher":"Create teacher",async()=>{
    if(!name.value.trim()||!username.value.trim()||(!t&&!password.value))throw Error("Enter a name, username and initial password.");
    const mappings=checks.filter(x=>x.cb.checked).map(x=>({class_id:x.c.class_id,subject:x.c.subject}));
    const payload={name:name.value,username:username.value,assignments:mappings};
    if(password.value)payload.password=password.value;
    await api("/admin/school/teachers"+(t?"/"+t.id:""),t?"PUT":"POST",payload);
    password.value="";message("Teacher and assignments saved.");await load();
  },true);
  const actions=group("row",save);
  if(t)actions.append(btn("Remove teacher",async()=>{
    if(!confirm("Remove this teacher's access and assignments?"))return;
    await api("/admin/teachers/"+t.id,"DELETE");message("Teacher removed.");await load();
  }));
  layout(panel("Teacher directory",btn("New teacher",()=>teacherAccounts()),rows(teachers.map(v=>[v.id,v.name]),teacherAccounts,"No teachers yet.",id)),
    panel(t?"Edit teacher":"Create teacher",field("Name",name),field("Username",username),
      field(t?"New password (optional)":"Password",password),scope,actions));
}
function roster(editing=null){
  const sections=data.sections.map(s=>[s.class_id,s.grade+" · "+s.section]);
  if(!courseId && sections.length)courseId=sections[0][0];
  const select=dropdown(sections,"Choose a class and section",courseId);
  const list=el("div",undefined,"list"),name=input(editing?.name),roll=input(editing?.roll);
  const destination=editing?dropdown(sections,"Choose a class and section",editing.class_id):select;
  roll.autocapitalize="characters";roll.spellcheck=false;roll.maxLength=12;
  const enroll=btn(editing?"Save changes":"Add to section",async()=>{
    const values={name:name.value.trim(),roll:roll.value.trim().toUpperCase(),class_id:destination.value};
    if(!values.name||!values.class_id||!/^[A-Z0-9]{1,12}$/.test(values.roll)||!/[0-9]/.test(values.roll))
      throw Error("Choose a section and enter a name and a roll of up to 12 letters and digits, including at least one digit.");
    if(editing){
      const {name,roll,class_id}=editing;
      await api("/admin/school/students/"+editing.student_id,"PUT",{...values,previous:{name,roll,class_id}});
    }else await api("/admin/school/students","POST",values);
    courseId=values.class_id;message(editing?"Student details updated.":"Student enrolled.");await load();
  },true);
  const draw=()=>{
    enroll.disabled=!select.value;
    const students=data.students.filter(r=>r.class_id===select.value);
    list.replaceChildren();
    if(!students.length){
      list.append(el("p",select.value?"No students in this section yet.":"Select a section to view its roster.","note"));
      return;
    }
    const table=el("table",undefined,"roster-table"),head=table.createTHead().insertRow(),body=table.createTBody();
    table.setAttribute("aria-label","Students in the selected section");
    for(const title of ["Roll number","Student name","Action"]){const th=el("th",title);th.scope="col";head.append(th);}
    for(const student of students){
      const row=body.insertRow();row.insertCell().textContent=student.roll;row.insertCell().textContent=student.name;
      const edit=btn("Edit",()=>{message("");roster(student);});
      edit.setAttribute("aria-label","Edit "+student.name+" ("+student.roll+")");
      row.insertCell().append(edit);
    }
    list.append(table);
  };
  select.onchange=()=>{courseId=select.value;if(editing)roster();else draw();};draw();
  const editor=panel(editing?"Edit student":"Add student",field("Student name",name),field("Roll number (keep leading zeros)",roll));
  if(editing)editor.append(field("Student’s class & section",destination));
  editor.append(editing?group("row",enroll,btn("Cancel",()=>roster())):enroll);
  layout(panel("Section roster",field("Class & section",select),list),editor);
  if(editing)name.focus();
}
function review(){
  const right=panel("First-page header",el("p","Choose a submission to inspect its header and section roster.","note"));
  const select=async sid=>{
    const row=data.reviews.find(r=>r.submission_id===sid);
    const preview=el("div");
    const roster=data.students.filter(s=>s.class_id===row.class_id);
    const student=dropdown(roster.map(s=>[s.student_id,s.roll+" · "+s.name]),"Choose the student shown");
    const issue=row.ocr_error;
    right.replaceChildren(el("h2",row.title),el("p",row.class_name),preview,
      el("p",issue ? issue.code+" · "+issue.message+" "+issue.action : row.reason||"Identity pending."),
      ...(row.identity_state==="pending" || row.retry_token ? [btn(row.retry_token?"Retry local OCR":"Read roll with local OCR",async()=>{
        const query=row.retry_token?"?retry_of="+encodeURIComponent(row.retry_token):"";
        const r=await api("/admin/school/copies/"+sid+"/identify"+query,"POST",{});
        message(r.ocr_error?r.ocr_error.code+" · "+r.reason+" "+r.ocr_error.action:"Roll matched.",Boolean(r.ocr_error));
        await load();
      })] : []),
      field("Confirm student from section roster",student),btn("Confirm identity",async()=>{
        if(!student.value)throw Error("Select the student whose roll appears in the header.");
        await api("/admin/school/copies/"+sid+"/confirm","POST",{roll:roster.find(s=>s.student_id===student.value).roll, student_id:student.value});
        message("Identity confirmed.");await load();
      },true));
    try{
      const blob=await api("/admin/school/copies/"+sid+"/crop","GET",undefined,true);
      if(!preview.isConnected)return;
      if(cropURL)URL.revokeObjectURL(cropURL);cropURL=URL.createObjectURL(blob);
      const img=el("img",undefined,"crop");img.src=cropURL;img.alt="First-page header for roll verification";
      preview.append(img);
    }catch(error){preview.textContent=error.message;}
  };
  layout(panel("Identity queue",rows(data.reviews.map(v=>[v.submission_id,v.title+" · "+v.class_name+" · "+v.identity_state]),select,"No pending roll checks.")),right);
}

function emptyItem(){return {question_id:"",question_summary:"",question_type:"short_answer",max_marks:1,
  expected_answer:"",scoring_guidance:"",source_page:1,marks_source:"specified",review_required:false,review_reason:""};}
function rubricEditor(t){
  const rubric=t.rubric||{worksheet_title:t.title,marking_basis:"specified",max_score:1,marking_notes:"",items:[emptyItem()]};
  const notes=el("textarea");notes.value=rubric.marking_notes;
  const items=el("div"),editors=[];
  function itemEditor(item){
    const d=el("details"),summary=el("summary",item.question_id?"Question "+item.question_id:"New question");
    const form=group("stack");d.append(summary,form);
    const controls={};
    const labels={question_id:"Question ID",question_summary:"Question",question_type:"Question type",max_marks:"Maximum marks",
      expected_answer:"Expected answer",scoring_guidance:"Scoring guidance",source_page:"PDF page",marks_source:"Marks source",
      review_required:"Requires review",review_reason:"Reason for review"};
    for(const [key,title] of Object.entries(labels)){
      let f;
      if(key==="review_required"){f=input("","checkbox");f.checked=item[key];}
      else if(key==="question_type"||key==="marks_source"){
        const entries=key==="marks_source"?["specified","provisional"]:["mcq","fill_blank","matching","true_false","true_false_with_components","diagram","assertion_reason","short_answer","case_based","long_answer","other"];
        const typeNames={true_false:"True/False · single choice",true_false_with_components:"True/False · combined item"};
        f=dropdown(entries.map(v=>[v,typeNames[v]||v]),"Choose",item[key]);
      }else if(["expected_answer","question_summary","scoring_guidance","review_reason"].includes(key)){f=el("textarea");f.value=item[key];}
      else f=input(item[key],["max_marks","source_page"].includes(key)?"number":"text");
      if(key==="max_marks") f.step="any";
      form.append(field(title,f));controls[key]=f;
    }
    form.append(btn("Remove question",()=>{d.remove();}));
    items.append(d);editors.push({d,controls});
  }
  rubric.items.forEach(itemEditor);
  function value(){
    const values=editors.filter(e=>e.d.isConnected).map(({controls})=>Object.fromEntries(Object.entries(controls).map(([k,f])=>
      [k,f.type==="checkbox"?f.checked:f.type==="number"?Number(f.value):f.value])));
    return {...rubric,marking_notes:notes.value,items:values,max_score:values.reduce((sum,i)=>sum+i.max_marks,0),
      marking_basis:values.some(i=>i.marks_source==="provisional")?"provisional":"specified"};
  }
  return {box:group("stack",field("Marking notes",notes),items,btn("Add question",()=>itemEditor(emptyItem()))),value};
}
async function teacherScreen(){
  $("area").textContent="Teaching";$("title").textContent="Tests & rubrics";document.title="Tests & rubrics · ALC Learn";
  $("section-info").textContent="Prepare and publish answer keys for your assigned classes.";
  const cs=courses();
  if(!cs.some(c=>c.id===courseId))courseId=cs[0]?.id||"";
  const sel=dropdown(cs.map(c=>[c.id,nameOf(c)]),"Select an assigned class, section and subject",courseId);
  sel.onchange=safe(async()=>{courseId=sel.value;testId="";await teacherScreen();});
  const title=input();
  const left=panel("Assigned tests",field("Class · section · subject",sel),
    rows(data.tests.filter(t=>t.course_id===courseId).map(t=>[t.id,t.title+(t.published_key?" · Published":" · Draft")]),
      async id=>{testId=id;await teacherScreen();},"No tests for this assignment.",testId),
    field("New test title",title),btn("Create test",async()=>{
      if(!sel.value||!title.value.trim())throw Error("Choose an assignment and enter a test title.");
      testId=(await api("/teacher/web/tests","POST",{course_id:sel.value,title:title.value})).id;
      await load();
    },true));
  const right=panel("Answer key & rubric",el("p","Open or create a test to prepare its answer key.","note"));
  layout(left,right);if(!testId)return;
  const id=testId,t=await api("/teacher/web/tests/"+id);if(id!==testId)return;
  const base="/teacher/web/tests/"+id,file=input("","file");file.accept="application/pdf";
  right.replaceChildren(el("h2",t.title),el("p",t.published_key?"Published · further edits create a new version":"Draft · hidden from student uploads","badge"),
    field("Answer-key PDF",file),btn("Attach PDF",async()=>{
      const f=file.files[0];if(!f)throw Error("Select the test's answer-key PDF.");
      const url=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=reject;reader.readAsDataURL(f);});
      const result=await api(base+"/pdf","POST",{revision:t.revision,data:url.split(",")[1]});
      message(result.reused?"PDF attached. Existing rubric loaded for review.":"PDF attached. Generate or enter the rubric.");await load();
    }));
  if(!t.pdf_sha)return;
  const link=el("a","View original PDF","ws-action");link.href=base+"/pdf";link.target="_blank";link.rel="noopener";
  const model=el("select");
  for(const [value,name] of Object.entries(data.models))model.add(new Option(name,value));
  model.value=rubricModelByTest.get(id)||data.default_model;
  model.onchange=()=>rubricModelByTest.set(id,model.value);
  right.append(link,field("Rubric model",model));
  if(t.rubric)right.append(el("p","Generating again replaces the current draft. Publish a version you want to keep first.","note"));
  right.append(btn("Generate rubric",async()=>{
    const selected=model.value,name=data.models[selected];
    model.disabled=true;
    message("Reading the answer key with "+name+"…");
    try{
      await api(base+"/parse","POST",{revision:t.revision,model:selected});
      message("Rubric generated with "+name+". Ready for review.");
    }finally{model.disabled=false;await load();}
  }));
  const editor=rubricEditor(t);right.append(editor.box);
  const save=async publish=>{
    await api(base+"/draft","PUT",{revision:t.revision,rubric:editor.value()});
    if(publish)await api(base+"/publish","POST",{revision:t.revision+1});
    message(publish?"Test published for QR uploads.":"Rubric draft saved.");await load();
  };
  right.append(group("row",btn("Save draft",()=>save(false)),btn("Publish reviewed rubric",()=>save(true),true)));
}
safe(load)();
