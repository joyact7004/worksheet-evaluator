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
            rubric=self.start("rubric",a);self.drain()
            rules=self.req("GET",rubric)["results"]
            self.assertEqual(len(set(r["id"] for r in rules)),1)
            with self.archive(rubric) as z:
                self.assertEqual(len([f for f in z.namelist() if f.endswith(".pdf")]),1)
            self.carry("rubric",{r["member_id"]:r["id"] for r in rules})
            tr=self.start("transcribe",a);self.drain()
            ts=self.req("GET",tr)["results"]
            self.carry("transcribe",{v["member_id"]:v["id"] for v in ts})
            grade=self.start("grade",a)
            self.assertEqual(calls.call_count,28)
            self.carry("rubric",{r["member_id"]:"registered:"+self.key for r in rules})
            self.drain()
            grades=self.req("GET",grade)["results"]
            self.assertTrue(all(g["input"]["rubric_ref"]==rules[0]["id"] and g["status"]=="done" for g in grades))
            self.assertEqual(calls.call_count,37)
            self.assertEqual(sum(call.args[0]==a for call in calls.call_args_list),28)
            self.assertFalse(self.fx.fixture.worker.process_one())
        with self.archive(identify) as z:
            self.assertEqual(len([s for s in z.namelist() if s.endswith(".jpg")]),9)
            sheet=load_workbook(BytesIO(z.read("scorecard.xlsx")))
            self.assertEqual(sheet["Reviews"].max_row,10)
            self.assertNotIn(two[0]["id"],z.read("report.html").decode())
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
