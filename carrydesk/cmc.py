"""Tiny stdlib-only CoinMarketCap Pro API client that keeps evidence of every real call."""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE = "https://pro-api.coinmarketcap.com"


class CMCError(RuntimeError):
    pass


def _trim(obj, n=5):
    """Shrink long lists so saved evidence files stay readable."""
    if isinstance(obj, list):
        return [_trim(x, n) for x in obj[:n]]
    if isinstance(obj, dict):
        return {k: _trim(v, n) for k, v in obj.items()}
    return obj


class CMC:
    def __init__(self, api_key=None, evidence_dir="evidence", retries=3):
        self.key = api_key or os.environ.get("CMC_PRO_API_KEY")
        if not self.key:
            raise CMCError("Set CMC_PRO_API_KEY in your environment (never commit it).")
        self.evidence = Path(evidence_dir)
        self.evidence.mkdir(parents=True, exist_ok=True)
        self.retries = retries
        self.credits = 0

    def get(self, path, **params):
        params = {k: v for k, v in params.items() if v is not None}
        url = f"{BASE}{path}?{urllib.parse.urlencode(params)}"
        body = None
        for attempt in range(self.retries):
            req = urllib.request.Request(
                url, headers={"X-CMC_PRO_API_KEY": self.key, "Accept": "application/json"}
            )
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    body = json.load(resp)
                break
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < self.retries - 1:
                    time.sleep(5 * 2**attempt)
                    continue
                raise CMCError(f"HTTP {e.code} for {path}: {e.read()[:300]!r}") from e
        status = body.get("status", {})
        code = status.get("error_code")
        if code and code != "0":
            message = status.get("error_message") or "No error message returned"
            raise CMCError(f"{path} (CMC error {code}): {message}")
        self.credits += status.get("credit_count") or 0
        self._record(path, params, status, body)
        return body["data"]

    def _record(self, path, params, status, body):
        """Save request + trimmed response (never the API key) as proof of a real call."""
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        name = path.strip("/").replace("/", "_")
        with open(self.evidence / f"{ts}_{name}.json", "w") as f:
            json.dump(
                {"request": {"path": path, "params": params}, "status": status,
                 "data_sample": _trim(body["data"])},
                f, indent=2,
            )
        with open(self.evidence / "calls.log", "a") as f:
            f.write(f"{ts} GET {path} {json.dumps(params)} -> 200 credits={status.get('credit_count')}\n")
