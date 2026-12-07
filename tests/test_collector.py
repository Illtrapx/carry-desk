import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class CollectorTests(unittest.TestCase):
    def test_failed_poll_is_skipped_next_poll_saves_and_sigterm_is_clean(self):
        script = """
import sys
from carrydesk import cli, engine, sample, store
from carrydesk.diagnostics import ScanFailed

store.HISTORY_PATH = sys.argv[1] + "/history.db"
history_class = store.History
store.History = lambda: history_class(store.HISTORY_PATH, snapshots=None)
calls = 0

def scan(report, **options):
    global calls
    calls += 1
    if calls == 1:
        raise ScanFailed("test upstream failure")
    return engine.rank(*sample.build(), **options)

cli.scan_opportunities = scan
sys.argv = ["carrydesk", "collect", "--interval", "1", "--out", sys.argv[1] + "/snapshots"]
cli.main()
"""
        with tempfile.TemporaryDirectory() as directory:
            with subprocess.Popen([sys.executable, "-B", "-c", script, directory],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
                try:
                    # Avoid an indefinite block if the child stops producing logs.
                    import select
                    self.assertTrue(select.select([process.stderr], [], [], 5)[0])
                    first = process.stderr.readline()
                    self.assertIn("collect skipped test upstream failure", first)
                    root = Path(directory)
                    self.assertEqual(list((root / "snapshots").glob("*.json")), [])
                    self.assertFalse((root / "history.db").exists())
                    self.assertTrue(select.select([process.stderr], [], [], 5)[0])
                    second = process.stderr.readline()
                    self.assertIn("collect ok", second)
                    process.terminate()
                    process.communicate(timeout=5)
                    self.assertEqual(process.returncode, 0)
                    files = list((root / "snapshots").glob("*.json"))
                    self.assertEqual(len(files), 1)
                    self.assertTrue(json.loads(files[0].read_text()))
                    self.assertTrue((root / "history.db").is_file())
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.communicate(timeout=5)
