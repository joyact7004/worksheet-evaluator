"""Provision isolated test accounts and run the supplied worksheets through the live API."""

import argparse
import json
import mimetypes
from pathlib import Path
import secrets
from uuid import uuid4

import httpx

from api_batch_runner import BackendClient, run_api_batch, write_json
from backend.config import Settings
from backend.db import Database
from backend.security import hash_password, verify_password


ROOT = Path(__file__).resolve().parent
ACCOUNTS = ROOT / "backend-data" / "test-accounts.json"
CENTER = "alc-demo-center"
CLASSES = {"living-creatures-2": "alc-demo-class-6", "mixtures-and-pure-substances-1": "alc-demo-class-8"}


def provision():
    settings = Settings.from_environment()
    database = Database(settings.database_url, settings.database_schema)
    ACCOUNTS.parent.mkdir(parents=True, exist_ok=True)
    if ACCOUNTS.exists():
        accounts = json.loads(ACCOUNTS.read_text(encoding="utf-8"))
    else:
        accounts = {
            role: {"id": f"alc-demo-{role}", "email": f"{role}.test@alc.example",
                   "password": secrets.token_urlsafe(20)}
            for role in ("admin", "teacher", "student")
        }
        write_json(ACCOUNTS, accounts)
    with database.connect(write=True) as conn:
        conn.execute("INSERT INTO centers(id,name,timezone) VALUES(?,?,?) ON CONFLICT(id) DO NOTHING",
                     (CENTER, "ALC Demo Center", settings.center_timezone))
        for class_id in set(CLASSES.values()):
            name = "Class 6 Demo" if class_id.endswith("6") else "Class 8 Demo"
            conn.execute("INSERT INTO classes(id,center_id,name) VALUES(?,?,?) ON CONFLICT(id) DO NOTHING",
                         (class_id, CENTER, name))
        for role, account in accounts.items():
            existing = conn.execute("SELECT * FROM users WHERE id=?", (account["id"],)).fetchone()
            if existing is not None:
                if (existing["center_id"] != CENTER or existing["role"] != role.upper()
                        or existing["email"] != account["email"]
                        or not verify_password(account["password"], existing["password_hash"])):
                    raise RuntimeError("Existing account does not match the saved test credentials")
            else:
                conn.execute("INSERT INTO users(id,center_id,email,name,password_hash,role) VALUES(?,?,?,?,?,?)",
                             (account["id"], CENTER, account["email"], f"Demo {role.title()}",
                              hash_password(account["password"]), role.upper()))
            if role != "admin":
                for class_id in set(CLASSES.values()):
                    conn.execute("INSERT INTO class_memberships(class_id,user_id) VALUES(?,?) ON CONFLICT DO NOTHING",
                                 (class_id, account["id"]))
    print(f"Demo roles ready. Local credentials: {ACCOUNTS}", flush=True)
    return accounts


def upload_samples(student, output):
    samples = json.loads((ROOT / "sample_batch.json").read_text(encoding="utf-8"))["submissions"]
    state_file = output / "setup.json"
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {
        "submissions": {}, "idempotency_key": "alc-demo-" + uuid4().hex,
    }
    registry = {"worksheets": {}, "rotations": {}}
    available = {r["id"]: r for r in student.request("GET", "/student/submissions")}
    for sample in samples:
        name, wid = sample["submission_id"], sample["worksheet_id"]
        if name not in state["submissions"]:
            title = "Animal Life Cycles" if wid == "living-creatures-2" else "Mixtures and Pure Substances"
            body = {"class_id": CLASSES[wid], "worksheet_id": wid, "worksheet_title": title, "subject": "Science",
                    "pages": [{"content_type": mimetypes.guess_type(page)[0] or "image/jpeg"} for page in sample["pages"]]}
            response = student.request("POST", "/student/submissions", json=body)
            entry = {"submission_id": response["submission_id"], "submission_date": response["submission_date"]}
            state["submissions"][name] = entry
            write_json(state_file, state)
            pages = response["pages"]
        else:
            entry = state["submissions"][name]
            sid = entry["submission_id"]
            if available.get(sid, {}).get("status") == "UPLOADING":
                pages = student.request("POST", f"/student/submissions/{sid}/upload-urls")["pages"]
            else:
                pages = []
        sid = entry["submission_id"]
        for page, source in zip(pages, sample["pages"]):
            response = httpx.put(page["url"], headers=page["headers"], content=Path(source).read_bytes(), timeout=60)
            if response.status_code not in (200, 201, 409, 412):
                raise RuntimeError(f"Upload of {name} page {page['page_number']} returned HTTP {response.status_code}")
        student.request("POST", f"/student/submissions/{sid}/complete")
        registry["worksheets"][wid] = sample["key_pdf"]
        registry["rotations"][sid] = sample["rotate"]
        print(f"{name}: uploaded and finalized ({sid})", flush=True)
    write_json(output / "key-registry.json", registry)
    return state, registry


def run_demo(api, output, workers):
    output.mkdir(parents=True, exist_ok=True)
    accounts = provision()
    clients = {role: BackendClient(api, account["email"], account["password"]) for role, account in accounts.items()}
    try:
        student, admin, teacher = (clients[role] for role in ("student", "admin", "teacher"))
        state, registry = upload_samples(student, output)
        dates = {entry["submission_date"] for entry in state["submissions"].values()}
        if len(dates) != 1:
            raise RuntimeError("Demo uploads span more than one date; run separate date batches")
        date = dates.pop()
        preview = admin.request("GET", "/admin/batch-preview", params={"date": date})
        print(f"Backend pending preview: {preview['pending_count']} submissions; {preview['unique_worksheets']} worksheets", flush=True)
        batch = admin.request("POST", "/admin/batches", json={"date": date, "idempotency_key": state["idempotency_key"]})
        expected_ids = {entry["submission_id"] for entry in state["submissions"].values()}
        if {item["submission_id"] for item in batch["items"]} != expected_ids:
            raise RuntimeError("Backend test batch contains unexpected submissions")
        result = run_api_batch(admin, batch["batch"]["id"], registry, output / "batch", workers)
        if result["batch"]["status"] != "COMPLETED" or any(item["state"] != "EVALUATED" for item in result["items"]):
            raise RuntimeError("Demo batch did not evaluate every submission; resume the same demo after resolving the error")
        reports = []
        for item in result["items"]:
            sid, eid = item["submission_id"], item["evaluation_id"]
            report_path = f"/student/submissions/{sid}/report"
            review = teacher.request("GET", f"/teacher/evaluations/{eid}")
            blocked_before_approval = student.http.get(report_path).status_code == 404
            if review["approval_status"] == "PENDING_REVIEW":
                if not blocked_before_approval:
                    raise RuntimeError("Student report is visible before teacher approval")
                if not reports:
                    teacher.request("PUT", f"/teacher/evaluations/{eid}/override", json={
                        "revision": review["revision"], "final_score": review["final_score"],
                        "final_remarks": review["final_remarks"] + " [Demo teacher reviewed this result.]",
                        "reason": "Exercise the teacher audit workflow using a test account.",
                    })
                    review = teacher.request("GET", f"/teacher/evaluations/{eid}")
                teacher.request("POST", f"/teacher/evaluations/{eid}/approve",
                                json={"revision": review["revision"], "review_confirmed": True})
            report = student.request("GET", report_path)
            final_review = teacher.request("GET", f"/teacher/evaluations/{eid}")
            if final_review["ai_score"] != review["ai_score"] or final_review["ai_raw_json"] != review["ai_raw_json"]:
                raise RuntimeError("AI audit fields changed during teacher review")
            reports.append({"submission_id": sid, "evaluation_id": eid, "worksheet_id": item["worksheet_id"],
                            "score": report["final_score"], "max_score": report["max_score"],
                            "approval_status": final_review["approval_status"], "blocked_before_approval": blocked_before_approval,
                            "review_required": bool(final_review["ai_needs_review"]),
                            "audit_actions": [event["action"] for event in final_review["overrides"]]})
            print(f"{sid}: teacher approved, student report available ({report['final_score']}/{report['max_score']})", flush=True)
        write_json(output / "demo-report.json", {"batch_id": result["batch"]["id"], "reports": reports})
        print(f"Complete flow verified. Report: {output / 'demo-report.json'}", flush=True)
    finally:
        for client in clients.values():
            client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path, default=ROOT / "output" / "live-backend-demo")
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    run_demo(args.api, args.output.resolve(), args.workers)


if __name__ == "__main__":
    main()
