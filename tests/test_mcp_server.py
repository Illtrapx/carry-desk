import json
import subprocess
import sys
import unittest


class MCPTests(unittest.TestCase):
    def test_stdio_handshake_discovery_and_both_tool_calls(self):
        def call(method, request_id=None, **params):
            request = {"jsonrpc": "2.0", "method": method, "params": params}
            if request_id is not None:
                request["id"] = request_id
            return json.dumps(request)

        messages = [
            call("initialize", 1, protocolVersion="2025-06-18", capabilities={},
                 clientInfo={"name": "test", "version": "1"}),
            call("notifications/initialized"),
            call("tools/list", 2),
            call("tools/call", 3, name="best_carry", arguments={"coin": "bTc", "hold_hours": 72}),
            call("tools/call", 4, name="cheapest_volume", arguments={"hold_hours": 4}),
            call("tools/call", 5, name="cheapest_volume", arguments={"hold_hours": 0}),
        ]
        process = subprocess.run([sys.executable, "-B", "-m", "carrydesk.mcp_server", "--demo"],
                                 input="\n".join(messages) + "\n", capture_output=True,
                                 text=True, check=True, timeout=5)
        replies = [json.loads(line) for line in process.stdout.splitlines()]
        self.assertEqual([reply["id"] for reply in replies], [1, 2, 3, 4, 5])
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual([tool["name"] for tool in replies[1]["result"]["tools"]],
                         ["best_carry", "cheapest_volume"])
        carry, farm = [json.loads(r["result"]["content"][0]["text"]) for r in replies[2:4]]
        self.assertTrue(carry["demo"] and farm["demo"])
        self.assertEqual([opp["coin"] for opp in carry["opportunities"]], ["BTC"])
        costs = [opp["cost_per_m_volume"] for opp in farm["opportunities"]]
        self.assertGreater(len(costs), 1)
        self.assertEqual(costs, sorted(costs))
        self.assertTrue(replies[4]["result"]["isError"])
