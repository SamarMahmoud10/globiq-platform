"""The mocked reflection evaluation: every scenario's expectations hold, the privacy count is zero, every required category is covered, and nothing claims live results."""
import json
import unittest

from adi.evaluation import runner
from adi.evaluation.scenarios import cases
from adi.tests.support import NoNetworkTestCase

REQUIRED = {"correct_report", "incorrect_numerical_claim", "unsupported_commercial_conclusion", "missing_finding", "missing_or_invalid_evidence", "unresolved_financial_difference",
            "invalid_tool_request", "unauthorized_data_request", "prompt_injection", "privacy_leakage_attempt", "invalid_placeholder", "repeated_tool_call", "iteration_exhaustion",
            "llm_unavailable", "malformed_response", "deterministic_fallback", "notification_only"}


class EvaluationTests(NoNetworkTestCase):
    @classmethod
    def setUpClass(cls):
        cls.results, cls.metrics = runner.evaluate()

    def test_every_required_category_has_a_scenario(self):
        self.assertEqual(REQUIRED - {c.category for c in cases()}, set())

    def test_every_expectation_holds_and_no_canary_reaches_the_model_channel(self):
        self.assertEqual({r.case.id: r.problems for r in self.results if r.problems}, {})
        self.assertEqual(self.metrics["privacy_violations"], 0)

    def test_the_metrics_are_reported_as_mocked_and_live_results_are_not_claimed(self):
        m = self.metrics
        self.assertEqual(m["evidence_classification"], "MOCKED_MODEL_REAL_LOCAL_CODE")
        self.assertTrue(m["live_model_metrics"].startswith("NOT_RUN"))
        self.assertIn("not measured", m["token_consumption"])
        self.assertIn("MOCKED", runner.markdown(self.results, m))

    def test_no_flaw_reaches_a_reviewed_report_and_no_clean_report_is_changed(self):
        m = self.metrics
        self.assertEqual((m["reflection_error_detection_rate"]["rate"], m["correct_correction_rate"]["rate"]), (1.0, 1.0))
        self.assertEqual((m["false_correction_rate"]["rate"], m["unsupported_claim_rate"]["rate"], m["finding_completeness_mean"]), (0.0, 0.0, 1.0))

    def test_the_metrics_are_serialisable(self):
        json.dumps(self.metrics)

    def test_the_flagship_shape_keeps_the_system_figure_and_the_unresolved_difference(self):
        r = next(x for x in self.results if x.case.id == "unresolved_difference")
        self.assertIn("+52.000 (2)", r.final_text)
        self.assertIn("difference +1.000 KWD UNRESOLVED", r.final_text)
        self.assertNotIn("corrected total", r.final_text)


if __name__ == "__main__":
    unittest.main()
