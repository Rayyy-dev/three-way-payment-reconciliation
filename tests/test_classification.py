import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from reconcile.classification import (
    CATEGORIES, AdjustmentCase, ModelClassifier, RuleClassifier, evaluate, load_cases, parse_answer)

ROOT = Path(__file__).parent.parent
LABELS = ROOT / "data/labels/adjustments.jsonl"


class ClassificationTest(unittest.TestCase):
    def test_remark_code_overrides_general_reason(self):
        rules = RuleClassifier()
        self.assertEqual(rules.classify(AdjustmentCase("CO", "16")).category, "missing_information")
        self.assertEqual(rules.classify(AdjustmentCase("CO", "16", ("M60",))).category, "supporting_documents")
        self.assertEqual(rules.classify(AdjustmentCase("CO", "45", ("N706",))).category, "no_action")
        self.assertEqual(rules.classify(AdjustmentCase("CO", "999")).category, "manual_review")

    def test_invalid_answers_go_to_manual_review(self):
        for text in ("approved", "[]", "{}", '{"category": "paid", "justification": "x"}',
                     '{"category": "coverage", "justification": "x", "approved": true}',
                     '{"category": ["coverage"], "justification": "x"}'):
            with self.subTest(text=text):
                answer = parse_answer(text)
                self.assertEqual((answer.category, answer.valid), ("manual_review", False))

    def test_labels_are_consistent(self):
        for split in ("development", "test"):
            cases = load_cases(LABELS, split)
            self.assertEqual(len({case["id"] for case in cases}), len(cases))
            self.assertLessEqual({case["label"] for case in cases}, set(CATEGORIES))

    def test_macro_f1(self):
        base = {"kind": "typical", "remarks": [], "note": "", "group": "CO"}
        cases = [{**base, "id": "1", "reason": "29", "label": "timely_filing"},
                 {**base, "id": "2", "reason": "29", "label": "coverage"}]
        report = evaluate(RuleClassifier(), cases)
        self.assertEqual((report["accuracy"], report["macro_f1"]), (0.5, 0.3333))

    def ask_model(self, reply, refusals=()):
        """Send one case to a local stand-in service and return its request and the result.

        The service first answers with each status in `refusals`.
        """
        received, statuses = {}, iter([*refusals, 200])

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                received.update(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                body = reply if isinstance(reply, bytes) else json.dumps(reply).encode()
                self.send_response(next(statuses))
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        model = ModelClassifier(ROOT / "prompts/v2.md", f"http://127.0.0.1:{server.server_port}", "key", "test")
        return received, model.classify(AdjustmentCase("CO", "197"))

    def test_model_request_and_reply(self):
        content = json.dumps({"category": "authorization", "justification": "absent"})
        received, answer = self.ask_model({"choices": [{"message": {"content": content}}]})
        self.assertEqual(answer.category, "authorization")
        self.assertEqual(json.loads(received["messages"][1]["content"]),
                         {"group_code": "CO", "reason_code": "197", "remark_codes": [], "remark_text": ""})

    def test_waits_when_the_rate_limit_is_reached(self):
        reply = {"choices": [{"message": {"content": '{"category": "coverage", "justification": "x"}'}}]}
        with patch("reconcile.classification.time.sleep") as sleep:
            self.assertEqual(self.ask_model(reply, refusals=(429, 503))[1].category, "coverage")
            self.assertEqual(sleep.call_count, 2)
            with self.assertRaises(HTTPError):
                self.ask_model(reply, refusals=(401,))
            with self.assertRaises(HTTPError):
                self.ask_model(reply, refusals=(429,) * 4)

    def test_malformed_reply_goes_to_manual_review(self):
        for reply in ({"error": "busy"}, {"choices": []}, {"choices": [{"message": {"content": None}}]}, b"<html>"):
            with self.subTest(reply=reply):
                self.assertEqual(self.ask_model(reply)[1].category, "manual_review")


if __name__ == "__main__":
    unittest.main()
