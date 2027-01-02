from io import BytesIO
import json
import time
import unittest
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from openpyxl import load_workbook
import test_school
from test_backend import AI
from backend.lab_engine import MODELS


class BatchLabTests(unittest.TestCase):
    def setUp(self):
        self.fx=test_school.SchoolTests()
        self.fx.setUp();self.addCleanup(self.fx.doCleanups)
        self.req=self.fx.req
        self.key=self.fx.publish()

    def create(self,count):
        self.ids=[self.fx.submit(self.key) for _ in range(count)]
        req={"submissions":self.ids,"request_id":str(uuid4()),"title":"Science benchmark"}
        bid=self.req("POST","/lab/api/batches",req)["id"]
        self.assertEqual(self.req("POST","/lab/api/batches",req)["id"],bid)
        self.url="/lab/api/batches/"+bid

    def state(self):
        return self.req("GET",self.url)

    def start(self,stage,model,expected=None):
        data={"stage":stage,"model":model,"revision":self.state()["revision"],"request_id":str(uuid4())}
        value=self.req("POST",self.url+"/trials",data,expected)
        if not expected:
            self.assertEqual(self.req("POST",self.url+"/trials",data),value)
            return self.url+"/trials/"+value["id"]

    def drain(self):
        while self.fx.fixture.worker.process_one():pass

    def carry(self,stage,values):
        return self.req("PUT",self.url+"/review",{"stage":stage,"revision":self.state()["revision"],"choices":values})

    def archive(self,url):
        r=self.fx.client.get(url+"/download",headers=self.fx.admin)
        self.assertEqual(r.status_code,200,r.text[:90] if r.status_code!=200 else "")
        return ZipFile(BytesIO(r.content))

    def test_nine_manual_runs_scored_export_and_frozen_grading(self):
        self.create(9)
        client=self.fx.client
        self.assertEqual(client.get(self.url,headers={"Authorization":"Bearer outside"}).status_code,404)
        self.assertEqual(client.get(self.url,headers={"Authorization":"Bearer student"}).status_code,403)
        a,b="moonshotai/kimi-k3.1-pro",next(iter(MODELS))
        astra="openai/gpt-6.2-astra"
        for stage in ("identify","transcribe"):
            self.start(stage,astra,422)
        self.assertEqual(self.req("GET","/lab/api/config")["models"][a],"Kimi K3.1 Pro")
        self.start("transcribe",a,409)
        def provider(model,prompt,images,**limits):
            if "roll number" in prompt:
                self.assertEqual(len(images),1);raw=json.dumps({"roll":"007","status":"readable"})
            elif "Execute PASS 1" in prompt:
                raw="Transcript "+model
            elif "Execute PASS 2" in prompt:
                raw=json.dumps(AI)
            else:
                raw=json.dumps(self.fx.fixture.key)
            return {"choices":[{"message":{"content":raw}}],"usage":{"cost":.002,"total_tokens":30}}
        with patch("backend.lab_engine.call_openrouter",side_effect=provider) as calls:
            identify=self.start("identify",a);self.drain()
            one=self.req("GET",identify)["results"]
            self.assertEqual(calls.call_count,9)
            identify2=self.start("identify",b);self.drain()
            two=self.req("GET",identify2)["results"]
            self.assertEqual(calls.call_count,18)
            self.assertTrue(all(r["output"]["identity_state"]=="candidate" for r in two))
            self.carry("identify",{r["member_id"]:r["id"] for r in [one[0],*two[1:]]})
            self.start("grade",a,409)
            rubric=self.start("rubric",astra);self.drain()
            rules=self.req("GET",rubric)["results"]
            self.assertEqual(len(set(r["id"] for r in rules)),1)
            with self.archive(rubric) as z:
                self.assertEqual(len([f for f in z.namelist() if f.endswith(".pdf")]),1)
            self.carry("rubric",{r["member_id"]:r["id"] for r in rules})
            tr=self.start("transcribe",a);self.drain()
            ts=self.req("GET",tr)["results"]
            self.carry("transcribe",{v["member_id"]:v["id"] for v in ts})
            grade=self.start("grade",astra)
            self.assertEqual(calls.call_count,28)
            self.carry("rubric",{r["member_id"]:"registered:"+self.key for r in rules})
            self.drain()
            grades=self.req("GET",grade)["results"]
            self.assertTrue(all(g["input"]["rubric_ref"]==rules[0]["id"] and g["status"]=="done" for g in grades))
            self.assertEqual(calls.call_count,37)
            self.assertEqual(sum(call.args[0]==astra for call in calls.call_args_list),10)
            self.assertFalse(self.fx.fixture.worker.process_one())
        with self.archive(identify) as z:
            self.assertEqual(len([s for s in z.namelist() if s.endswith(".jpg")]),9)
            sheet=load_workbook(BytesIO(z.read("scorecard.xlsx")))
            self.assertEqual(sheet["Reviews"].max_row,10)
            self.assertNotIn(two[0]["id"],z.read("evidence.html").decode())
            self.assertIn(two[0]["id"],z.read("report.html").decode())
        sheet["Reviews"]["C2"]="Correct";sheet["Reviews"]["C3"]="Major error"
        sheet["Error log"].append([one[1]["id"],"Roll","Wrong roll","Critical","8","7"])
        dest=BytesIO();sheet.save(dest)
        put=lambda url:client.post(url+"/scores",headers=self.fx.admin,content=dest.getvalue())
        self.assertEqual(put(identify2).status_code,422)
        self.assertEqual(put(identify).status_code,200)
        self.assertEqual(put(identify).status_code,200)
        state=next(t for t in self.state()["trials"] if t["id"]==identify.rsplit("/",1)[-1])
        self.assertEqual(len(state["ratings"]),2);self.assertEqual(state["errors"],1)
        sheet["Reviews"]["C2"]="Unusable";dest=BytesIO();sheet.save(dest)
        self.assertEqual(put(identify).status_code,409)
        with self.archive(identify) as z:
            workbook=load_workbook(BytesIO(z.read("scorecard.xlsx")),data_only=True)
            self.assertEqual(workbook["Run"]["B13"].value,.5)
        with self.fx.fixture.db.connect() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) n FROM evaluations").fetchone()["n"],0)
            self.assertEqual(c.execute("SELECT COUNT(*) n FROM school_copies WHERE identity_state='confirmed'").fetchone()["n"],0)

    def test_local_run_without_provider_key_and_rejected_review(self):
        self.create(2)
        with patch.dict("os.environ",OPENROUTER_API_KEY=""),patch("backend.school.read_roll",return_value=(None,"ROLL_NOT_FOUND")),patch("backend.lab_engine.call_openrouter") as provider:
            t=self.start("identify","Local roll OCR");self.drain()
            for _ in range(40):
                rows=self.req("GET",t)["results"]
                if all(r["status"]=="done" for r in rows):break
                time.sleep(.03)
            self.assertTrue(all(r["usage"]["cost"]==0 and r["output"]["identity_state"]=="review" for r in rows))
            self.req("PUT",self.url+"/review",{"stage":"identify","revision":0,"choices":{rows[0]["member_id"]:rows[0]["id"]}},409)
            self.assertEqual(self.state()["revision"],0)
            provider.assert_not_called()

    def test_report_labels_follow_reviewed_identity_and_preserve_copy_ids(self):
        self.req("POST","/admin/school/students",{"class_id":self.fx.section["A"],"roll":"008","name":"Second student"})
        self.create(2)
        report = self.url + "/comparison"
        def labels():
            return self.req("GET",report)["copyLabels"]
        self.assertIn("Identification pending",labels()["C01"])
        def identify(roll):
            result={"choices":[{"message":{"content":json.dumps({"roll":roll,"status":"readable"})}}],"usage":{"cost":0}}
            with patch("backend.lab_engine.call_openrouter",return_value=result):
                trial=self.start("identify",next(iter(MODELS)))
                self.drain()
            return self.req("GET",trial)["results"]
        first=identify("007")
        self.assertIn("Unreviewed",labels()["C01"])
        second=identify("008")
        self.assertIn("Identification pending",labels()["C01"])
        self.carry("identify",{r["member_id"]:r["id"] for r in [first[0],second[1]]})
        self.assertEqual(labels(),{"C01":"Student A · Roll 007 · Science","C02":"Second student · Roll 008 · Science"})
        unit=self.req("GET",report)["trials"][0]["units"][1]
        self.assertEqual(unit["copies"],["C02"])
        self.assertEqual(unit["copyLabel"],labels()["C02"])
        self.req("POST","/admin/school/copies/"+self.ids[0]+"/confirm",{"roll":"008"})
        confirmed=labels()
        self.assertTrue(all("Second student · Roll 008" in name for name in confirmed.values()))
        self.assertNotEqual(confirmed["C01"],confirmed["C02"])

    def test_desktop_report_import_is_scoped_idempotent_and_exports_marks(self):
        self.create(2)
        state=self.state()
        digest=state["members"][0]["selection"]["source"]
        key=self.fx.fixture.key
        metrics={"calls":2,"observed":2,"seconds":30,"input_tokens":300,"cached_tokens":40,
                 "output_tokens":80,"estimated_usd":.01,"price_model":"reference","fx":92}
        rows=[{"copies":[sid],"source_sha":digest,"metrics":metrics,"output":"Q1. "+str(i)}
              for i,sid in enumerate(reversed(self.ids))]
        grades=[{**r,"transcript":r["output"],"rubric":key,"output":AI} for r in rows]
        pack={"version":1,"source":"desktop1","model":"gpt-6.2-astra","started":"2027-01-01T06:00:00Z",
              "trials":{"transcribe":rows,"grade":grades}}
        endpoint=self.url+"/desktop-import"
        self.assertEqual(self.fx.client.post(endpoint,headers={"Authorization":"Bearer student"},json=pack).status_code,403)
        ids=self.req("POST",endpoint,pack)
        self.assertEqual(self.req("POST",endpoint,pack),ids)
        self.assertEqual(self.state()["revision"],state["revision"])
        self.assertFalse(self.state()["options"])
        self.assertFalse(self.fx.fixture.worker.process_one())
        data=self.req("GET",self.url+"/comparison")
        tr=next(t for t in data["trials"] if t["step"]=="transcribe")
        self.assertEqual([u["output"] for u in tr["units"]],["Q1. 1","Q1. 0"])
        expected_usd=((300-40)*8 + 40*.4 + 80*40)/1_000_000
        self.assertAlmostEqual(tr["units"][0]["cost"],expected_usd*92)
        self.assertEqual(tr["units"][0]["tokens"],380)
        self.assertEqual(tr["units"][0]["calls"],2)
        self.assertIn("$0.40 cache read",tr["costBasis"])
        # Simulate an already-reviewed run stored with the old fallback estimate.
        with self.fx.fixture.db.connect(write=True) as c:
            aid=tr["units"][0]["id"]
            old=c.execute("SELECT usage_json FROM lab_attempts WHERE id=?",(aid,)).fetchone()
            usage={**json.loads(old["usage_json"]),"price_model":"gpt-5.2-codex","estimated_usd":.01}
            c.execute("UPDATE lab_attempts SET usage_json=? WHERE id=?",(json.dumps(usage),aid))
        self.fx.fixture.db.initialize()
        self.fx.fixture.db.initialize()
        restored=next(t for t in self.req("GET",self.url+"/comparison")["trials"] if t["id"]==tr["id"])
        self.assertEqual(restored["units"],tr["units"])
        with self.archive(self.url+"/trials/"+ids["grade"]) as z:
            wb=load_workbook(BytesIO(z.read("scorecard.xlsx")),data_only=True)
            self.assertEqual(wb["Question marks"]["D2"].value,1)
            self.assertEqual(wb["Reviews"]["L2"].value,None)
            self.assertAlmostEqual(wb["Reviews"]["O2"].value,expected_usd)
        self.req("POST",endpoint,{**pack,"model":"different"},409)
        bad={**pack,"source":"other","trials":{"transcribe":rows,"grade":[grades[0]]}}
        self.req("POST",endpoint,bad,409)
        self.assertEqual(len(self.state()["trials"]),2)
        rubric={"copies":self.ids,"source_sha":digest,"metrics":metrics,"output":key}
        self.req("POST",endpoint,{**pack,"source":"new-key-run","trials":{"rubric":[rubric]}})
        shared=next(t for t in self.req("GET",self.url+"/comparison")["trials"] if t["step"]=="rubric")["units"]
        self.assertEqual(len(shared),1)
        self.assertEqual(shared[0]["copies"],["C01","C02"])

    def test_grading_accuracy_shares_teacher_marks_and_roundtrips_excel(self):
        self.create(2)
        members = self.state()["members"]
        key = self.fx.fixture.key
        rubric = {**key, "max_score": 6, "items": [
            {**key["items"][0], "question_type": "short_answer", "question_id": q, "max_marks": maximum}
            for q, maximum in [("1.a", 4), ("2", 2)]]}
        def import_grader(model, awards):
            result = {**AI, "score": sum(awards), "max_score": 6, "items": [
                {**AI["items"][0], "question_id": q["question_id"], "max_marks": q["max_marks"], "awarded_marks": award}
                for q, award in zip(rubric["items"], awards)]}
            rows = [{"copies": [sid], "source_sha": member["selection"]["source"], "transcript": "Q1. Work shown",
                     "rubric": rubric, "output": result, "metrics": {"calls": 1, "observed": 1, "fx": 90,
                     "price_model": "sample", "input_tokens": 10, "cached_tokens": 0, "output_tokens": 5,
                     "seconds": 1, "estimated_usd": .01}}
                    for sid, member in zip(self.ids, members)]
            return self.req("POST", self.url+"/desktop-import", {"version": 1, "source": model, "model": model,
                "started": "2027-01-01T06:00:00Z", "trials": {"grade": rows}})["grade"]
        first, second = import_grader("grader-a", [3, 0]), import_grader("grader-b", [2, 1])
        grade_url = self.url + "/trials/" + first
        review = self.url + "/comparison/ratings"
        def save(*edits, expected=None):
            return self.req("PUT", review, {"changes": [], "teacher_marks": list(edits)}, expected)
        one = {"member": members[0]["id"], "question": "1.a", "maximum": 4, "previous": None, "value": 2}
        two = {**one, "question": "2", "maximum": 2, "value": 1}
        save(one, two)
        save(one, two)  # An identical retry is harmless.
        save({**one, "member": "outside"}, expected=409)
        save({**one, "maximum": 3}, expected=409)
        save({**one, "value": 4.5}, expected=422)
        save({**one, "previous": 2, "value": 1.5}, {**two, "value": 2}, expected=409)
        stats = {t["id"]: t["grade_score"] for t in self.state()["trials"]}
        self.assertEqual(stats[first], {"reviewed": 2, "maximum": 6, "error": 2})
        self.assertEqual(stats[second]["error"], 0)
        with self.archive(grade_url) as archive:
            raw = archive.read("scorecard.xlsx")
            calc = load_workbook(BytesIO(raw), data_only=True)
            self.assertAlmostEqual(calc["Run"]["B13"].value, 1-2/6)
            self.assertEqual(calc["Teacher marks"].max_row, 5)  # 2 copies × 2 questions, shared by both models.
            score_rows = {r[1]:r for r in list(calc["Model comparison"].values)[4:6]}
            self.assertEqual(score_rows[second][5], 1)
            self.assertEqual(score_rows[first][8], .5)
            first_label = self.req("GET", self.url+"/comparison")["copyLabels"]["C01"]
            question_rows = [r for r in list(calc["Question marks"].values)[1:] if r[0] == first_label and "grader-a" in r[2]]
            self.assertEqual([r[10] for r in question_rows], [1, -1])
        wb = load_workbook(BytesIO(raw))
        sheet = wb["Teacher marks"]
        self.assertEqual(sheet["E2"].value, 2)
        sheet["E2"] = 2.5
        sheet["E3"] = None
        sheet["E5"] = 0
        dest = BytesIO()
        wb.save(dest)
        for _ in range(2):
            response = self.fx.client.post(grade_url+"/scores", headers=self.fx.admin, content=dest.getvalue())
            self.assertEqual(response.status_code, 200, response.text[:200])
        saved = self.req("GET", self.url+"/comparison")["teacherMarks"]
        self.assertEqual({(r["member"], r["question"]):r["mark"] for r in saved},
                         {(members[0]["id"], "1.a"): 2.5, (members[1]["id"], "2"): 0})
        with self.archive(grade_url) as archive:
            calc = load_workbook(BytesIO(archive.read("scorecard.xlsx")), data_only=True)
            self.assertAlmostEqual(calc["Run"]["B13"].value, 1-.5/6)
            self.assertEqual(calc["Run"]["B11"].value, 2)
        save({**one, "previous": 2.5, "value": None})
        save({**two, "member": members[1]["id"], "previous": 0, "value": None})
        self.assertEqual(self.req("GET", self.url+"/comparison")["teacherMarks"], [])
        with self.archive(grade_url) as archive:
            calc = load_workbook(BytesIO(archive.read("scorecard.xlsx")), data_only=True)
            self.assertIn(calc["Run"]["B13"].value, (None, ""))

    def test_generated_rubric_scores_roundtrip_per_question_once_per_key(self):
        self.create(2)
        key = self.fx.fixture.key
        first = key["items"][0]
        rubric = {**key, "max_score":first["max_marks"]*2,
                  "items":[first, {**first, "question_id":"2.b", "scoring_guidance":"Award for the stated method."}]}
        raw = {"choices":[{"message":{"content":json.dumps(rubric)}}],"usage":{"cost":0}}
        with patch("backend.lab_engine.call_openrouter",return_value=raw):
            trial=self.start("rubric",list(MODELS)[0]);self.drain()
        tid=trial.rsplit("/",1)[-1]
        base=self.url+"/comparison"
        def output():
            units=next(t for t in self.req("GET",base)["trials"] if t["id"]==tid)["units"]
            self.assertEqual(len(units),1)
            return units[0]
        u=output()
        self.assertEqual(u["copies"],["C01","C02"])
        self.assertEqual(u["questionReviews"],{})
        review={"score":0,"remarks":"Wrong marking rule","wrong_words":""}
        edit={"trial":tid,"result":u["id"],"question":"2.b","previous":None,"value":review}
        def save(cell,expected=None):
            return self.req("PUT",base+"/ratings",{"questions":[cell],"changes":[]},expected)
        save({**edit,"question":"unknown"},409)
        save({**edit,"value":{**review,"score":6}},422)
        save(edit);save(edit)
        self.assertEqual(output()["questionReviews"],{"2.b":review})
        with self.archive(trial) as archive:
            raw=archive.read("scorecard.xlsx")
            wb=load_workbook(BytesIO(raw))
            snap=load_workbook(BytesIO(raw),data_only=True)
            self.assertEqual(snap["Run"]["B11"].value,1)
            self.assertEqual(snap["Run"]["B13"].value,0)
            self.assertEqual(snap["Question reviews"]["H3"].value,rubric["items"][1]["scoring_guidance"])
            self.assertEqual(snap["Question reviews"]["E3"].value,first["expected_answer"])
            self.assertEqual(snap["Question reviews"].max_row,3)
        wb["Question reviews"]["G2"]=4
        dest=BytesIO();wb.save(dest)
        self.assertEqual(self.fx.client.post(trial+"/scores",headers=self.fx.admin,content=dest.getvalue()).status_code,200)
        self.assertEqual(output()["questionReviews"][first["question_id"]],{"score":4,"remarks":"","wrong_words":""})
        with self.archive(trial) as archive:
            wb=load_workbook(BytesIO(archive.read("scorecard.xlsx")),data_only=True)
            self.assertAlmostEqual(wb["Run"]["B13"].value,.4)
        self.assertEqual(self.state()["trials"][0]["question_scores"]["scored"],2)
        save({**edit,"value":None},409)
        save({**edit,"previous":review,"value":None})
        self.assertNotIn("2.b",output()["questionReviews"])

    def test_transcription_question_scores_and_mixed_input_export(self):
        self.create(2)
        first,second=list(MODELS)[:2]
        def response(model,prompt,*args,**kwargs):
            raw=json.dumps({"roll":"007","status":"readable"}) if "roll number" in prompt else "Q1. Blue\n2.ii — Light\n0.25 litres"
            return {"choices":[{"message":{"content":raw}}],"usage":{"cost":0}}
        with patch("backend.lab_engine.call_openrouter",side_effect=response):
            identity=self.start("identify",first); self.drain()
            self.carry("identify",{r["member_id"]:r["id"] for r in self.req("GET",identity)["results"]})
            trial=self.start("transcribe",first); self.drain()
            peer=self.start("transcribe",second); self.drain()
        tid=trial.rsplit("/",1)[1]
        a,b=[r["id"] for r in self.req("GET",trial)["results"]]
        other=self.req("GET",peer)["results"]
        with self.fx.fixture.db.connect(write=True) as c:
            c.execute("UPDATE lab_attempts SET usage_json=NULL WHERE id=?", (other[0]["id"],))
            ctx=json.loads(c.execute("SELECT input_json FROM lab_attempts WHERE id=?", (other[1]["id"],)).fetchone()["input_json"])
            ctx["prompt_hash"]="earlier prompt"
            c.execute("UPDATE lab_attempts SET input_json=? WHERE id=?", (json.dumps(ctx),other[1]["id"]))
        base=self.url+"/comparison"
        def result():
            return next(t for t in self.req("GET",base)["trials"] if t["id"]==tid)["units"][0]
        self.assertEqual(result()["questions"]["2.ii"], "Light\n0.25 litres")
        score={"score":0,"wrong_words":"blew","remarks":"Student wrote blue."}
        edit={"trial":tid,"result":a,"question":"1","previous":None,"value":score}
        save=lambda edits,expected=None:self.req("PUT",base+"/ratings",{"changes":[],"questions":edits},expected)
        save([edit]);save([edit])
        save([{**edit,"value":{**score,"score":6}}],422)
        save([{**edit,"trial":identity.rsplit("/",1)[1]}],409)
        save([{**edit,"result":b},{**edit,"value":{**score,"score":2}}],409)
        self.assertEqual(result()["questionReviews"]["1"],score)
        with self.archive(trial) as archive:
            wb=load_workbook(BytesIO(archive.read("scorecard.xlsx")))
            summary=load_workbook(BytesIO(archive.read("scorecard.xlsx")),data_only=True)
        self.assertEqual(summary["Run"]["B13"].value,0)
        self.assertEqual(len(wb["Model comparison"]._charts[0].series),2)
        self.assertIn("1 / 2",[summary["Model comparison"].cell(i,11).value for i in (5,6)])
        sheet=wb["Question reviews"]
        row=next(c.row for c in sheet["A"] if c.value==a and sheet.cell(c.row,3).value=="1")
        sheet.cell(row,7,4)
        sheet.append([a,"C01","extra",None,None,"Missing from transcript",0])
        dest=BytesIO();wb.save(dest)
        self.assertEqual(self.fx.client.post(trial+"/scores",headers=self.fx.admin,content=dest.getvalue()).status_code,200)
        reviews=result()["questionReviews"]
        self.assertEqual(reviews["1"]["score"],4);self.assertEqual(reviews["extra"]["score"],0)
        with self.archive(trial) as archive:
            summary=load_workbook(BytesIO(archive.read("scorecard.xlsx")),data_only=True)
            self.assertAlmostEqual(summary["Run"]["B13"].value,.4)
        self.assertEqual(next(t for t in self.state()["trials"] if t["id"]==tid)["question_scores"]["scored"],2)
        save([{**edit,"previous":reviews["1"],"value":None}])
        self.assertNotIn("1",result()["questionReviews"])

    def test_manual_matrix_roundtrips_and_rejects_conflicts(self):
        self.create(2)
        base=self.url+"/comparison"
        client=self.fx.client
        self.assertEqual(client.get(base,headers={"Authorization":"Bearer outside"}).status_code,404)
        self.assertEqual(client.get(base).status_code,401)
        initial=self.req("GET",base)
        self.assertEqual(initial["trials"],[])
        self.assertEqual(initial["criteria"]["identify"],["Correct roll number"])
        original=initial["criteria"]["rubric"]
        self.req("PUT",base+"/criteria/rubric",{"previous":original,"labels":["Expected answers correct"]})
        self.req("PUT",base+"/criteria/rubric",{"previous":original,"labels":["Other measure"]},409)
        self.req("PUT",base+"/criteria/transcribe",{"previous":initial["criteria"]["transcribe"],"labels":["Other"]},422)
        self.req("PUT",base+"/criteria/identify",{"previous":["Correct roll number"],"labels":["Other"]},422)
        raw={"choices":[{"message":{"content":json.dumps({"roll":"007","status":"readable"})}}],"usage":{"cost":0}}
        with patch("backend.lab_engine.call_openrouter",return_value=raw):
            t1=self.start("identify",list(MODELS)[0]);self.drain()
            t2=self.start("identify",list(MODELS)[1]);self.drain()
        tr=self.req("GET",base)["trials"]
        self.assertEqual(len(tr),2)
        self.assertEqual(tr[0]["group"],tr[1]["group"])
        self.assertEqual(tr[0]["units"][0]["cost"],0)
        tid=t1.rsplit("/",1)[-1]
        aids=[r["id"] for r in self.req("GET",t1)["results"]]
        change={"trial":tid,"result":aids[0],"criterion":"Correct roll number","previous":None,"value":False}
        self.req("PUT",base+"/ratings",{"changes":[change]})
        self.req("PUT",base+"/ratings",{"changes":[change]})
        self.req("PUT",base+"/ratings",{"changes":[{**change,"result":aids[1],"value":True},{**change,"value":True}]},409)
        with self.archive(t1) as z:
            wb=load_workbook(BytesIO(z.read("scorecard.xlsx")))
            self.assertEqual(wb["Accuracy"]["C2"].value,"No")
            self.assertIsNone(wb["Accuracy"]["C3"].value)
            self.assertEqual(len(wb["Run charts"]._charts),2)
            self.assertEqual(len(wb["Model comparison"]._charts),1)
            self.assertEqual(len(wb["Model comparison"]._charts[0].series),2)
            self.assertIn("report.html",z.namelist())
        wb["Accuracy"]["C2"]="Yes";wb["Accuracy"]["C3"]="No"
        out=BytesIO();wb.save(out)
        self.assertEqual(client.post(t1+"/scores",headers=self.fx.admin,content=out.getvalue()).status_code,200)
        after=next(t for t in self.req("GET",base)["trials"] if t["id"]==tid)
        self.assertEqual([u["answers"]["Correct roll number"] for u in after["units"]],[True,False])
        self.req("PUT",base+"/ratings",{"changes":[{**change,"previous":True,"value":None}]})
        self.assertEqual(client.post(t1+"/scores",headers=self.fx.admin,content=out.getvalue()).status_code,409)
        unknown={**change,"trial":t2.rsplit("/",1)[-1]}
        self.req("PUT",base+"/ratings",{"changes":[unknown]},409)
