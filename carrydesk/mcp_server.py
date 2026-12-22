"""Read-only funding tools for a local MCP client over stdio."""
import argparse
import json
import math
import sys
from time import monotonic

from . import engine
from .cli import load
from .cmc import CMCError

VERSION = "2025-11-25"
SUPPORTED = {VERSION, "2025-06-18", "2025-03-26", "2024-11-05"}
HOLD = {"type": "number", "exclusiveMinimum": 0, "description": "Holding time in hours."}
TOOLS = [
    {
        "name": "best_carry",
        "description": "Find the best net funding carry for a coin using verified intervals and taker fees.",
        "inputSchema": {
            "type": "object",
            "properties": {"coin": {"type": "string", "minLength": 1}, "hold_hours": HOLD},
            "required": ["coin", "hold_hours"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": True},
    },
    {
        "name": "cheapest_volume",
        "description": "Rank up to ten pairs by estimated cost per $1 million of traded volume using taker fees.",
        "inputSchema": {
            "type": "object",
            "properties": {"hold_hours": HOLD},
            "required": ["hold_hours"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": True},
    },
]


def tool_error(message):
    return {"isError": True, "content": [{"type": "text", "text": message}]}


class Tools:
    def __init__(self, demo):
        self.demo = demo
        self.markets = None
        self.refresh_after = -math.inf

    def call(self, name, args):
        is_carry = name == "best_carry"
        expected = {"coin", "hold_hours"} if is_carry else {"hold_hours"}
        if not isinstance(args, dict) or set(args) != expected:
            return tool_error("Supply the arguments shown in the tool schema.")
        hold = args["hold_hours"]
        if type(hold) not in (int, float) or hold <= 0:
            return tool_error("Hold hours must be a finite positive number.")
        try:
            finite = math.isfinite(hold)
        except OverflowError:
            finite = False
        if not finite:
            return tool_error("Hold hours must be a finite positive number.")
        if is_carry and (not isinstance(args["coin"], str) or not args["coin"].strip()):
            return tool_error("Coin must be a nonempty symbol.")
        if monotonic() >= self.refresh_after:
            try:
                self.markets = load(demo=self.demo, quiet=True)
            except (CMCError, OSError, ValueError, KeyError, TypeError):
                self.markets = None
            finally:
                self.refresh_after = monotonic() + 60
        if self.markets is None:
            return tool_error("Market data is unavailable. Try again later.")
        perps, fees = self.markets
        if is_carry:
            coin = args["coin"].strip().upper()
            perps = [perp for perp in perps if perp.coin.upper() == coin]
        ranked = engine.rank(perps, fees, hold_hours=hold, top=1 if is_carry else 10)
        result = {"demo": self.demo, "hold_hours": hold, "opportunities": engine.opportunity_rows(ranked)}
        return {"content": [{"type": "text", "text": json.dumps(result, allow_nan=False)}]}


def reply(request, tools):
    def error(code, message, request_id=None):
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}

    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
        return error(-32600, "Invalid Request")
    if "id" not in request:
        return None
    request_id = request["id"]
    if type(request_id) not in (str, int):
        return error(-32600, "Invalid Request")
    method = request["method"]
    params = request.get("params", {})
    if not isinstance(params, dict):
        return error(-32602, "Invalid params", request_id)
    if method == "initialize":
        requested = params.get("protocolVersion")
        if not isinstance(requested, str):
            return error(-32602, "Missing protocolVersion", request_id)
        result = {
            "protocolVersion": requested if requested in SUPPORTED else VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "carry-desk", "version": "0.1.0"},
        }
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        name = params.get("name")
        if name not in tuple(tool["name"] for tool in TOOLS):
            return error(-32602, "Unknown tool", request_id)
        result = tools.call(name, params.get("arguments"))
    elif method == "ping":
        result = {}
    else:
        return error(-32601, "Method not found", request_id)
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="use the labelled synthetic fixture")
    tools = Tools(parser.parse_args().demo)
    for line in sys.stdin.buffer:
        try:
            request = json.loads(line)
        except (ValueError, UnicodeError):
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            response = reply(request, tools)
        if response is not None:
            print(json.dumps(response, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
