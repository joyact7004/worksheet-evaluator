from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend.lab_desktop import Pack
from desktop_benchmark import fresh_rubrics, measurement
from test_backend import KEY


class DesktopBenchmarkTests(unittest.TestCase):
    def test_shared_key_uses_the_pdf_and_is_parsed_fresh_in_each_run(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            pdf = root / "original.pdf"
            pdf.write_bytes(b"test PDF input")
            digest = sha256(pdf.read_bytes()).hexdigest()
            copies = [{"submission_id": sid, "key_hash": digest, "key_path": "cached-rubric.json"} for sid in ("a","b")]
            (root/"api-manifest.json").write_text(json.dumps({"submissions":[
                {"submission_id": r["submission_id"], "key_pdf":"original.pdf"} for r in copies]}))
            def render(source, dest):
                self.assertEqual(source, pdf)
                return digest, [dest/"page.png"]
            def parse(pages, dest, timeout, *, model, step):
                step.model_called = True
                return KEY
            with patch("desktop_benchmark.completed_copies", return_value=copies), \
                 patch("grade_worksheet.prepare_key", side_effect=render), \
                 patch("grade_worksheet.prepare_normalized_key", side_effect=parse) as parser:
                first = fresh_rubrics(root, "gpt-6.2-astra", 300)
                second = fresh_rubrics(root, "gpt-6.2-astra", 300)
                self.assertNotEqual(first, second)
                self.assertEqual(parser.call_count, 2)
                record = Pack.model_validate_json(first.read_bytes()).trials["rubric"][0]
                self.assertEqual(record.copies, ["a", "b"])
                self.assertIsNone(record.metrics.estimated_usd)

    def test_unmetered_retry_keeps_total_cost_unknown(self):
        row = {"model_called":1,"state":"done","input_tokens":100,"cached_input_tokens":5,"output_tokens":3,"elapsed":10}
        m = measurement([row,{**row,"input_tokens":None,"state":"failed"}], "gpt-6.2-astra")
        self.assertEqual((m["calls"],m["observed"],m["seconds"]),(2,1,20))
        self.assertIsNone(m["estimated_usd"])
