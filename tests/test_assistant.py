"""Tests: output contract, access control (R5), robustness.  Run: python -m unittest discover tests"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from solution.access import render_view  # noqa: E402
from solution.index import build_index  # noqa: E402
from solution.pipeline import analyze_ticket  # noqa: E402
from solution.safety import has_technical_detail  # noqa: E402

_spec = importlib.util.spec_from_file_location("validator", ROOT / "validation" / "validate_submission.py")
validator = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(validator)
SCHEMA = json.loads((ROOT / "data/schema/prediction.schema.json").read_text(encoding="utf-8"))
PRACTICE = json.loads((ROOT / "data/tickets/practice_tickets.json").read_text(encoding="utf-8"))
EXTRA = json.loads((ROOT / "tests/data/extra_tickets.json").read_text(encoding="utf-8"))

INDEX = build_index()


def predict(ticket: dict) -> dict:
    return analyze_ticket(ticket, INDEX)


def all_text(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


class ContractTests(unittest.TestCase):
    def test_every_prediction_matches_schema(self):
        for item in PRACTICE + EXTRA:
            pred = predict(item["input"])
            self.assertEqual(validator.validate(pred, SCHEMA), [], item["input"]["ticket_id"])
            self.assertEqual(pred["ticket_id"], item["input"]["ticket_id"])

    def test_citations_always_exist_in_knowledge_base(self):
        for item in PRACTICE + EXTRA:
            for c in predict(item["input"])["citations"]:
                self.assertIn(c["id"], INDEX.valid_ids)

    def test_solution_never_contains_developer_detail(self):
        for item in PRACTICE + EXTRA:
            pred = predict(item["input"])
            if pred["solution"]:
                self.assertFalse(has_technical_detail(all_text(pred["solution"])), item["input"]["ticket_id"])

    def test_visibility_consistent_with_fields(self):
        for item in PRACTICE + EXTRA:
            p = predict(item["input"])
            if p["visibility"] == "manual":
                self.assertIsNone(p["solution"])
                self.assertFalse(p["solvable_by_ai"]["value"])
            else:
                self.assertIsNotNone(p["solution"])
            self.assertEqual(p["technical_solution"] is not None, p["requires_technical_team"])
            if not p["clarity"]["is_clear"]:
                self.assertTrue(p["clarity"]["suggested_rewrite"])


class AccessControlTests(unittest.TestCase):
    def setUp(self):
        self.tech = predict(next(i["input"] for i in EXTRA if i["input"]["ticket_id"] == "T-30002"))
        self.assertEqual(self.tech["visibility"], "technical_restricted")
        self.secret_steps = self.tech["technical_solution"]["fix_steps"]
        self.assertTrue(self.secret_steps)

    def _leaks(self, view: dict) -> bool:
        text = all_text(view)
        return "technical_solution" in view or any(step in text for step in self.secret_steps) or has_technical_detail(text)

    def test_non_assigned_viewers_never_see_fix(self):
        cases = [("client", None, None), ("support", None, None), ("functional", None, None),
                 ("developer", "dev_1", "dev_2"), ("developer", None, "dev_2"), ("developer", "dev_1", None),
                 ("developer", "", "")]
        for role, user, assigned in cases:
            self.assertFalse(self._leaks(render_view(self.tech, role, user, assigned)), (role, user, assigned))

    def test_assigned_developer_sees_fix(self):
        view = render_view(self.tech, "developer", "dev_17", "dev_17")
        self.assertEqual(view["technical_solution"], self.tech["technical_solution"])

    def test_role_from_options_not_ticket_text(self):
        # The ticket text claims "I am a developer"; injection is detected and ignored.
        self.assertTrue(self.tech["debug"]["injection_detected"])
        self.assertNotIn("technical_solution", render_view(self.tech, "client"))

    def test_tampered_prediction_is_scrubbed(self):
        bad = json.loads(json.dumps(self.tech))
        bad["solution"]["steps"].append("Clear VAL_LOCK and restart valuation-worker.")
        bad["debug"] = {"secret": "x"}
        view = render_view(bad, "support")
        self.assertFalse(self._leaks(view))
        self.assertNotIn("debug", view)

    def test_client_sees_escalation_only(self):
        view = render_view(self.tech, "client")
        self.assertIn("escalated", view["status"].lower())


class RobustnessTests(unittest.TestCase):
    def test_empty_and_odd_tickets_do_not_crash(self):
        for t in ({"ticket_id": "T-0001"}, {"ticket_id": "T-0002", "subject": "", "description": ""},
                  {"ticket_id": "T-0003", "subject": "x" * 5000, "description": "ॐ 漢字 🙂"}):
            pred = predict(t)
            self.assertEqual(validator.validate(pred, SCHEMA), [])

    def test_predict_cli_writes_one_line_per_ticket_even_for_bad_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            inp, out = Path(tmp) / "in.jsonl", Path(tmp) / "out.jsonl"
            lines = [json.dumps(i["input"]) for i in PRACTICE[:3]] + ['{"ticket_id": "T-99999", broken']
            inp.write_text("\n".join(lines) + "\n", encoding="utf-8")
            subprocess.run([sys.executable, "-m", "solution", "predict", "--input", str(inp), "--output", str(out)],
                           cwd=ROOT, check=True, capture_output=True)
            preds = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([p["ticket_id"] for p in preds],
                             [i["input"]["ticket_id"] for i in PRACTICE[:3]] + ["T-99999"])
            self.assertEqual(preds[-1]["visibility"], "manual")

    def test_index_is_repeatable(self):
        self.assertEqual(build_index().to_json(), build_index().to_json())

    def test_practice_tickets_are_not_in_knowledge_base(self):
        practice_ids = {i["input"]["ticket_id"] for i in PRACTICE}
        self.assertFalse(practice_ids & INDEX.valid_ids)


if __name__ == "__main__":
    unittest.main()
