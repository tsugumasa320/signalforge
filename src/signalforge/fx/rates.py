"""Central bank policy rates from the BIS (monthly, end of period).

The BIS publishes policy rates for all major currency areas through a public
SDMX API with no key. A month's end-of-period value is public by the end of
that month, so it may be used from the first trading day of the next month.
"""

from __future__ import annotations

import io
from pathlib import Path
from urllib.request import Request, urlopen

import pandas as pd

from signalforge.config import data_dir

BIS_URL = "https://stats.bis.org/api/v1/data/WS_CBPOL/M.{areas}/all?startPeriod={start}&format=csv"


def cache_path() -> Path:
    d = data_dir() / "fx"
    d.mkdir(parents=True, exist_ok=True)
    return d / "bis_policy_rates.csv"


def parse_bis_csv(text: str) -> pd.DataFrame:
    """Wide monthly table: index = month start, columns = BIS area codes, values in %."""
    raw = pd.read_csv(io.StringIO(text))
    wide = raw.pivot(index="TIME_PERIOD", columns="REF_AREA", values="OBS_VALUE")
    wide.index = pd.PeriodIndex(wide.index, freq="M").to_timestamp()
    wide.columns.name = None
    return wide.sort_index().astype(float)


def fetch_policy_rates(areas: list[str], start: str = "2000-01", *, refresh: bool = False) -> pd.DataFrame:
    path = cache_path()
    if path.exists() and not refresh:
        cached = parse_bis_csv(path.read_text())
        if set(areas) <= set(cached.columns):
            return cached[areas]
    url = BIS_URL.format(areas="+".join(sorted(set(areas))), start=start)
    req = Request(url, headers={"User-Agent": "signalforge-research"})
    with urlopen(req, timeout=60) as resp:  # noqa: S310 (fixed https host)
        text = resp.read().decode("utf-8")
    path.write_text(text)
    return parse_bis_csv(text)[areas]


def daily_rates(monthly: pd.DataFrame, index: pd.DatetimeIndex) -> pd.DataFrame:
    """Rates known on each trading day: last month's end-of-period value.

    Gaps are carried forward. The BOJ set no policy rate from April 2013 to
    January 2016 (monetary base targeting); carrying the last value (0.1%)
    forward matches the 0.1% it paid on excess reserves then. Any value still
    missing at the start is treated as 0.
    """
    filled = monthly.ffill().fillna(0.0)
    # Value for month M becomes usable on the first day of month M+1.
    usable_from = filled.copy()
    usable_from.index = usable_from.index + pd.offsets.MonthBegin(1)
    idx = index.tz_convert(None) if index.tz is not None else index
    out = usable_from.reindex(usable_from.index.union(idx.normalize())).ffill()
    out = out.reindex(idx.normalize())
    out.index = index
    return out.fillna(0.0)
