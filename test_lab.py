from dataclasses import replace
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from backend.app import create_app
from backend.config import Settings
from backend.lab import LabWorker
from backend.lab_engine import MODELS, sha
from backend.security import expiry, token_hash
from test_backend import AI, KEY


class LabPilotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        cfg = replace(Settings.from_environment(), database_url="sqlite:///" + (root/"db").as_posix(),
                      storage_backend="local", local_storage_root=root/"files")
        env = patch.dict(os.environ, OPENROUTER_API_KEY="")
        env.start()
        self.addCleanup(env.stop)
        self.app = create_app(cfg)
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.db = self.app.state.database
        self.worker = LabWorker(self.db, self.app.state.storage)
        image = Image.new("RGB", (240, 400), "white")
        pdf = BytesIO()
        image.save(pdf, "PDF")
        self.pdf = pdf.getvalue()
        self.sha = sha(self.pdf)
        self.key = {**KEY, "worksheet_title": "Class 6 Science Chapter 2 Worksheet 1 Plants"}
        with self.db.connect(write=True) as c:
            for center in ("c", "other"):
                c.execute("INSERT INTO centers VALUES(?,?,?)", (center, center, "Asia/Kolkata"))
            c.execute("INSERT INTO classes VALUES('class','c','Class 6')")
            for uid, role, center in [("admin","ADMIN","c"), ("student","STUDENT","c"), ("outside","ADMIN","other")]:
                c.execute("INSERT INTO users(id,center_id,email,name,password_hash,role) VALUES(?,?,?,?,?,?)",
                          (uid,center,uid+"@example.com",uid,"unused",role))
                c.execute("INSERT INTO sessions VALUES(?,?,?)", (token_hash(uid),uid,expiry(3600)))
            c.execute("""INSERT INTO submissions(id,center_id,student_id,class_id,worksheet_id,subject,worksheet_title,
                submission_date,created_at,updated_at,status) VALUES('copy','c','student','class','unknown',
                'Science','Plants','2026-12-28','2026-12-28','2026-12-28','PENDING')""")
            for n in (1, 2):
                path = self.app.state.storage.path(str(n)+".png")
                image.save(path)
                c.execute("INSERT INTO submission_pages VALUES('copy',?,?,?,?)",
                          (n,path.name,"image/png",path.stat().st_size))
            c.execute("INSERT INTO parsed_keys VALUES(?,?,?,?,?,?,?,?)",
                      ("base","ws",self.sha,"v1",json.dumps(self.key),"hash",1,"2026-12-28"))
        self.headers = {"Authorization":"Bearer admin"}
        self.rid = self.request("POST","/lab/api/open/copy")["id"]
        self.url = "/lab/api/runs/" + self.rid
        os.environ["OPENROUTER_API_KEY"] = "synthetic-test-key"

    def request(self, method, path, **kw):
        r = self.client.request(method, path, headers=self.headers, **kw)
        self.assertLess(r.status_code, 300, r.text[:600])
        return r.json()

    def state(self):
        return self.request("GET",self.url)

    def choose(self, stage, ref):
        self.request("PUT",self.url+"/selection",json={"stage":stage,"ref":ref,"revision":self.state()["revision"]})

    def queue(self, stage, model, request_id=None):
        args = {"stage":stage,"model":model,"revision":self.state()["revision"],"request_id":request_id or str(uuid4())}
        return self.request("POST",self.url+"/attempts",json=args)["id"]

    def upload(self):
        self.request("POST","/lab/api/sources",params={"title":self.key["worksheet_title"]},content=self.pdf)

    def test_transcription_trims_key_and_reports_local_errors_safely(self):
        result = httpx.Response(200, json={"choices":[{"message":{"content":"1. Five"}}]})
        model = "moonshotai/kimi-k3"
        with patch.dict(os.environ, OPENROUTER_API_KEY='  "synthetic-test-key"\r\n'), \
                patch("backend.lab_engine.httpx.post", return_value=result) as post:
            self.queue("transcribe", model)
            self.worker.process_one()
            self.assertEqual(self.state()["attempts"][0]["status"], "done")
            self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer synthetic-test-key")
            self.assertEqual(len(post.call_args.kwargs["json"]["messages"][0]["content"]), 3)
        for target, expected in [
            ("backend.lab_engine.httpx.post", "could not send the OpenRouter request"),
            ("backend.lab_engine.read_object", "preparing worksheet inputs"),
        ]:
            aid = self.queue("transcribe", model)
            with patch(target, side_effect=httpx.LocalProtocolError("private-header-detail")):
                self.worker.process_one()
            attempt = next(a for a in self.state()["attempts"] if a["id"] == aid)
            self.assertIn(expected, attempt["error"])
            self.assertNotIn("private-header-detail", attempt["error"])
            self.assertIsNone(attempt["usage"])

    def test_malformed_key_is_rejected_before_queueing(self):
        for value in ["  ", "test-key\nsecond-line", "Bearer test-key", "test-key\u200b"]:
            with self.subTest(value=value), patch.dict(os.environ, OPENROUTER_API_KEY=value):
                config = self.request("GET", "/lab/api/config")
                self.assertFalse(config["configured"])
                self.assertNotIn("test-key", config["configuration_error"])
                r = self.client.post(self.url+"/attempts", headers=self.headers, json={
                    "stage":"transcribe","model":"moonshotai/kimi-k3","request_id":str(uuid4()),"revision":0})
                self.assertEqual(r.status_code, 503)
                self.assertEqual(r.json()["detail"], config["configuration_error"])
        self.assertEqual(self.state()["attempts"], [])

    def test_four_manual_steps_compare_and_pin_versions(self):
        self.upload()
        calls = []
        heading = dict(header_text="Plants",student_name="",class_label="Class 6",section="",subject="Science",
                       chapter="Chapter 2",worksheet_number="1",worksheet_title="Plants",uncertainties=[])
        def reply(model, prompt, images):
            calls.append((model, prompt, images))
            if "Perform OCR" in prompt:
                raw = json.dumps(heading)
                self.assertEqual([Image.open(BytesIO(i)).size for i in images], [(240,120)])
            elif "key-parser" in prompt or "# Answer-key parser" in prompt:
                self.assertEqual(len(images), 1)
                raw = json.dumps(self.key)
            elif "Execute PASS 1 ONLY" in prompt:
                self.assertEqual(len(images),2)
                self.assertNotIn('"expected_answer":', prompt)
                raw = "Q1 · F"
            else:
                self.assertEqual(images, [])
                self.assertIn("Q1 · F", prompt)
                raw = json.dumps(AI)
            return {"id":"g", "provider":"mock","choices":[{"message":{"content":raw},"finish_reason":"stop"}],
                    "usage":{"cost":0.001,"prompt_tokens":20,"completion_tokens":10,"total_tokens":30}}
        with patch("backend.lab_engine.call_openrouter",side_effect=reply):
            models=list(MODELS)
            astra="openai/gpt-6.3-astra"
            menus=self.request("GET","/lab/api/config")["stage_models"]
            for model_id in (astra, "openai/gpt-6.2-astra"):
                self.assertEqual({s for s,ids in menus.items() if model_id in ids},{"grade","rubric"})
            for stage in ("identify","transcribe"):
                self.assertEqual(self.client.post(self.url+"/attempts",headers=self.headers,json={
                    "stage":stage,"model":astra,"request_id":str(uuid4()),"revision":0}).status_code,422)
            request_id=str(uuid4())
            first=self.queue("identify",models[0],request_id)
            self.assertEqual(first,self.queue("identify",models[0],request_id))
            self.assertEqual(calls,[])
            self.assertTrue(self.worker.process_one())
            self.assertFalse(self.worker.process_one())
            second=self.queue("identify",models[1])
            self.worker.process_one()
            self.assertEqual(calls[0][2],calls[1][2])
            self.choose("identify",second)
            self.assertEqual(self.state()["selection"]["source"],self.sha)
            self.choose("rubric","registered:base")
            self.assertEqual(len(calls),2)
            candidate=self.queue("rubric",astra)
            self.worker.process_one()
            self.choose("rubric",candidate)
            self.assertEqual(self.request("GET",self.url+"/rubric?ref=registered:base"),self.key)
            transcript=self.queue("transcribe",models[3])
            self.worker.process_one()
            self.choose("transcribe",transcript)
            grade=self.queue("grade",astra)
            self.worker.process_one()
            self.choose("grade",grade)
            self.assertFalse(self.worker.process_one())
            attempts=self.state()["attempts"]
            record=next(a for a in attempts if a["id"]==grade)
            self.assertEqual([calls[2][0], calls[-1][0]],[astra,astra])
            self.assertEqual(record["input"]["rubric_ref"],candidate)
            self.assertEqual(record["input"]["transcript_ref"],transcript)
            self.assertEqual(record["usage"]["cost"],0.001)
            self.assertGreater(record["elapsed"],0)
            self.assertEqual(len(attempts),5)
            self.choose("rubric","registered:base")
            self.assertNotIn("grade",self.state()["selection"])
        with self.db.connect() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) AS n FROM parsed_keys").fetchone()["n"],1)
            self.assertEqual(c.execute("SELECT status FROM submissions").fetchone()["status"],"PENDING")
            self.assertEqual(c.execute("SELECT COUNT(*) AS n FROM evaluations").fetchone()["n"],0)

    def test_isolation_missing_key_and_failed_metering(self):
        self.assertEqual(self.client.get(self.url).status_code,401)
        for user, code in [("student",403),("outside",404)]:
            self.assertEqual(self.client.get(self.url,headers={"Authorization":"Bearer "+user}).status_code,code)
        self.assertFalse(self.state()["catalog"])
        self.upload()
        self.choose("source",self.sha)
        r=self.client.post("/lab/api/sources?title=Wrong&expected_sha=wrong",headers=self.headers,content=self.pdf)
        self.assertEqual(r.status_code,409)
        self.request("POST",self.url+"/import-rubric?source_sha="+self.sha,json=self.key)
        self.assertEqual(self.state()["variants"][0]["model"],"Imported JSON")
        with patch.dict(os.environ,OPENROUTER_API_KEY=""):
            r=self.client.post(self.url+"/attempts",headers=self.headers,json={
                "stage":"identify","model":next(iter(MODELS)),"request_id":str(uuid4()),"revision":self.state()["revision"]})
            self.assertEqual(r.status_code,503)
        self.queue("rubric",next(iter(MODELS)))
        with patch("backend.lab_engine.call_openrouter",return_value={
            "choices":[{"message":{"content":"invalid json"}}],"usage":{"cost":0.02}}):
            self.worker.process_one()
        attempt=next(a for a in self.state()["attempts"] if a["status"]=="failed")
        self.assertEqual(attempt["usage"]["cost"],0.02)
        self.assertEqual(attempt["raw_output"],"invalid json")
