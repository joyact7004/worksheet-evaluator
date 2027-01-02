import base64
from io import BytesIO
import json
import os
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import httpx
from PIL import Image

import api_batch_runner as runner
import test_lab
from backend import lab_engine
from backend.school import read_roll
from backend.roll_ocr import ISSUES
from test_backend import AI


class SchoolTests(unittest.TestCase):
    def setUp(self):
        fixture=test_lab.LabPilotTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.client,self.app,self.fixture=fixture.client,fixture.app,fixture
        self.client.base_url=httpx.URL("https://testserver")
        self.admin=fixture.headers
        self.course={}
        for section in ("A","B"):
            c=self.req("POST","/admin/school/courses",{"grade":"6","section":section,"subject":"Science"})
            self.course[section]=c["id"]
        catalog=self.req("GET","/admin/school")["courses"]
        self.section={c["section"]:c["class_id"] for c in catalog}
        self.students={}
        for section in ("A","B"):
            self.students[section]=self.req("POST","/admin/school/students",{"class_id":self.section[section],
                "roll":"007","name":"Student "+section})["id"]
        self.teacher=self.req("POST","/admin/school/teachers",{"name":"Teacher A","username":"teacher-a",
            "password":"local-test-only","assignments":[{"class_id":self.section["A"],"subject":"Science"}]})["id"]
        self.req("POST","/teacher/web/login",{"username":"teacher-a","password":"local-test-only"})
        self.tid=self.req("POST","/teacher/web/tests",{"course_id":self.course["A"],"title":"Plant structures"})["id"]
        self.base="/teacher/web/tests/"+self.tid

    def req(self, method, path, body=None, expected=None):
        r=self.client.request(method,path,headers=self.admin,json=body)
        if expected:
            self.assertEqual(r.status_code,expected,r.text[:320])
        else:
            self.assertLess(r.status_code,300,r.text[:320])
        return r.json() if r.content else {}

    def publish(self):
        result=self.req("POST",self.base+"/pdf",{"revision":0,"data":base64.b64encode(self.fixture.pdf).decode()})
        self.assertTrue(result["reused"])
        k=self.req("POST",self.base+"/publish",{"revision":1})
        return k["key_version"]

    def submit(self,key,page_count=1):
        def put(url, *, headers,content,timeout):
            path=self.app.state.storage.path(unquote(urlsplit(url).path).split("/storage/")[1])
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(content)
            return httpx.Response(201,request=httpx.Request("PUT","https://storage.example"))
        img=BytesIO()
        Image.new("RGB",(300,500),"white").save(img,"PNG")
        payload={"center_id":"c","test_id":self.tid,"class_id":self.section["A"],"key_version":key,
                 "pages":[{"content_type":"image/png","data":base64.b64encode(img.getvalue()).decode()} for _ in range(page_count)]}
        with patch("httpx.put",side_effect=put):
            return self.req("POST","/public/submissions",payload)["submission_id"]

    def test_hierarchy_publish_pin_and_full_batch(self):
        self.assertEqual([c["id"] for c in self.req("GET","/teacher/web/tests")["courses"]],[self.course["A"]])
        self.req("POST","/teacher/web/tests",{"course_id":self.course["B"],"title":"Wrong class"},404)
        self.assertEqual(self.req("GET","/public/tests?center_id=c")["tests"],[])
        key=self.publish()
        sid=self.submit(key)
        edited=self.req("GET",self.base)["rubric"]
        edited["items"][0]["expected_answer"]="Different expected answer"
        self.req("PUT",self.base+"/draft",{"revision":2,"rubric":edited})
        self.req("PUT",self.base+"/draft",{"revision":2,"rubric":edited},409)
        new=self.req("POST",self.base+"/publish",{"revision":3})["key_version"]
        self.assertNotEqual(key,new)
        public=self.req("GET","/public/tests?center_id=c")["tests"]
        self.assertEqual([t["key_version"] for t in public],[new])
        self.assertNotIn("007",json.dumps(public))
        self.req("POST","/public/submissions",{"center_id":"c","pages":[{"content_type":"image/png","data":"MQ=="}]},422)
        run=self.req("POST","/lab/api/open/"+sid)["id"]
        state=self.req("GET","/lab/api/runs/"+run)
        self.assertEqual(state["selection"]["rubric"],"registered:"+key)
        self.req("PUT","/lab/api/runs/"+run+"/selection",{"revision":0,"stage":"rubric","ref":"registered:"+new},409)
        self.req("POST","/lab/api/runs/"+run+"/attempts",{"revision":0,"stage":"transcribe","model":"openai/gpt-6-luna",
            "request_id":"00000000-0000-4000-9000-000000000001"},409)
        with self.app.state.database.connect() as conn:
            day=conn.execute("SELECT submission_date FROM submissions WHERE id=?",(sid,)).fetchone()["submission_date"]
        batch=self.req("POST","/admin/batches",{"date":day,"idempotency_key":"school-fixture"})
        bid=batch["batch"]["id"]
        self.assertEqual(batch["items"][0]["school_key"]["id"],key)

        def ocr(crop):
            self.assertEqual(Image.open(BytesIO(crop)).size,(300,150))
            return "007",""
        class Client:
            def request(_,method,path,**kwargs):
                kwargs.pop("transient_retries",None)
                r=self.client.request(method,path,headers=self.admin,**kwargs)
                if not r.is_success: raise AssertionError(r.text)
                return r.json()
        def download(url,destination):
            name=unquote(urlsplit(url).path).split("/storage/")[1]
            destination.parent.mkdir(parents=True,exist_ok=True)
            destination.write_bytes(self.app.state.storage.path(name).read_bytes())
        def grade(item,row,out,*args,**kw):
            self.assertEqual(json.loads(Path(row["key_path"]).read_text())["items"][0]["expected_answer"],
                             self.fixture.key["items"][0]["expected_answer"])
            out.mkdir(parents=True,exist_ok=True)
            path=out/"evaluation.json";path.write_text(json.dumps(AI));return path, AI
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as d, patch("backend.school.read_roll",side_effect=ocr), \
                patch.object(runner,"download_page",side_effect=download),patch.object(runner,"resolve_local_tool"), \
                patch.object(runner.runner,"run_attempt",side_effect=grade),patch.object(runner,"discover_keys",side_effect=lambda r:r), \
                patch("grade_worksheet.run_codex",side_effect=AssertionError("Unexpected key or identification inference")):
            result=runner._run_api_batch(Client(),bid,{"worksheets":{}},Path(d),1,30,None,None)
        self.assertEqual(result["items"][0]["state"],"EVALUATED")
        with self.app.state.database.connect() as conn:
            row=conn.execute("""SELECT s.student_id,e.parsed_key_id FROM submissions s JOIN evaluations e
                ON e.submission_id=s.id WHERE s.id=?""",(sid,)).fetchone()
            self.assertEqual((row["student_id"],row["parsed_key_id"]),(self.students["A"],key))

    def test_review_scoping_draft_generation_and_management(self):
        key=self.publish()
        with patch("backend.lab_engine.call_openrouter",return_value={"choices":[{"message":{"content":json.dumps(self.fixture.key)}}]}):
            self.req("POST",self.base+"/parse",{"revision":2})
        sid=self.submit(key)
        rid=self.req("POST","/lab/api/open/"+sid)["id"]
        with patch("backend.school.read_roll",return_value=(None,"ROLL_NOT_FOUND")):
            result=self.req("POST","/lab/api/runs/"+rid+"/roll")
        self.assertEqual(result["identity_state"],"review")
        self.req("POST",f"/admin/school/copies/{sid}/confirm",{"roll":"7"},422)
        self.req("POST",f"/admin/school/copies/{sid}/confirm",{"roll":"007"})
        self.assertEqual(self.req("POST","/lab/api/runs/"+rid+"/roll")["student_name"],"Student A")
        attempts=self.req("GET","/lab/api/runs/"+rid)["attempts"]
        self.assertTrue(all(a["usage"]["cost"]==0 for a in attempts))
        self.req("POST","/admin/school/students",{"class_id":self.section["A"],"roll":"007","name":"Duplicate"},409)
        self.req("PUT","/admin/school/courses/"+self.course["B"],{"grade":"6","section":"B","subject":"Maths"})
        self.req("DELETE","/admin/school/courses/"+self.course["B"])
        self.req("PUT","/admin/school/teachers/"+self.teacher,{"name":"Updated","username":"new-teacher",
            "assignments":[{"class_id":self.section["A"],"subject":"Unconfigured"}]},422)
        self.assertEqual(self.req("GET","/admin/teachers")[0]["username"],"teacher-a")
        self.req("DELETE","/admin/teachers/"+self.teacher)
        self.req("GET","/teacher/web/tests",expected=401)

    def test_ocr_abstains_on_low_confidence_or_multiple_numbers(self):
        def read(lines):
            tsv="level\tblock_num\tpar_num\tline_num\tconf\ttext\n"
            for idx,(words,conf) in enumerate(lines):
                for w in words.split():
                    tsv+=f"5\t1\t1\t{idx}\t{conf}\t{w}\n"
            from subprocess import CompletedProcess
            with patch("backend.roll_ocr.subprocess.run",return_value=CompletedProcess([],0,tsv.encode())):
                return read_roll(b"synthetic crop")
        self.assertEqual(read([("Roll No: 007",94)]),("007",""))
        self.assertEqual(read([("Roll No: 7a015",94)]),("7A015",""))
        for lines, code in [
            ([("Class 7",99)], "ROLL_NOT_FOUND"), ([("Roll No: 007",70)], "ROLL_LOW_CONFIDENCE"),
            ([("Roll No: 7 A015",94)], "ROLL_AMBIGUOUS"), ([("Roll: 007 1",95)], "ROLL_AMBIGUOUS"),
            ([("Roll: 007",94),("Roll: 008",95)], "ROLL_AMBIGUOUS"),
            ([("Roll No: 007","nan")], "OCR_INVALID_OUTPUT"),
        ]:
            self.assertEqual(read(lines),(None,code))

    def test_engine_errors_identify_the_cause_without_exposing_stderr(self):
        private = b"private worksheet text"
        for exc,code in [
            (FileNotFoundError(), "OCR_ENGINE_MISSING"), (PermissionError(), "OCR_PERMISSION_DENIED"),
            (subprocess.TimeoutExpired("tesseract",18), "OCR_TIMEOUT"), (OSError(), "OCR_ENGINE_START_FAILED"),
            (subprocess.CalledProcessError(1,"tesseract",stderr=b"Error opening data file eng.traineddata "+private),"OCR_ENGLISH_DATA_MISSING"),
            (subprocess.CalledProcessError(2,"tesseract",stderr=private),"OCR_ENGINE_EXIT"),
        ]:
            with self.subTest(code=code), patch("backend.roll_ocr.subprocess.run",side_effect=exc):
                self.assertEqual(read_roll(b"image"),(None,code))
        with patch("backend.roll_ocr.subprocess.run",return_value=subprocess.CompletedProcess([],0,b"bad TSV")):
            self.assertEqual(read_roll(b"image"),(None,"OCR_INVALID_OUTPUT"))

    def test_paid_roll_reads_use_one_crop_and_confirm_only_the_selected_match(self):
        key = self.publish()
        sid = self.submit(key,page_count=2)
        rid = self.req("POST", "/lab/api/open/"+sid)["id"]
        url = "/lab/api/runs/"+rid
        with patch("backend.school.read_roll",return_value=(None,"OCR_TIMEOUT")):
            self.req("POST",url+"/roll",expected=504)
        models = self.req("GET","/lab/api/config")["stage_models"]["identify"]
        self.assertIn("qwen/qwen3.7-flash",models)
        raw = {"status":"readable","roll":"007"}
        def reply(request_url, *, json, headers, timeout):
            self.assertEqual(request_url,"https://openrouter.ai/api/v1/chat/completions")
            self.assertEqual(json["model"],model)
            parts = json["messages"][0]["content"]
            self.assertEqual(len(parts),2)
            self.assertEqual(parts[0]["text"],lab_engine.stage_prompt("school_roll"))
            self.assertNotIn("Student A",parts[0]["text"])
            image = base64.b64decode(parts[1]["image_url"]["url"].split(",")[1])
            self.assertEqual(Image.open(BytesIO(image)).size,(300,150))
            return httpx.Response(200,json={"provider":"mock","id":"sample","usage":{"cost":0.001,"total_tokens":53},
                "choices":[{"message":{"content":lab_engine.encoded(raw)}}]})
        with patch("backend.lab_engine.httpx.post",side_effect=reply) as provider, patch.dict(os.environ,LAB_INR_PER_USD="100"):
            for model in models:
                body = {"request_id":str(uuid4()),"model":model,"revision":0,"stage":"identify"}
                aid = self.req("POST",url+"/attempts",body)["id"]
                self.assertEqual(self.req("POST",url+"/attempts",body)["id"],aid)
                self.assertTrue(self.fixture.worker.process_one())
            self.assertEqual(provider.call_count,len(models))
        state = self.req("GET",url)
        self.assertEqual(state["school"]["identity_state"],"review")
        attempt = next(a for a in state["attempts"] if a["id"]==aid)
        self.assertEqual(attempt["output"]["student_name"],"Student A")
        self.assertEqual(attempt["output"]["detected_roll"],"007")
        self.assertEqual(attempt["input"]["identification_mode"],"school_roll")
        self.assertEqual(attempt["usage"]["cost"],0.001)
        report=self.client.get(url+"/benchmark.html",headers=self.admin).text
        self.assertIn(f"₹{len(models)*0.1:.4f}",report)
        self.assertIn("qwen/qwen3.7-flash",report)
        self.req("PUT",url+"/selection",{"stage":"identify","ref":aid,"revision":0})
        state=self.req("GET",url)
        self.assertEqual(state["school"]["identity_state"],"confirmed")
        self.assertEqual(state["selection"]["rubric"],"registered:"+key)
        with patch.dict(os.environ,OPENROUTER_API_KEY=""), patch("backend.school.read_roll",return_value=("007","")) as local:
            compare=url+"/roll?compare_id="+str(uuid4())
            self.assertEqual(self.req("POST",compare)["student_name"],"Student A")
            self.req("POST",compare)
            local.assert_called_once()
        self.req("POST",url+"/attempts",{"request_id":str(uuid4()),"model":model,"stage":"transcribe","revision":1})

    def test_unclear_unknown_or_conflicting_model_roll_cannot_assign(self):
        other=self.req("POST","/admin/school/students",{"class_id":self.section["A"],"name":"Other","roll":"008"})["id"]
        sid=self.submit(self.publish())
        rid=self.req("POST","/lab/api/open/"+sid)["id"]
        url="/lab/api/runs/"+rid
        for status,roll in [("unclear","007"),("missing",None),("readable","055"),("readable","007")]:
            aid=self.req("POST",url+"/attempts",{"stage":"identify","revision":0,"model":"qwen/qwen3.7-flash","request_id":str(uuid4())})["id"]
            result={"choices":[{"message":{"content":json.dumps({"status":status,"roll":roll})}}]}
            with patch("backend.lab_engine.call_openrouter",return_value=result):
                self.fixture.worker.process_one()
            a=next(a for a in self.req("GET",url)["attempts"] if a["id"]==aid)
            self.assertIsNone(a["usage"])
            if roll=="007" and status=="readable":
                self.req("POST",f"/admin/school/copies/{sid}/confirm",{"roll":"008","student_id":other})
            else:
                self.assertEqual(a["output"]["identity_state"],"review")
            self.req("PUT",url+"/selection",{"stage":"identify","ref":aid,"revision":0},409)
        self.assertEqual(self.req("GET",url)["school"]["detected_roll"],"008")

    def test_model_roll_cost_when_header_or_model_output_fails(self):
        rid=self.req("POST","/lab/api/open/"+self.submit(self.publish()))["id"]
        url="/lab/api/runs/"+rid
        for unreadable in (True,False):
            aid=self.req("POST",url+"/attempts",{"stage":"identify","revision":0,"model":"qwen/qwen3.7-flash","request_id":str(uuid4())})["id"]
            paid={"choices":[{"message":{"content":"invalid JSON"}}],"usage":{"cost":0.0004}}
            with patch("backend.lab_engine.call_openrouter",return_value=paid) as provider:
                if unreadable:
                    with patch("backend.lab_engine.read_object",side_effect=FileNotFoundError()):
                        self.fixture.worker.process_one()
                    provider.assert_not_called()
                else:
                    self.fixture.worker.process_one()
                    provider.assert_called_once()
            a=next(a for a in self.req("GET",url)["attempts"] if a["id"]==aid)
            self.assertEqual(a["status"],"failed")
            self.assertEqual(a["usage"]["cost"],0 if unreadable else 0.0004)

    def test_legacy_failure_retry_and_attempt_history(self):
        sid=self.submit(self.publish())
        rid=self.req("POST","/lab/api/open/"+sid)["id"]
        url="/lab/api/runs/"+rid
        with self.app.state.database.connect(write=True) as c:
            c.execute("UPDATE school_copies SET identity_state='review', reason=? WHERE submission_id=?",
                      ("Local OCR unavailable. Inspect the first-page crop.",sid))
        prior=self.req("GET",url)["school"]
        self.assertEqual(prior["ocr_error"]["code"],"OCR_LEGACY_FAILURE")
        self.assertEqual(prior["retry_token"],"legacy")
        with patch("backend.school.read_roll",side_effect=[(None,"OCR_TIMEOUT"),("007","")]) as read:
            cached=self.req("POST",url+"/roll",expected=503)
            self.assertEqual(cached["retry_token"],"legacy")
            read.assert_not_called()
            first=self.req("POST",url+"/roll?retry_of=legacy",expected=504)
            self.assertEqual(first["ocr_error"]["code"],"OCR_TIMEOUT")
            self.assertTrue(first["ocr_error"]["retryable"])
            self.assertIn("18",first["reason"])
            self.assertEqual(self.req("POST",url+"/roll?retry_of=legacy",expected=504),first)
            review=next(r for r in self.req("GET","/admin/school")["reviews"] if r["submission_id"]==sid)
            self.assertEqual(review["ocr_error"],first["ocr_error"])
            matched=self.req("POST",url+"/roll?retry_of="+review["retry_token"])
            self.assertEqual(matched["student_name"],"Student A")
            self.assertIsNone(matched["ocr_error"])
            self.req("POST",url+"/roll?retry_of="+review["retry_token"])
            self.assertEqual(read.call_count,2)
        attempts=self.req("GET",url)["attempts"]
        self.assertEqual(len(attempts),3)
        self.assertTrue(all(a["usage"]["cost"]==0 for a in attempts))

    def test_fetch_decode_and_roster_failure_responses(self):
        key=self.publish()
        for target,effect,code,status in [
            ("backend.lab_engine.read_object",httpx.ConnectError("sensitive signed URL"),"HEADER_FETCH_FAILED",502),
            ("backend.lab_engine.image_bytes",ValueError("private image"),"HEADER_IMAGE_INVALID",422),
            ("backend.school.read_roll",lambda _:("099",""),"ROLL_NOT_IN_ROSTER",200),
        ]:
            sid=self.submit(key)
            rid=self.req("POST","/lab/api/open/"+sid)["id"]
            with patch(target,side_effect=effect):
                result=self.req("POST","/lab/api/runs/"+rid+"/roll",expected=status)
            self.assertEqual(result["ocr_error"]["code"],code)
            self.assertEqual(result["reason"],ISSUES[code].message)
            self.assertEqual(bool(result["retry_token"]),status>=500)
            self.assertNotIn("sensitive",str(result))
            # Batch clients still receive a saved review as a workflow result.
            self.assertEqual(self.req("POST","/admin/school/copies/"+sid+"/identify")["ocr_error"],result["ocr_error"])

    def test_teacher_key_scope_and_stale_upload(self):
        first = self.publish()
        url = "/admin/parsed-keys"
        query = {"worksheet_id": "school-" + first, "pdf_sha256": self.fixture.sha, "parser_version": "teacher-v1"}
        self.assertEqual(self.client.get(url, params=query, headers=self.admin).status_code, 200)
        outside = {"Authorization": "Bearer outside"}
        self.assertEqual(self.client.get(url, params=query, headers=outside).status_code, 404)
        self.req("POST", url, {**query, "key": self.fixture.key}, 409)
        self.req("POST", self.base + "/publish", {"revision": 2})
        with patch("httpx.put", side_effect=AssertionError("Stale selection must be rejected before storing images")):
            self.req("POST", "/public/submissions", {"center_id": "c", "test_id": self.tid, "key_version": first,
                     "pages": [{"content_type": "image/png", "data": "MQ=="}]}, 409)

    def test_edit_alphanumeric_roll_and_move_between_sections(self):
        import backend.school as school
        with self.app.state.database.connect(write=True) as conn:
            independent = school.ensure_section(conn, "c", "Class 8", "A")
        self.assertIn(independent, [s["class_id"] for s in self.req("GET","/admin/school")["sections"]])
        self.assertNotIn(independent, [c["class_id"] for c in self.req("GET","/admin/school")["courses"]])
        original = {"name":"Original", "class_id":self.section["A"], "roll":"6A001"}
        uid = self.req("POST","/admin/school/students",{**original,"roll":"6a001"})["id"]
        endpoint = "/admin/school/students/"+uid
        changed = {"name":"Corrected", "class_id":independent, "roll":"8A001", "previous":original}
        self.req("PUT",endpoint,{**changed,"class_id":self.section["B"],"roll":"007"},409)
        other = self.client.put(endpoint,headers={"Authorization":"Bearer outside"},json=changed)
        self.assertEqual(other.status_code,404)
        self.assertEqual(self.req("PUT",endpoint,changed)["id"],uid)
        self.req("PUT",endpoint,changed,409)
        with self.app.state.database.connect() as conn:
            memberships = [r["class_id"] for r in conn.execute("SELECT class_id FROM class_memberships WHERE user_id=?",(uid,))]
            self.assertEqual(memberships,[independent])
        row = next(r for r in self.req("GET","/admin/school")["students"] if r["student_id"]==uid)
        self.assertEqual((row["name"],row["roll"],row["class_id"]),("Corrected","8A001",independent))

    def test_snapshot_and_manual_confirmation_after_roll_reassignment(self):
        key=self.publish()
        old=self.students["A"]
        before=self.submit(key)
        manually=self.submit(key)
        original={"class_id":self.section["A"],"roll":"007","name":"Student A"}
        self.req("PUT","/admin/school/students/"+old,{**original,"roll":"6A007","previous":original})
        replacement=self.req("POST","/admin/school/students",{**original,"name":"Replacement"})["id"]
        with patch("backend.school.read_roll",return_value=("007","")):
            self.req("POST",f"/admin/school/copies/{before}/identify")
        endpoint=f"/admin/school/copies/{manually}/confirm"
        self.req("POST",endpoint,{"roll":"007","student_id":old},409)
        self.req("POST",endpoint,{"roll":"007","student_id":replacement})
        with self.app.state.database.connect() as conn:
            for sid,student in [(before,old),(manually,replacement)]:
                self.assertEqual(conn.execute("SELECT student_id FROM submissions WHERE id=?",(sid,)).fetchone()["student_id"], student)

    def test_teacher_sees_provider_status_without_provider_body(self):
        self.publish()
        response = httpx.Response(402, json={"error":{"message":"private-provider-detail"}})
        with patch("backend.lab_engine.httpx.post", return_value=response), \
                self.assertLogs("backend.school", level="WARNING") as logs:
            result = self.req("POST", self.base + "/parse", {"revision":2}, 502)
        self.assertIn("OpenRouter returned HTTP 402", result["detail"])
        self.assertNotIn("private-provider-detail", result["detail"])
        self.assertNotIn("private-provider-detail", " ".join(logs.output))

    def test_teacher_can_generate_with_each_rubric_model(self):
        self.publish()
        menu = self.req("GET", "/teacher/web/tests")
        self.assertEqual(menu["models"], {
            **lab_engine.MODELS,
            "moonshotai/kimi-k3.1-pro": "Kimi K3.1 Pro",
            "openai/gpt-6.2-astra": "GPT-6.2 Astra",
            "openai/gpt-6.3-astra": "GPT-6.3 Astra",
        })
        self.assertEqual(menu["default_model"], "openai/gpt-6-luna")
        result = {"choices": [{"message": {"content": json.dumps(self.fixture.key)}}]}
        with patch("backend.lab_engine.call_openrouter", return_value=result) as provider:
            revision = 2
            self.req("POST", self.base + "/parse", {"revision": revision, "model": "unlisted"}, 422)
            provider.assert_not_called()
            for model in menu["models"]:
                with self.subTest(model=model):
                    self.req("POST", self.base + "/parse", {"revision": revision, "model": model})
                    used_model, prompt, pages = provider.call_args.args
                    self.assertEqual(used_model, model)
                    self.assertEqual(prompt, lab_engine.stage_prompt("rubric"))
                    self.assertTrue(pages)
                    revision += 2
            self.assertEqual(provider.call_count, len(menu["models"]))

    def test_printed_true_false_marks_survive_generation_publication_and_grading(self):
        from PIL import ImageDraw
        from grade_worksheet import validate_key, validate_scores

        scan = Image.new("RGB", (640, 180), "white")
        ImageDraw.Draw(scan).multiline_text((12, 12),
            "1. True or false? A square has four sides. [0.5 marks] True\n"
            "2. True or false? All rectangles are squares. [2 marks] False\n"
            "3. State true or false and correct the statement. [2 marks]\n"
            "   A triangle has four sides. False (1); a triangle has three sides (1).", fill="black")
        pdf = BytesIO()
        scan.save(pdf, "PDF")
        self.req("POST", self.base+"/pdf", {"revision": 0, "data": base64.b64encode(pdf.getvalue()).decode()})
        base = self.fixture.key["items"][0]
        key = {**self.fixture.key, "max_score": 4.5, "items": [
            {**base, "question_id":"1", "max_marks":0.5, "expected_answer":"True", "scoring_guidance":"0.5 for True"},
            {**base, "question_id":"2", "max_marks":2, "scoring_guidance":"2 for False"},
            {**base, "question_id":"3", "question_type":"true_false_with_components", "max_marks":2,
             "expected_answer":"False; three sides", "scoring_guidance":"1 for False, 1 for three sides"}]}
        reply = {"choices":[{"message":{"content":json.dumps(key)}}]}
        with patch("backend.lab_engine.call_openrouter", return_value=reply) as provider:
            self.req("POST", self.base+"/parse", {"revision":1})
        _, prompt, pages = provider.call_args.args
        self.assertIn("printed maximum", prompt)
        self.assertEqual(len(pages), 1)
        draft = self.req("GET", self.base)
        self.assertEqual(draft["rubric"], key)
        self.req("POST", self.base+"/publish", {"revision":draft["revision"]})
        validate_key(key, 1)
        result = {**AI, "score":3.5, "max_score":4.5, "items":[
            {**AI["items"][0], "question_id":item["question_id"], "max_marks":item["max_marks"], "awarded_marks":mark}
            for item, mark in zip(key["items"], [0.5, 2, 1])]}
        def check_both(grade):
            lab_engine.parse_output("grade", json.dumps(grade), {"rubric": key})
            validate_scores(grade, key)
        check_both(result)
        for mark in (0, 1):
            changed = {**result, "score":1.5+mark, "items":[result["items"][0],
                       {**result["items"][1], "awarded_marks":mark}, result["items"][2]]}
            if mark == 0:
                check_both(changed)
            else:
                with self.assertRaisesRegex(ValueError, "0 or 2"):
                    lab_engine.parse_output("grade", json.dumps(changed), {"rubric": key})
                with self.assertRaisesRegex(ValueError, "0 or 2"):
                    validate_scores(changed, key)

    def test_teacher_metering_survives_edits_reuse_and_export(self):
        from backend.rubric_metrics import setup_section
        self.publish()
        good = {"id":"generated-1","provider":"test-provider","usage":{"cost":0.012,"total_tokens":120,
                "prompt_tokens":90,"completion_tokens":30},"choices":[{"message":{"content":json.dumps(self.fixture.key)}}]}
        bad = {**good, "usage":{"cost":0.003}, "choices":[{"finish_reason":"length"}]}
        with patch.dict(os.environ,LAB_INR_PER_USD="100"), patch("backend.lab_engine.call_openrouter",side_effect=[bad,good]):
            self.req("POST",self.base+"/parse",{"revision":2},502)
            self.req("POST",self.base+"/parse",{"revision":3,"model":"google/gemini-3.8-flash"})
        self.req("PUT",self.base+"/draft",{"revision":5,"rubric":self.fixture.key})
        key = self.req("POST",self.base+"/publish",{"revision":6})["key_version"]
        sid = self.submit(key)
        rid = self.req("POST","/lab/api/open/"+sid)["id"]
        endpoint="/lab/api/runs/"+rid
        setup=self.req("GET",endpoint)["teacher_setup"]
        self.assertFalse(setup["history_unknown"])
        self.assertEqual({e["status"] for e in setup["events"]},{"done","failed"})
        self.assertEqual({e["status"]:e["model"] for e in setup["events"]},
                         {"failed":"openai/gpt-6-luna","done":"google/gemini-3.8-flash"})
        self.assertTrue(all(e["elapsed"]>=e["provider_seconds"]>=0 for e in setup["events"]))
        report=self.client.get(endpoint+"/benchmark.html",headers=self.admin)
        self.assertEqual(report.status_code,200)
        self.assertIn("₹1.5000", report.text)
        self.assertIn("google/gemini-3.8-flash", report.text)
        self.assertIn("0 attempts",report.text)
        self.assertEqual(self.client.get(endpoint+"/benchmark.html",headers={"Authorization":"Bearer outside"}).status_code,404)
        with self.app.state.database.connect() as c:
            day=c.execute("SELECT submission_date FROM submissions WHERE id=?",(sid,)).fetchone()["submission_date"]
        self.submit(key)
        batch=self.req("POST","/admin/batches",{"date":day,"idempotency_key":"setup-metrics"})
        self.assertEqual(batch["teacher_rubrics"],[setup])
        from benchmark_report import collect, render
        with tempfile.TemporaryDirectory() as directory:
            job = Path(directory)
            (job/"summary.json").write_text(json.dumps({"updated_at":"2026-12-29T12:00:00+00:00","counts":{}}))
            (job/"teacher-rubrics.json").write_text(json.dumps(batch["teacher_rubrics"]))
            desktop = render([collect(job)])
            self.assertIn("Teacher rubric setup",desktop)
            self.assertIn("₹1.5000",desktop)
        self.tid=self.req("POST","/teacher/web/tests",{"course_id":self.course["A"],"title":"Second test"})["id"]
        self.base="/teacher/web/tests/"+self.tid
        other=self.publish()
        rid=self.req("POST","/lab/api/open/"+self.submit(other))["id"]
        reused=self.req("GET","/lab/api/runs/"+rid)["teacher_setup"]
        self.assertEqual(reused["events"], setup["events"])
        self.assertIn("2 recorded preparation attempts",setup_section([setup,reused,setup]))
        self.assertIn("₹1.5000",setup_section([setup,reused,setup]))
