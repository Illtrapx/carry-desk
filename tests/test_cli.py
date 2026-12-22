import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from carrydesk import cli, sample


class CLITests(unittest.TestCase):
    def run_cli(self, argv):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch("sys.argv", argv), redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                cli.main()
                code = 0
            except SystemExit as exc:
                code = exc.code
        return code, stdout.getvalue(), stderr.getvalue()

    def test_demo_scan_and_farm_use_the_three_live_venues(self):
        code, stdout, stderr = self.run_cli(["carrydesk", "scan", "--demo", "--top", "5"])
        self.assertEqual(code, 0)
        self.assertIn("DEMO: synthetic data", stderr)
        self.assertNotIn("okx", stdout)
        self.assertIn("PEPE", stdout)
        code, stdout, stderr = self.run_cli(["carrydesk", "farm", "--demo"])
        self.assertEqual(code, 0)
        self.assertIn("$/1M vol", stdout)

    def test_invalid_hold_and_top_are_rejected(self):
        for argv in (["carrydesk", "scan", "--demo", "--hold", "0"],
                     ["carrydesk", "scan", "--demo", "--hold", "nan"],
                     ["carrydesk", "farm", "--demo", "--top", "0"]):
            with self.subTest(argv=argv):
                code, _, stderr = self.run_cli(argv)
                self.assertNotEqual(code, 0)
                self.assertTrue(stderr)

    def test_missing_key_errors_are_clean(self):
        with patch.dict("os.environ", {}, clear=False):
            env = dict(**{k: v for k, v in __import__("os").environ.items() if k != "CMC_PRO_API_KEY"})
        with patch.dict("os.environ", env, clear=True):
            for argv in (["carrydesk", "farm"], ["carrydesk", "probe"], ["carrydesk", "calibrate"]):
                with self.subTest(argv=argv):
                    code, _, stderr = self.run_cli(argv)
                    self.assertEqual(code, 1)
                    self.assertIn("CMC_PRO_API_KEY", stderr)
                    self.assertNotIn("Traceback", stderr)

    def test_history_without_a_database(self):
        with patch("carrydesk.cli.store.read_persistence", return_value={}):
            code, stdout, _ = self.run_cli(["carrydesk", "history"])
        self.assertEqual(code, 0)
        self.assertIn("No collector streaks yet", stdout)

    def test_watch_demo_once_prints_labelled_dry_run(self):
        code, stdout, stderr = self.run_cli(
            ["carrydesk", "watch", "--demo", "--once", "--min-persist", "1",
             "--alert-net", "0", "--min-capacity", "0"]
        )
        self.assertEqual(code, 0)
        self.assertIn("DEMO: synthetic data", stdout)
        self.assertIn("[dry-run]", stdout)
        self.assertNotIn("okx", stdout)

    def test_sample_fixture_is_labelled_and_limited_to_default_venues(self):
        perps, fees = sample.build()
        self.assertEqual({perp.exchange for perp in perps}, {"binance", "bybit", "hyperliquid"})
        self.assertEqual(set(fees), {"binance", "bybit", "hyperliquid"})
        self.assertTrue(any(perp.coin == "SOL" and perp.oi_usd < 1_000_000 for perp in perps))
