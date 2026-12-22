"""SYNTHETIC fixture to exercise the engine offline (`--demo`). Not real market data.

Venues match the live default set: Binance, Bybit and Hyperliquid. SOL is deliberately
thin so the dashboard can show a suspect-capacity flag. These figures are invented.
"""
from .engine import Perp

_FUNDING = {  # coin: {exchange: funding_rate as reported}
    "BTC": {"binance": 0.0001, "bybit": 0.00011, "hyperliquid": 0.0000125},
    "ETH": {"binance": 0.00012, "bybit": 0.0001, "hyperliquid": 0.000015},
    "DOGE": {"binance": 0.0003, "bybit": 0.00028, "hyperliquid": 0.000005},
    "PEPE": {"binance": 0.0008, "bybit": 0.00022, "hyperliquid": -0.00002},
    "SOL": {"binance": 0.0004, "bybit": 0.0001, "hyperliquid": 0.00001},
}
_SCALE = {"BTC": 4e8, "ETH": 2e8, "DOGE": 6e7, "PEPE": 3e7, "SOL": 4e5}
FEES = {"binance": (0.0002, 0.0005), "bybit": (0.0002, 0.00055),
        "hyperliquid": (0.00015, 0.00045)}


def build():
    perps = []
    for i, (coin, venues) in enumerate(_FUNDING.items(), start=1):
        for ex, fr in venues.items():
            quote = "USDC" if ex == "hyperliquid" else "USDT"
            perps.append(Perp(coin, i, ex, quote, fr, _SCALE[coin], _SCALE[coin] * 4, 100.0,
                              1 if ex == "hyperliquid" else 8))
    return perps, dict(FEES)
