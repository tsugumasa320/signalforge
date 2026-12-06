"""FX cost model: bid/ask spread and slippage in pips, swap (carry) per day held.

The backtest engine only needs the duck-typed interface that LegacyCostModel and
AlpacaCostModel share. FX has no commission at retail Japanese brokers, so the
whole trading cost is the spread plus slippage, applied as a price adjustment.
Swap depends on how long a position was held, which the engine's settle methods
do not see, so it is applied to the finished trades by ``apply_swap``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd

from signalforge.backtest.costs import TradeCostBreakdown


@dataclass
class FxCostModel:
    pip_size: float
    spread_pips: float
    slippage_pips: float = 0.0
    name: str = "fx"

    @classmethod
    def from_pair_config(cls, spec: dict[str, Any]) -> FxCostModel:
        return cls(
            pip_size=float(spec["pip_size"]),
            spread_pips=float(spec.get("spread_pips", 0.0)),
            slippage_pips=float(spec.get("slippage_pips", 0.0)),
        )

    @property
    def one_way_cost(self) -> float:
        """Price distance paid on each fill: half the spread plus slippage."""
        return self.pip_size * (self.spread_pips / 2.0 + self.slippage_pips)

    # --- prices -------------------------------------------------------------
    def apply_entry_slippage(self, price: float, side: str, extra_bps: float = 0.0) -> float:
        cost = self.one_way_cost + price * max(0.0, extra_bps) / 10_000
        # Long buys at the ask, short sells at the bid.
        return price + cost if side == "long" else price - cost

    def apply_exit_slippage(self, price: float, side: str, extra_bps: float = 0.0) -> float:
        cost = self.one_way_cost + price * max(0.0, extra_bps) / 10_000
        # Closing a long sells at the bid, closing a short buys at the ask.
        return price - cost if side == "long" else price + cost

    def record_slippage(
        self,
        shares: float,
        raw_price: float,
        slipped_price: float,
        breakdown: TradeCostBreakdown,
        *,
        is_entry: bool,
    ) -> None:
        diff = abs(slipped_price - raw_price) * shares
        if is_entry:
            breakdown.slippage_entry_usd = diff
        else:
            breakdown.slippage_exit_usd = diff

    # --- sizing -------------------------------------------------------------
    def solve_entry(self, cash: float, price: float) -> tuple[float, float, TradeCostBreakdown]:
        if price <= 0 or cash <= 0:
            return 0.0, 0.0, TradeCostBreakdown()
        return cash / price, 0.0, TradeCostBreakdown()

    def open_short(self, cash: float, price: float) -> tuple[float, float, TradeCostBreakdown]:
        if price <= 0 or cash <= 0:
            return 0.0, 0.0, TradeCostBreakdown()
        return cash / price, 0.0, TradeCostBreakdown()

    # --- settlement ---------------------------------------------------------
    def settle_long(
        self,
        cash_free: float,
        entry_cost_basis: float,
        units: float,
        entry_price: float,
        exit_price: float,
        breakdown: TradeCostBreakdown,
    ) -> tuple[float, float, float, TradeCostBreakdown]:
        proceeds = units * exit_price
        net_pct = (proceeds - entry_cost_basis) / entry_cost_basis * 100 if entry_cost_basis else 0.0
        gross_pct = (exit_price / entry_price - 1) * 100 if entry_price else 0.0
        return cash_free + proceeds, net_pct, gross_pct, breakdown

    def settle_short(
        self,
        cash_free: float,
        entry_cost_basis: float,
        units: float,
        entry_price: float,
        exit_price: float,
        breakdown: TradeCostBreakdown,
    ) -> tuple[float, float, float, TradeCostBreakdown]:
        net = units * (entry_price - exit_price)
        net_pct = net / entry_cost_basis * 100 if entry_cost_basis else 0.0
        gross_pct = (entry_price - exit_price) / entry_price * 100 if entry_price else 0.0
        return cash_free + net, net_pct, gross_pct, breakdown


def swap_days(entry_time: Any, exit_time: Any) -> int:
    """Rollovers held, counted as calendar days.

    Brokers credit three days of swap on one weekday to cover the weekend, so the
    total over a holding period matches the number of calendar days.
    """
    start = pd.Timestamp(entry_time).normalize()
    end = pd.Timestamp(exit_time).normalize()
    return max(0, int((end - start).days))


def apply_swap(
    trades: pd.DataFrame,
    equity: pd.Series,
    *,
    carry_long_pct: float,
    carry_short_pct: float,
) -> tuple[pd.DataFrame, pd.Series]:
    """Add swap to each closed trade and to the equity curve.

    The engine invests the whole account on every entry, so a trade's return
    compounds into everything after it. Each trade's swap therefore scales the
    equity curve from its exit onward by (1 + pnl + swap) / (1 + pnl).
    Swap accrued on a still-open position is not marked until it closes.
    """
    if trades.empty:
        return trades.copy(), equity.copy()

    out = trades.copy()
    days = [swap_days(e, x) for e, x in zip(out["entry_time"], out["exit_time"])]
    rate = out["side"].map({"long": carry_long_pct, "short": carry_short_pct}).astype(float)
    out["swap_days"] = days
    out["swap_pct"] = rate * pd.Series(days, index=out.index, dtype=float) / 365.0
    out["pnl_pct_before_swap"] = out["pnl_pct"]
    out["pnl_pct"] = out["pnl_pct"] + out["swap_pct"]

    factor = pd.Series(1.0, index=equity.index)
    for _, row in out.iterrows():
        before = 1.0 + float(row["pnl_pct_before_swap"]) / 100.0
        after = 1.0 + float(row["pnl_pct"]) / 100.0
        if before <= 0:
            continue
        exit_ts = pd.Timestamp(row["exit_time"])
        factor.loc[factor.index >= exit_ts] *= after / before
    return out, equity * factor
