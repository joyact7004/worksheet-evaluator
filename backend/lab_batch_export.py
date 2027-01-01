"""Offline report and editable scorecard for one immutable batch trial."""
from collections import defaultdict
from html import escape
from io import BytesIO
import json
import re
from zipfile import ZIP_DEFLATED, ZipFile

import xlsxwriter

from . import lab_engine as engine, rubric_metrics


def rows_for(value, label="Response"):
    if isinstance(value,dict):
        for key,v in value.items():
            yield from rows_for(v,key.replace("_"," ").capitalize())
    elif isinstance(value,list):
        for i,v in enumerate(value,1):
            if isinstance(v,dict):
                yield "","Question "+str(v.get("question_id",i)) if label=="Items" else label+" "+str(i)
            yield from rows_for(v,label)
    elif value is not None and value!="":
        yield label,str(value)


def clean(text):
    return re.sub(r"\*\*([^\n]+?)\*\*",r"\1",text)


def render_fields(fields):
    return "".join(f"<p><b>{escape(k)} · </b>{escape(clean(v))}</p>" if k else f"<h4>{escape(v)}</h4>"
                   for k,v in fields)


VERDICTS=["Correct","Minor error","Major error","Unusable"]


def read_scores(data,tid,expected):
    from openpyxl import load_workbook
    with ZipFile(BytesIO(data)) as z:
        if len(z.infolist())>300 or sum(f.file_size for f in z.infolist())>48_000_000:
            raise ValueError("Workbook is too large.")
    book=load_workbook(BytesIO(data),read_only=True,data_only=False,keep_links=False)
    try:
        meta=list(book["Run"].iter_rows(min_row=22,max_row=25,max_col=2,values_only=True))
        if meta[-1][0]!=tid:
            raise ValueError("This workbook belongs to a different run.")
        version=meta[-1][1] or ""
        def entries(sheet,count,limit):
            ws=book[sheet]
            if (ws.max_row or 0)>limit:raise ValueError("Too many rows in "+sheet+".")
            for row in ws.iter_rows(min_row=2,max_col=count,values_only=True):
                values=[str(v) if v is not None else "" for v in row]
                if any(len(v)>10000 for v in values):raise ValueError("Review text is too long.")
                if any(values):yield values
        ratings={}
        for aid,_,verdict,note in entries("Reviews",4,len(expected)+1):
            if aid not in expected or aid in ratings or verdict not in ["",*VERDICTS]:
                raise ValueError("Invalid result ID or verdict in Reviews.")
            ratings[aid]=[verdict,note]
        if set(ratings)!=expected:raise ValueError("Keep one review row per original result.")
        errors=[]
        for row in entries("Error log",7,2001):
            if row[0] not in expected or row[3] not in ["","Minor","Major","Critical"]:
                raise ValueError("Check the result IDs and severities in Error log.")
            errors.append(row)
        from .lab_comparison_excel import workbook_edits, workbook_question_edits
        from .lab_grading_excel import workbook_teacher_edits
        return (version, {"ratings":ratings,"errors":errors}, workbook_edits(book,tid,expected),
                workbook_question_edits(book,tid,expected), workbook_teacher_edits(book))
    finally:
        book.close()


def export_run(batch,trial,rows,storage,review=None,*,comparison):
    saved=json.loads(review["review_json"]) if review else {"ratings":{},"errors":[]}
    dest=BytesIO()
    workbook_bytes=BytesIO()
    groups=defaultdict(list)
    for r in rows:
        groups[r["id"]].append(r)
    sections=[];asset_paths={}
    with ZipFile(dest,"w",ZIP_DEFLATED) as archive, xlsxwriter.Workbook(workbook_bytes,{
            "in_memory":True,"strings_to_formulas":False,"strings_to_urls":False}) as wb:
        summary=wb.add_worksheet("Run"); reviews=wb.add_worksheet("Reviews")
        errors=wb.add_worksheet("Error log"); evidence=wb.add_worksheet("Evidence")
        title=wb.add_format({"bold":True,"font_size":17,"font_color":"white","bg_color":"#15385A","valign":"vcenter"})
        header=wb.add_format({"bg_color":"#205783","font_color":"white","bold":True,"text_wrap":True,"valign":"vcenter"})
        edit=wb.add_format({"bg_color":"#E3F1FB","text_wrap":True,"valign":"top"})
        wrap=wb.add_format({"text_wrap":True,"valign":"top"})
        money=wb.add_format({"num_format":'"₹"0.0000'})
        seconds=wb.add_format({"num_format":"0.00"})
        percent=wb.add_format({"num_format":"0.0%"})
        def columns(sh,labels,widths):
            sh.freeze_panes(1,2);sh.hide_gridlines(2);sh.write_row(0,0,labels,header);sh.set_row(0,32)
            for i,w in enumerate(widths): sh.set_column(i,i,w)
        columns(reviews,["Result ID","Copies","Verdict","Reviewer note","Status","Cost INR","Seconds","Input tokens","Output tokens","Total tokens","Provider","USD cost","INR per USD","Error"],
                [36,26,18,48,15,14,13,14,14,14,22,13,16,65])
        columns(errors,["Result ID","Question or field","Error category","Severity","Observed output","Expected correction","Impact or notes"],
                [36,19,26,15,55,55,46])
        columns(evidence,["Result ID","Copies","Artifact","Field","Value"],[36,26,22,23,100])
        summary.hide_gridlines(2);summary.set_column(0,0,32);summary.set_column(1,1,58)
        summary.merge_range("A1:B1","Worksheet Lab · Batch benchmark",title);summary.set_row(0,36)
        for i,(name,val) in enumerate([("Batch",batch["title"]),("Step",trial["stage"]),("Model",trial["model"]),
                ("Run ID",trial["id"]),("Created (UTC)",trial["created_at"]),("Worksheets",len(rows)),("Unique results",len(groups))],2):
            summary.write_row(i,0,[name,val])
        n=len(groups)+1; erow=1; known_cost=[]; durations=[]
        for ix,(aid,items) in enumerate(groups.items(),1):
            r=items[0];ctx=json.loads(r["input_json"]);out=json.loads(r["output_json"] or "null")
            usage=json.loads(r["usage_json"] or "null") or {}
            copies=", ".join(f"C{x['position']:02d}" for x in items)
            cost=rubric_metrics.benchmark_inr({"provider":r["provider"],"usage":usage,"fx":r["fx"]})
            if cost is not None: known_cost.append(cost)
            if r["elapsed"] is not None: durations.append(r["elapsed"])
            reviews.write_row(ix,0,[aid,copies]);reviews.write_row(ix,2,saved["ratings"].get(aid,["",""]),edit)
            reviews.write_row(ix,4,[r["status"],cost,r["elapsed"],usage.get("prompt_tokens"),usage.get("completion_tokens"),
                             usage.get("total_tokens"),r["provider"],usage.get("cost"),r["fx"],r["error"]])
            reviews.write(ix,5,cost,money);reviews.write(ix,6,r["elapsed"],seconds)
            if r["provider"]=="Desktop Codex":
                reviews.write_row(0,14,["Estimated USD","Rate model","Calls incl. retries","Calls with usage"],header)
                reviews.write_row(ix,14,[usage.get("estimated_usd"),usage.get("price_model"),usage.get("calls"),usage.get("observed")])
                reviews.set_column(14,17,22)
            fields=list(rows_for(out)) if out is not None else [("Status",r["error"] or r["status"])]
            inputs={k:ctx[k] for k in ("source_label","page_count","crop_percent","identification_mode","identity_ref","rubric_ref","transcript_ref","prompt_hash","guidance_hash") if ctx.get(k) is not None}
            artifacts=[("Input",list(rows_for(inputs))),("Output",fields)]
            for key,label in [("transcript","Frozen transcript"),("rubric","Frozen rubric"),("guidance","Teacher guidance")]:
                if key in ctx:artifacts.append((label,list(rows_for(ctx[key]))))
            if r["raw_output"]:artifacts.append(("Raw response",[("Raw",r["raw_output"])]))
            for artifact,pairs in artifacts:
                for k,v in pairs:
                    for start in range(0,len(v) or 1,30000):
                        evidence.write_row(erow,0,[aid,copies,artifact,k]);evidence.write_string(erow,4,v[start:start+30000],wrap)
                        evidence.set_row(erow,min(180,18*(1+len(v[start:start+30000])//95+v[start:start+30000].count("\n"))));erow+=1
            refs=[];asset_paths[copies]=[]
            for j,key in enumerate(ctx.get("pages",[]),1):
                path=f"inputs/{aid}-p{j}.jpg"
                try:
                    archive.writestr(path,engine.image_bytes(engine.read_object(storage,key),crop=trial["stage"]=="identify"))
                    asset_paths[copies].append(path)
                    refs.append(f'<a href="{path}"><img src="{path}" alt="Input page {j}"></a>')
                except Exception:
                    refs.append(f"<p>Input page {j} could not be included in this export.</p>")
            if ctx.get("pdf"):
                try:
                    pdf=engine.read_object(storage,ctx["pdf"])
                    if engine.sha(pdf)!=ctx["source_sha"]:raise ValueError("Key changed")
                    path=f"inputs/{aid}.pdf";archive.writestr(path,pdf);asset_paths[copies].append(path);refs.append(f'<a href="{path}">Open original answer key PDF</a>')
                except Exception:
                    refs.append("<p>The original answer key could not be included in this export.</p>")
            for label,fields_ in artifacts:
                if label in ("Frozen transcript","Frozen rubric","Teacher guidance"):
                    refs.append("<details><summary>"+label+"</summary>"+render_fields(fields_)+"</details>")
            amount="Unavailable" if cost is None else "₹"+rubric_metrics.inr_text(cost)
            if r["provider"]=="Desktop Codex":
                amount += " (estimate at " + escape(usage["price_model"]) + " rates, including retries)"
            elapsed="Unavailable" if r["elapsed"] is None else f'{r["elapsed"]:.2f} s'
            sections.append(f'<section id="{escape(aid)}"><h2>{copies} · {escape(r["student"]) if len(items)==1 else "Shared key"}</h2>'
                f'<p>{escape(aid)} · {escape(r["status"])} · {amount} · {elapsed}</p><div class="grid">'
                f'<div><h3>Inputs</h3>{"".join(refs)}{render_fields(artifacts[0][1])}</div>'
                f'<div><h3>Response</h3>{render_fields(fields)}</div></div></section>')
        reviews.autofilter(0,0,n-1,13);evidence.autofilter(0,0,max(erow-1,1),4)
        verdicts=VERDICTS
        reviews.data_validation(1,2,n-1,2,{"validate":"list","source":verdicts})
        for ix,row in enumerate(saved["errors"],1):errors.write_row(ix,0,row,edit)
        wb.define_name("ResultIDs",f"=Reviews!$A$2:$A${n}")
        errors.data_validation("A2:A2001",{"validate":"list","source":"=ResultIDs"})
        errors.data_validation("D2:D2001",{"validate":"list","source":["Minor","Major","Critical"]})
        vals=f"Reviews!C2:C{n}"
        scored=[v[0] for v in saved["ratings"].values() if v[0]]
        correct=scored.count("Correct")
        for row,name,formula,style,cached in [
                (10,"Reviewed outputs","="+"+".join('COUNTIF('+vals+',"'+v+'")' for v in verdicts),None,len(scored)),
                (11,"Exactly correct",'=COUNTIF('+vals+',"Correct")',None,correct),
                (12,"Exact accuracy",'=IF(B11>0,B12/B11,"")',percent,correct/len(scored) if scored else ""),
                (13,"Total cost INR",f'=IF(COUNT(Reviews!F2:F{n})=B9,SUM(Reviews!F2:F{n}),"")',money,sum(known_cost) if len(known_cost)==n-1 else ""),
                (14,"Cost per correct result",'=IF(AND(B11=B9,B12>0,ISNUMBER(B14)),B14/B12,"")',money,
                 sum(known_cost)/correct if correct and len(scored)==len(groups)==len(known_cost) else ""),
                (15,"Cumulative attempt seconds",f'=IF(COUNT(Reviews!G2:G{n})=B9,SUM(Reviews!G2:G{n}),"")',seconds,sum(durations) if len(durations)==n-1 else ""),
                (16,"Mean seconds per result",'=IF(ISNUMBER(B16),B16/B9,"")',seconds,sum(durations)/(n-1) if len(durations)==n-1 else "")]:
            summary.write(row,0,name);summary.write_formula(row,1,formula,style,cached)
        summary.write("A19","How to review",header)
        for i,line in enumerate(["Open report.html for cross-model charts and evidence.html for this run’s original inputs.",
                ("Score each question out of five on Question reviews." if trial["stage"] in ("rubric", "transcribe")
                 else "Enter each teacher mark once on Teacher marks. Question marks compares all graders."
                 if trial["stage"] == "grade" else "Use Accuracy for stage-specific scoring.") + " Reviews retains the original overall verdict.",
                "Log each error separately with the result ID, question, severity and correction.",
                ("Empty teacher marks are excluded. Zero counts as a mark." if trial["stage"] == "grade"
                 else "Cost per correct requires a full review. Missing charges leave cost totals blank."),
                "In the Lab, choose reviewed outputs and save before launching another step."],19):
            summary.merge_range(i,0,i,1,line,wrap);summary.set_row(i,28)
        summary.write_row(24,0,[trial["id"],review["version"] if review else ""]);summary.set_row(24,None,None,{"hidden":True})
        css="body{font:16px/1.5 system-ui;color:#163249;background:#edf3f8;max-width:1400px;margin:auto;padding:20px}header,section{background:white;padding:20px;margin:12px 0;border-radius:10px}header{background:#143957;color:white}.grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:20px}p{white-space:pre-wrap;overflow-wrap:anywhere}img{max-width:100%;max-height:550px}summary{cursor:pointer}@media(max-width:720px){.grid{display:block}}@media print{section{break-before:page}}"
        report=f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Batch results</title><style>{css}</style><header><h1>{escape(batch["title"])}</h1><p>{escape(trial["stage"])} · {escape(trial["model"])} · {len(rows)} copies · {len(groups)} unique results</p></header>'+''.join(sections)+'</html>'
        from .lab_comparison import html_report
        from .lab_comparison_excel import add_comparison
        archive.writestr("evidence.html",report)
        active=next(t for t in comparison["trials"] if t["id"]==trial["id"])
        assets={u["id"]:asset_paths.get(", ".join(u["copies"]),[]) for t in comparison["trials"]
                if t["step"]==active["step"] and t["group"]==active["group"] for u in t["units"]}
        archive.writestr("report.html",html_report(comparison,trial["id"],assets))
        add_comparison(wb,comparison,trial["id"])
    with ZipFile(dest,"a",ZIP_DEFLATED) as archive:
        archive.writestr("scorecard.xlsx",workbook_bytes.getvalue())
    return dest.getvalue()
