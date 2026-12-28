"""CLI failure handling: every operator mistake ends in a one-line explanation and a non-zero exit code, never a traceback, and never in a send."""
import json
import unittest

from adi import __main__ as CLI
from adi.notifications import Ledger
from adi.reports import ReportOptions, ReportError
from adi.tests.test_flow_and_cli import CliBase


class FileProblemTests(CliBase):
    def test_a_missing_env_file_is_a_config_error(self):
        code, out = self.run_cli(["--env-file", str(self.state / "missing.env"), "config"])
        self.assertEqual(code, CLI.EXIT_USAGE)
        self.assertIn("CONFIG: the env file cannot be read", out)
        self.assertIn("missing.env", out)

    def test_an_env_file_that_is_not_text_is_a_config_error(self):
        p = self.state / "bad.env"
        p.write_bytes(b"\xff\xfe\x00\x81")
        code, out = self.run_cli(["--env-file", str(p), "config"])
        self.assertEqual(code, CLI.EXIT_USAGE)
        self.assertNotIn("Traceback", out)

    def test_a_missing_workbook_names_the_file_not_a_traceback(self):
        from adi import demo
        result, _ = demo.excel_demo_result()
        p = self.state / "result.json"
        p.write_text(json.dumps(result), encoding="utf-8")
        code, out = self.run_cli(["preview", "excel", "--result", str(p), "--data-class", "synthetic", "--workbooks", str(self.state / "a.xlsx"), str(self.state / "b.xlsx")])
        self.assertEqual(code, CLI.EXIT_USAGE)
        self.assertIn("FILE: a.xlsx", out)
        self.assertNotIn(str(self.state), out)                        # the folder is not repeated, only the file name


class OptionTests(CliBase):
    def test_max_findings_is_bounded(self):
        for bad in ("-1", "-3", "51", "1000"):
            code, out = self.run_cli(["preview", "excel", "--demo", "--detail", "detailed", "--max-findings", bad])
            self.assertEqual(code, CLI.EXIT_USAGE, bad)
            self.assertIn("max_findings must be", out)
        code, out = self.run_cli(["preview", "excel", "--demo", "--detail", "detailed", "--max-findings", "0"])
        self.assertEqual(code, CLI.EXIT_OK)
        self.assertNotIn("XF-0001", out)

    def test_report_options_reject_bad_bounds_directly(self):
        for bad in (-1, 51, 2.5, True, None):
            with self.assertRaises(ReportError):
                ReportOptions(max_findings=bad)
        self.assertEqual(ReportOptions(max_findings=50).max_findings, 50)


class LedgerUnavailableTests(CliBase):
    def blocked_state(self):
        """A state folder that cannot be created: its parent is a regular file."""
        blocker = self.state / "not_a_folder"
        blocker.write_text("x", encoding="utf-8")
        return str(blocker / "state")

    def test_an_unusable_ledger_means_nothing_is_sent(self):
        digest = self.digest()
        code, out = self.run_cli(["smoke-test", "--approve", digest, "--send"], GLOBIQ_ADI_STATE_DIR=self.blocked_state())
        self.assertEqual(code, CLI.EXIT_REFUSED)
        self.assertIn("LEDGER_UNAVAILABLE", out)
        self.assertIn("nothing was sent", out)
        self.assertNotIn("message id", out)
        self.assertEqual(Ledger(self.state).all(), [])

    def test_a_ledger_that_stays_locked_means_nothing_is_sent(self):
        from unittest import mock
        digest = self.digest()
        with mock.patch.object(Ledger, "claim", side_effect=RuntimeError("the ledger is locked by another process")):
            code, out = self.run_cli(["smoke-test", "--approve", digest, "--send"])
        self.assertEqual(code, CLI.EXIT_REFUSED)
        self.assertIn("LEDGER_UNAVAILABLE", out)


if __name__ == "__main__":
    unittest.main()
