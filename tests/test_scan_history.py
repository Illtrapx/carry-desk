import io
import tempfile
import unittest
from contextlib import redirect_stdout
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
                    patch("carrydesk.store.History", return_value=collector), redirect_stdout(io.StringIO()):
                for flags in ([], ["--demo", "--json", str(output)]):
                    with patch("sys.argv", ["carrydesk", "scan", *flags]):
                        cli.main()
                    self.assertFalse(db.exists())
                with patch("sys.argv", ["carrydesk", "scan", "--json", str(output)]):
                    cli.main()
            with store.History(db, read_only=True) as history:
                self.assertEqual(history.db.execute("SELECT count(*) FROM snapshots").fetchone()[0], 1)
