import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock, patch

from carrydesk import cli, engine, sample, store, watch


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.history = store.History(":memory:", None)
        self.history.__enter__()
        self.addCleanup(self.history.__exit__)
        self.markets = sample.build()
        self.best = engine.rank(*self.markets)[0]
        self.args = SimpleNamespace(live=True, alert_net=self.best.net_over_hold,
                                    min_capacity=self.best.capacity_usd, min_persist=2, cooldown=120)
        self.sent = {}
        self.sender = Mock()

    def poll(self, timestamp):
        watch.poll(self.history, self.markets, self.args, self.sender, self.sent, timestamp)

    def test_thresholds_are_inclusive_and_cooldown_expires(self):
        self.poll(1000)
        self.sender.assert_not_called()
        self.poll(1060)
        self.sender.assert_called_once()
        self.assertIn("2 positive polls", self.sender.call_args.args[0])
        self.poll(1120)
        self.sender.assert_called_once()
        self.poll(1180)
        self.assertEqual(self.sender.call_count, 2)

    def test_dry_run_records_and_prints_without_sending(self):
        self.args.live = False
        with redirect_stdout(io.StringIO()) as output:
            self.poll(1000)
            self.poll(1060)
        self.assertIn("[dry-run]", output.getvalue())
        self.assertIn(self.best.coin, output.getvalue())
        self.sender.assert_not_called()

    def test_capacity_filter_and_independent_pairs(self):
        self.args.min_persist = 1
        self.args.min_capacity += 1
        self.poll(1000)
        self.sender.assert_not_called()
        self.args.min_capacity = 0
        self.poll(1060)
        self.sender.assert_called_once()
        self.args.alert_net = 0
        self.poll(1120)
        self.assertGreater(self.sender.call_count, 1)
        self.assertNotIn(self.best.coin + " |", self.sender.call_args.args[0])

    def test_failed_delivery_can_retry_next_poll(self):
        self.sender.side_effect = [OSError("offline"), None]
        for timestamp in (1000, 1060, 1120):
            self.poll(timestamp)
        self.assertEqual(self.sender.call_count, 2)

    def test_command_defaults_to_dry_run_even_with_credentials(self):
        history = store.History(":memory:", None)
        with patch("sys.argv", ["carrydesk", "watch", "--once", "--min-persist", "1"]), \
                patch.dict("os.environ", {"CMC_PRO_API_KEY": "test", "TELEGRAM_BOT_TOKEN": "test",
                                          "TELEGRAM_CHAT_ID": "test"}), \
                patch("carrydesk.cli.load", return_value=sample.build()), \
                patch("carrydesk.store.History", return_value=history), \
                patch("carrydesk.watch.urlopen") as sender, redirect_stdout(io.StringIO()) as output:
            cli.main()
        sender.assert_not_called()
        self.assertIn("[dry-run]", output.getvalue())
