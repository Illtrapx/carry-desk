"""Summarize the contracts, filters and upstream errors for one scan."""
import os
from collections import Counter
from dataclasses import dataclass, field

from .cmc import CMCError

INTERVAL_ERROR = "interval lookup failed"


class ScanFailed(CMCError):
    pass


@dataclass
class ScanReport:
    fetched: dict = field(default_factory=dict)
    excluded: Counter = field(default_factory=Counter)
    errors: list = field(default_factory=list)

    def venue_error(self, venue, operation, exc):
        key = os.getenv("CMC_PRO_API_KEY")
        detail = str(exc)
        if key:
            detail = detail.replace(key, "[redacted]")
        detail = " ".join(detail.split())[:300]
        self.errors.append((venue, operation, f"{type(exc).__name__}: {detail}"))

    def summary(self, rows):
        fetched = ", ".join(f"{venue}={count}" for venue, count in self.fetched.items()) or "none"
        counts = ", ".join(
            f"{reason}={self.excluded[reason]}"
            for reason in ("interval unknown", "interval non-default", "below min OI or volume",
                           "non-stable quote", "CMC exclusion or non-perpetual", "missing quote or rate",
                           "duplicate market")
        )
        line = (f"contracts fetched per venue: {fetched} | exclusions: {counts}, "
                f"venue API error={len({venue for venue, _, _ in self.errors})} venues | rows kept: {rows}")
        return " | ".join([line] + [f"{venue} {operation}: {detail}" for venue, operation, detail in self.errors])
