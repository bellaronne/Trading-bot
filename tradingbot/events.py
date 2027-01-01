"""US data-release days that move gold (owner-delegated research, 2026-12-17).

CPI (FRED release 10) and the Employment Situation / jobs report (FRED release 50) come from
FRED's public release calendar (fred.stlouisfed.org/releases/calendar), cached in
state/events.json. That web calendar only serves the current and previous year (2025-2026
when written), so refresh it at least yearly; history before that is not available there.
Both are released at 08:30 New York. FOMC rate decisions (14:00 New York)
are the Federal Reserve's published meeting schedule, listed here, because FRED's
"FOMC Press Release" calendar also lists non-meeting days.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

import requests

PATH = Path("state/events.json")
RELEASES = {"CPI": 10, "Jobs report": 50}
FOMC = ["2024-01-31", "2024-03-20", "2024-05-01", "2024-06-12", "2024-07-31", "2024-09-18", "2024-11-07", "2024-12-18",
        "2025-01-29", "2025-03-19", "2025-05-07", "2025-06-18", "2025-07-30", "2025-09-17", "2025-10-29", "2025-12-10",
        "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17", "2026-07-29", "2026-09-16", "2026-10-28", "2026-12-09"]
_HEADERS = {"User-Agent": "Mozilla/5.0 (paper-trading-bot)"}


def _year(rid: int, year: int) -> list[str]:
    for attempt in range(4):
        try:
            r = requests.get("https://fred.stlouisfed.org/releases/calendar", params={"rid": rid, "y": year},
                             headers=_HEADERS, timeout=30)
            r.raise_for_status()
            break
        except requests.RequestException:
            if attempt == 3:
                raise
            time.sleep(5 * 2 ** attempt)
    days = re.findall(r'font-weight: bold;">\w+day (\w+ \d+, \d{4})</span>', r.text)
    return sorted({datetime.strptime(d, "%B %d, %Y").date().isoformat() for d in days})


def refresh(first: int | None = None, last: int | None = None) -> dict:
    """Merge what FRED serves now into state/events.json (dates already stored are kept)."""
    first = first or datetime.now().year - 1
    last = last or datetime.now().year + 1
    old = json.loads(PATH.read_text()) if PATH.exists() else {}
    out = {name: sorted(set(old.get(name, [])) | {d for y in range(first, last + 1) for d in _year(rid, y)})
           for name, rid in RELEASES.items()}
    out["FOMC"] = FOMC
    out["source"] = "FRED release calendar (CPI rid 10, Employment Situation rid 50); FOMC: Federal Reserve schedule"
    PATH.write_text(json.dumps(out, indent=1))
    return {k: len(v) for k, v in out.items() if isinstance(v, list)}


def load() -> dict[str, set[str]]:
    d = json.loads(PATH.read_text())
    return {k: set(v) for k, v in d.items() if isinstance(v, list)}


def kind(day: str, ev: dict[str, set[str]] | None = None) -> str | None:
    """The release on a New York date (YYYY-MM-DD), or None."""
    ev = ev or load()
    for k in ("FOMC", "CPI", "Jobs report"):
        if day in ev.get(k, ()):
            return k
    return None


TIMES = {"CPI": (8, 30), "Jobs report": (8, 30), "FOMC": (14, 0)}


def in_window(start: str, end: str | None, ev: dict[str, set[str]] | None = None) -> str | None:
    """The releases (comma-joined) whose New York release time falls between two ISO times."""
    import pandas as pd
    ev = ev or load()
    a = pd.Timestamp(start).tz_convert("America/New_York")
    b = (pd.Timestamp(end) if end else pd.Timestamp.now(tz="UTC")).tz_convert("America/New_York")
    hits = []
    day = a.normalize()
    while day <= b.normalize():
        k = kind(day.date().isoformat(), ev)
        if k:
            hh, mm = TIMES[k]
            if a <= day + pd.Timedelta(hours=hh, minutes=mm) <= b:
                hits.append(k)
        day += pd.Timedelta(days=1)
    return ", ".join(hits) or None
