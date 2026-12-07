import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from carrydesk import cli, sample, store


class ScanHistoryTests(unittest.TestCase):
    def test_only_json_live_scan_records(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "history.db"
            output = Path(directory) / "export.json"
            collector = store.History(db, snapshots=None)
            with patch("carrydesk.cli.load", return_value=sample.build()), \
                    patch("carrydesk.store.History", return_value=collector), \
                    redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                for flags in ([], ["--demo", "--json", str(output)]):
                    with patch("sys.argv", ["carrydesk", "scan", *flags]):
                        cli.main()
                    self.assertFalse(db.exists())
                with patch("sys.argv", ["carrydesk", "scan", "--json", str(output)]):
                    cli.main()
            with store.History(db, read_only=True) as history:
                self.assertEqual(history.db.execute("SELECT count(*) FROM snapshots").fetchone()[0], 1)

    def test_empty_scan_leaves_no_file_or_history(self):
        self.assert_rejected(lambda *args: ([], {}), "No eligible")

    def test_default_interval_error_rejects_even_a_nonempty_partial_scan(self):
        def partial(demo, exchanges, pairs, report):
            report.venue_error("bybit", "interval lookup failed", TimeoutError("test timeout"))
            return sample.build()

        self.assert_rejected(partial, "bybit interval lookup failed: TimeoutError: test timeout")

    def assert_rejected(self, load, expected):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "export.json"
            stderr = io.StringIO()
            argv = ["carrydesk", "scan", "--top", "200", "--json", str(output)]
            with patch("sys.argv", argv), patch("carrydesk.cli.load", side_effect=load), \
                    patch("carrydesk.store.History") as history, redirect_stderr(stderr), self.assertRaises(SystemExit):
                cli.main()
            self.assertFalse(output.exists())
            history.assert_not_called()
            self.assertIn(expected, stderr.getvalue())
