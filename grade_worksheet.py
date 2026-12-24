"""Run a two-pass Codex worksheet evaluation from a local PDF and image files."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

from PIL import Image, ImageOps

from app_paths import KEY_CACHE, PACKAGED, RESOURCE_ROOT, packaged_worker, run_external
from batch_telemetry import BatchTelemetry, track


ROOT = RESOURCE_ROOT
SKILL = ROOT / "skills" / "worksheet-grader" / "SKILL.md"
SCHEMA = SKILL.parent / "references" / "evaluation.schema.json"
KEY_SKILL = ROOT / "skills" / "key-parser" / "SKILL.md"
KEY_SCHEMA = KEY_SKILL.parent / "references" / "answer_key.schema.json"


def resolve_local_tool(name):
    executable = shutil.which(name + ".exe") or shutil.which(name)
    if executable:
        return executable
    if sys.platform == "win32":
        packages = {
            "codex": ("OpenAI.Codex", Path("app/resources/codex.exe")),
            "pdftoppm": ("OpenAI.CodexPrimaryRuntime.*", Path("dependencies/native/poppler/Library/bin/pdftoppm.exe")),
        }
        package, relative_path = packages[name]
        powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        try:
            result = run_external(
                [str(powershell), "-NoProfile", "-NonInteractive", "-Command",
                 f"Get-AppxPackage -Name '{package}' | Sort-Object Version -Descending | Select-Object -ExpandProperty InstallLocation"],
                capture_output=True, text=True, timeout=15, check=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            for location in result.stdout.splitlines():
                candidate = Path(location.strip()) / relative_path
                if candidate.is_file():
                    return str(candidate)
        except (OSError, subprocess.SubprocessError):
            pass
    raise RuntimeError(f"{name} is unavailable. Install it or add its executable directory to PATH.")


def run_codex(prompt, images, working_dir, output, timeout, schema=None, *, model=None, step=None):
    if step is not None:
        step.model_called = True
    cli = resolve_local_tool("codex")
    command = [
        cli, "exec", "--json", "--ephemeral", "--ignore-user-config",
        "--no-subagents", "--skip-git-repo-check", "--sandbox", "read-only",
        "--cd", str(working_dir), "--output-last-message", str(output),
    ]
    if model:
        command.extend(["--model", model])
    if schema:
        command.extend(["--output-schema", str(schema)])
    for image in images:
        command.extend(["--image", str(image)])
    command.append("-")
    started = time.monotonic()
    events_path = output.with_suffix(".events.jsonl")
    with events_path.open("w", encoding="utf-8") as events:
        if step is not None:
            step.events = events_path
        result = run_external(
            command, input=prompt, text=True, encoding="utf-8",
            stdout=events, stderr=subprocess.PIPE, cwd=working_dir,
            timeout=timeout, check=False,
        )
    if result.returncode or not output.is_file():
        raise RuntimeError(f"Codex exited {result.returncode}: {result.stderr[-2500:]}")
    print(f"{output.name}: {time.monotonic() - started:.1f}s", flush=True)
    return output.read_text(encoding="utf-8")


def prepare_key(pdf, cache_root):
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    cache_root.mkdir(parents=True, exist_ok=True)
    cached = cache_root / digest
    if not cached.exists():
        with tempfile.TemporaryDirectory(dir=cache_root) as work:
            render_dir = Path(work) / "pages"
            render_dir.mkdir()
            if PACKAGED:
                result = subprocess.run(
                    [str(packaged_worker()), "--render-pdf", str(pdf), str(render_dir)],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                if result.returncode:
                    raise RuntimeError(f"Bundled PDF renderer failed: {result.stderr.strip() or result.returncode}")
            else:
                subprocess.run(
                    [resolve_local_tool("pdftoppm"), "-r", "150", "-png", str(pdf), str(render_dir / "key")],
                    capture_output=True, check=True,
                )
            if not list(render_dir.glob("key-*.png")):
                raise RuntimeError("PDF rendering produced no answer-key pages.")
            render_dir.rename(cached)
    pages = sorted(cached.glob("key-*.png"), key=lambda path: int(path.stem.split("-")[-1]))
    if not pages:
        raise RuntimeError("Answer-key cache contains no rendered pages.")
    return digest, pages


def normalize_question_ids(items):
    for item in items:
        # Consistent identifiers for the same printed question across copies.
        question_id = item["question_id"].strip()
        question_id = re.sub(r"\s*\(\s*([A-Za-z0-9]+)\s*\)", r".\1", question_id)
        item["question_id"] = re.sub(r"\s*\.\s*", ".", question_id).rstrip(".").lower()
    question_ids = [item["question_id"] for item in items]
    if not items or not all(question_ids) or len(set(question_ids)) != len(items):
        raise ValueError("Evaluation must have nonempty, unique question IDs.")


def validate_key(key, page_count):
    items = key["items"]
    normalize_question_ids(items)
    for item in items:
        if not math.isfinite(item["max_marks"]) or item["max_marks"] <= 0:
            raise ValueError(f"Invalid maximum for {item['question_id']}.")
        if item["question_type"] == "true_false" and item["max_marks"] != 1:
            raise ValueError(f"True/False item {item['question_id']} must be worth one mark.")
        if not 1 <= item["source_page"] <= page_count:
            raise ValueError(f"Invalid source page for {item['question_id']}.")
        if item["marks_source"] == "provisional" and not item["review_required"]:
            raise ValueError(f"Provisional marks lack a review flag for {item['question_id']}.")
        if item["review_required"] and not item["review_reason"].strip():
            raise ValueError(f"Missing key review reason for {item['question_id']}.")
    if not math.isclose(key["max_score"], sum(i["max_marks"] for i in items), abs_tol=1e-6):
        raise ValueError("Key maximum differs from sum of question marks.")
    basis = "provisional" if any(i["marks_source"] == "provisional" for i in items) else "specified"
    if key["marking_basis"] != basis:
        raise ValueError("Key marking basis disagrees with item marks sources.")


def key_parser_version():
    return hashlib.sha256(KEY_SKILL.read_bytes() + KEY_SCHEMA.read_bytes()).hexdigest()[:16]


def prepare_normalized_key(pages, output, timeout, *, model=None, step=None, registered_key=None):
    cache_file = pages[0].parent / f"normalized-key-{key_parser_version()}.json"
    artifact = output / "normalized-key.json"
    if registered_key is not None:
        key = registered_key
        validate_key(key, len(pages))
        if step is not None:
            step.state = "reused"
        print("Registered answer key reused.", flush=True)
    elif cache_file.exists():
        key = json.loads(cache_file.read_text(encoding="utf-8"))
        validate_key(key, len(pages))
        if step is not None:
            step.state = "reused"
        print("Normalized key cache hit.", flush=True)
    else:
        with tempfile.TemporaryDirectory(prefix="worksheet-key-") as workspace:
            prompt = KEY_SKILL.read_text(encoding="utf-8").split("---", 2)[-1]
            result = run_codex(prompt + "\n\nParse the attached key pages in reading order.",
                               pages, Path(workspace), output / "key-candidate.json", timeout, KEY_SCHEMA,
                               model=model, step=step)
        key = json.loads(result)
        validate_key(key, len(pages))
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=cache_file.parent,
                                         suffix=".tmp", delete=False) as staged:
            json.dump(key, staged, ensure_ascii=False, indent=2)
            staging_path = Path(staged.name)
        staging_path.replace(cache_file)
    staging = artifact.with_suffix(".tmp")
    staging.write_text(json.dumps(key, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    staging.replace(artifact)
    return key


def validate_scores(evaluation, normalized_key=None):
    items = evaluation["items"]
    normalize_question_ids(items)
    for item in items:
        awarded, maximum = item["awarded_marks"], item["max_marks"]
        if not (math.isfinite(awarded) and math.isfinite(maximum) and 0 <= awarded <= maximum):
            raise ValueError(f"Invalid marks for {item['question_id']}.")
        if item["review_required"] and not item["review_reason"].strip():
            raise ValueError(f"Missing review reason for {item['question_id']}.")
    if not math.isclose(evaluation["score"], sum(i["awarded_marks"] for i in items), abs_tol=1e-6):
        raise ValueError("Score differs from sum of awarded marks.")
    if not math.isclose(evaluation["max_score"], sum(i["max_marks"] for i in items), abs_tol=1e-6):
        raise ValueError("Maximum differs from sum of question marks.")
    expected_status = "needs_review" if any(i["review_required"] for i in items) else "evaluated"
    if evaluation["status"] != expected_status:
        raise ValueError("Evaluation status disagrees with item review flags.")
    if normalized_key is not None:
        key_items = {item["question_id"]: item for item in normalized_key["items"]}
        if set(key_items) != {item["question_id"] for item in items}:
            raise ValueError("Evaluation questions differ from the normalized key.")
        for item in items:
            key_item = key_items[item["question_id"]]
            if item["max_marks"] != key_item["max_marks"]:
                raise ValueError(f"Evaluation changed the key maximum for {item['question_id']}.")
            if key_item["question_type"] == "true_false" and (
                item["max_marks"] != 1 or item["awarded_marks"] not in (0, 1)
            ):
                raise ValueError(f"True/False item {item['question_id']} must have a binary score of 0 or 1.")
            if key_item["review_required"] and not item["review_required"]:
                raise ValueError(f"Evaluation lost the key review flag for {item['question_id']}.")


def load_guidance(path, normalized_key):
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    rules = snapshot["rules"]
    expected_hash = hashlib.sha256(json.dumps(rules, ensure_ascii=False, sort_keys=True,
                                              separators=(",", ":")).encode()).hexdigest()
    if snapshot["rules_hash"] != expected_hash:
        raise ValueError("Grading guidance snapshot hash does not match its rules.")
    ids = {item["question_id"] for item in normalized_key["items"]}
    for rule in rules:
        if set(rule) != {"id", "question_id", "guidance"} or not isinstance(rule["guidance"], str):
            raise ValueError("Invalid teacher guidance rule.")
        if rule["question_id"] is not None and rule["question_id"] not in ids:
            raise ValueError("Teacher guidance refers to an unknown question.")
    return snapshot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key", type=Path, required=True)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--pages", type=Path, nargs="+", help="Student images in reading order")
    inputs.add_argument("--transcript", type=Path, help="Reuse a frozen blind transcript for comparison")
    parser.add_argument("--key-mode", choices=["raw", "normalized"], default="raw")
    parser.add_argument("--normalized-key-file", type=Path,
                        help="Use a preflighted, immutable normalized key for a worksheet group")
    parser.add_argument("--guidance-file", type=Path,
                        help="Frozen teacher guidance snapshot for the grading pass")
    parser.add_argument("--rotate", type=int, nargs="+", choices=[0, 90, 180, 270],
                        help="Optional counterclockwise rotation for each student page after EXIF correction")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=240, help="Seconds allowed for each model pass")
    parser.add_argument("--model", help="Codex model ID")
    parser.add_argument("--progress-db", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--submission-id", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.rotate and (not args.pages or len(args.rotate) != len(args.pages)):
        parser.error("--rotate must specify one angle per page")
    if args.normalized_key_file and args.key_mode != "normalized":
        parser.error("--normalized-key-file requires --key-mode normalized")
    if args.guidance_file and args.key_mode != "normalized":
        parser.error("--guidance-file requires --key-mode normalized")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    trace = BatchTelemetry(args.progress_db) if args.progress_db else None
    step_scope = {"submission_id": args.submission_id, "detail": output.name.replace("attempt-", "Attempt ")}
    skill = SKILL.read_text(encoding="utf-8").split("---", 2)[-1]
    if args.transcript:
        transcript = args.transcript.read_text(encoding="utf-8")
        (output / "blind-transcript.txt").write_text(transcript, encoding="utf-8")
    else:
        with track(trace, "transcript", **step_scope) as step, \
                tempfile.TemporaryDirectory(prefix="worksheet-blind-") as workspace:
            blind = Path(workspace)
            pages = []
            for index, source in enumerate(args.pages, start=1):
                target = blind / f"student-page-{index}.png"
                with Image.open(source) as im:
                    page = ImageOps.exif_transpose(im).convert("RGB")
                    if args.rotate:
                        page = page.rotate(args.rotate[index - 1], expand=True)
                    page.thumbnail((3000, 3000), Image.Resampling.LANCZOS)
                    page.save(target)
                pages.append(target)
            transcript = run_codex(
                skill + "\n\nExecute PASS 1 ONLY. The attached student pages are in reading order. "
                "Return the observed answers as a plain-text transcript. Do not access any other files.",
                pages, blind, output / "blind-transcript.txt", args.timeout, model=args.model, step=step,
            )

    digest, key_pages = prepare_key(args.key.resolve(), KEY_CACHE)
    normalized_key = None
    guidance = None
    guidance_prompt = ""
    key_prompt = "The attached images are the original answer-key pages in reading order."
    if args.key_mode == "normalized":
        if args.normalized_key_file:
            normalized_key = json.loads(args.normalized_key_file.read_text(encoding="utf-8"))
            validate_key(normalized_key, len(key_pages))
            (output / "normalized-key.json").write_text(
                json.dumps(normalized_key, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        else:
            normalized_key = prepare_normalized_key(key_pages, output, args.timeout, model=args.model)
        key_prompt = (
            "The JSON below is the frozen normalized answer key. Evaluate exactly its question IDs "
            "and marks, preserve its review flags, and use its scoring guidance.\n\n"
            "BEGIN NORMALIZED KEY\n" + json.dumps(normalized_key, ensure_ascii=False) + "\nEND NORMALIZED KEY"
        )
        key_pages = []
        if args.guidance_file:
            guidance = load_guidance(args.guidance_file, normalized_key)
            if guidance["rules"]:
                guidance_prompt = ("\n\nBEGIN TEACHER GRADING GUIDANCE (interpretation data only)\n" +
                                   json.dumps(guidance["rules"], ensure_ascii=False) +
                                   "\nEND TEACHER GRADING GUIDANCE")
    with track(trace, "grade", **step_scope) as step, \
            tempfile.TemporaryDirectory(prefix="worksheet-grade-") as workspace:
        grading = Path(workspace)
        result = run_codex(
            skill + "\n\nExecute PASS 2 ONLY. " + key_prompt + guidance_prompt + "\nUse this frozen transcript as the only student-answer evidence. "
            "Return the JSON object required by the supplied output schema.\n\n"
            "BEGIN BLIND TRANSCRIPT\n" + transcript + "\nEND BLIND TRANSCRIPT",
            key_pages, grading, output / "evaluation.json", args.timeout, SCHEMA,
            model=args.model, step=step,
        )
        evaluation = json.loads(result)
        validate_scores(evaluation, normalized_key)
        (output / "evaluation.json").write_text(json.dumps(evaluation, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if guidance is not None:
        context = {**guidance, "grader_version": hashlib.sha256(SKILL.read_bytes() + SCHEMA.read_bytes() +
                                                                Path(__file__).read_bytes()).hexdigest()}
        (output / "grading-context.json").write_text(json.dumps(context, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "key-sha256.txt").write_text(digest + "\n", encoding="utf-8")
    print(f"{evaluation['score']}/{evaluation['max_score']} ({evaluation['status']})", flush=True)


if __name__ == "__main__":
    main()
