"""Current append-only forward accounts, deliberately excluding replayed books."""
from __future__ import annotations

from datetime import datetime, timezone
from html import escape
import json
import math
from pathlib import Path
import re
from typing import Any

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from signalforge.paper.forward_test import REGIME_SWITCHES
from signalforge.report.static_html import fig_to_html_block, wrap_page
from signalforge.report.yahoo_jp import yahoo_jp_anchor

STATE = Path("data/paper/forward_tests")
STATUS = {
    "waiting_for_first_session": "開始後の取引日待ち",
    "observing": "観測中",
    "data_incomplete": "データ不足・新規注文停止",
    "data_unavailable": "データ取得待ち",
    "needs_review": "要確認・更新停止",
}

# Common ETF names (not in universe.json)
ETF_NAMES = {
    "1321.T": "日経225連動型上場投信",
    "1306.T": "TOPIX連動型上場投信",
}

BENCHMARK_STRATEGIES = ("nikkei_hold", "topix_hold")
_KIND_LABELS = {"duke": "DUKE", "bb": "BB＋RSI", "bnf": "BNF深い乖離"}

# Annualised Sharpe from a handful of sessions is noise (e.g. 11.3 after 9 days).
# Keep computing it, but only display it once there are this many daily returns.
SHARPE_MIN_DAYS = 20

# Individual-stock strategies whose new entries require 1321 > SMA200.
BULL_GATED_STRATEGIES = ("duke_stage2", "bb_rsi_120", "rsi_recovery_120")
MARKET_REGIME_PATH = Path("data/published/market_regime.json")

STRATEGY_COLORS: dict[str, str] = {
    "duke_stage2": "#38bdf8",
    "bb_rsi_120": "#a855f7",
    "rsi_recovery_120": "#f472b6",
    "bnf_deep_kairi_20": "#ef4444",
    "duke_bull_bb_bear": "#22c55e",
    "duke_bull_bb_bear_sma150": "#14b8a6",
    "duke_bull_bb_bear_sma250": "#f59e0b",
    "nikkei_hold": "#94a3b8",
    "topix_hold": "#cbd5e1",
}

_FALLBACK_PALETTE = (
    "#38bdf8",
    "#22c55e",
    "#f59e0b",
    "#a855f7",
    "#f472b6",
    "#14b8a6",
    "#ef4444",
    "#eab308",
)


def _strategy_color(strategy: str, idx: int = 0) -> str:
    return STRATEGY_COLORS.get(strategy, _FALLBACK_PALETTE[idx % len(_FALLBACK_PALETTE)])


def _load_ticker_names() -> dict[str, str]:
    """Load ticker to company name mapping from universe.json and ETFs."""
    names = dict(ETF_NAMES)
    try:
        universe_path = Path("config/forward/universe.json")
        if universe_path.exists():
            universe_doc = json.loads(universe_path.read_text(encoding="utf-8"))
            for stock in universe_doc.get("stocks", []):
                ticker = stock.get("ticker")
                name = stock.get("name")
                if ticker and name:
                    names[ticker] = name
    except (json.JSONDecodeError, OSError):
        pass
    return names


def _holding_label(ticker: str, names: dict[str, str]) -> str:
    """Ticker plus Japanese company name when known (linked via yahoo_jp_anchor)."""
    name = names.get(ticker)
    return f"{ticker} {name}" if name else ticker


def books() -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(STATE.glob("*.json"))]


def _initial_cash(book: dict[str, Any]) -> float:
    return float((book.get("rules") or {}).get("initial_cash") or 3_000_000.0)


def _trade_stats(book: dict[str, Any]) -> dict[str, Any]:
    """Compute realized profit factor and win/loss totals from closed (sell) fills."""
    pnls: list[float] = []
    for fill in book.get("fills") or []:
        if fill.get("side") != "sell" or fill.get("pnl") is None:
            continue
        val = float(fill["pnl"])
        if math.isfinite(val):
            pnls.append(val)

    closed_trades = len(pnls)
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))

    if closed_trades == 0:
        pf: float | None = None
    elif gross_loss > 0:
        pf = gross_profit / gross_loss
    elif gross_profit > 0:
        pf = math.inf
    else:
        pf = None

    return {
        "closed_trades": closed_trades,
        "wins": len(wins),
        "losses": len(losses),
        "gross_profit": gross_profit,
        "gross_loss": gross_loss,
        "win_rate": (len(wins) / closed_trades) if closed_trades > 0 else None,
        "profit_factor": pf,
    }


def _format_profit_factor(stats: dict[str, Any]) -> tuple[str, str, str, str]:
    """Return (display_text, css_class, tooltip, subtext) for a strategy's profit factor."""
    pf = stats["profit_factor"]
    closed = stats["closed_trades"]
    gp = stats["gross_profit"]
    gl = stats["gross_loss"]
    if pf is None:
        if closed == 0:
            return (
                "—",
                "",
                "確定決済トレードなし（PFは決済済みの総利益 ÷ 総損失）",
                "決済なし",
            )
        return (
            "—",
            "",
            f"確定{closed}件（損益ゼロ）",
            f"確定{closed}件",
        )
    if math.isinf(pf):
        return (
            "∞",
            "positive",
            f"確定{closed}件（総利益 ¥{gp:,.0f} / 総損失 ¥0）",
            f"確定{closed}件・損失0",
        )
    cls = "positive" if pf > 1.0 else "negative" if pf < 1.0 else ""
    return (
        f"{pf:.2f}",
        cls,
        f"確定{closed}件（総利益 ¥{gp:,.0f} / 総損失 ¥{gl:,.0f}）",
        f"確定{closed}件",
    )


def _equity_series(book: dict[str, Any]) -> dict[str, Any]:
    """Extract aligned dates, equity values, returns (%), drawdowns (%), and position counts."""
    init = _initial_cash(book)
    rows = book.get("equity") or []
    dates: list[str] = []
    values: list[float] = []
    returns_pct: list[float] = []
    drawdowns_pct: list[float] = []
    positions: list[int] = []

    peak = init
    for row in rows:
        date = str(row.get("date") or "")
        if not date or row.get("equity") is None:
            continue
        val = float(row["equity"])
        peak = max(peak, val)
        dd = (val / peak - 1.0) * 100.0 if peak > 0 else 0.0
        ret = (val / init - 1.0) * 100.0 if init > 0 else 0.0
        dates.append(date)
        values.append(val)
        returns_pct.append(ret)
        drawdowns_pct.append(dd)
        positions.append(int(row.get("positions") or 0))

    return {
        "initial_cash": init,
        "dates": dates,
        "values": values,
        "returns_pct": returns_pct,
        "drawdowns_pct": drawdowns_pct,
        "positions": positions,
        "max_dd_pct": min(drawdowns_pct) if drawdowns_pct else None,
        **_sharpe_stats(values),
    }


def _sharpe_stats(values: list[float]) -> dict[str, Any]:
    """Annualized Sharpe ratio from daily equity returns (rf=0, ddof=1, sqrt(252))."""
    daily_returns = [
        (values[i] / values[i - 1]) - 1.0
        for i in range(1, len(values))
        if values[i - 1] > 0
    ]
    n = len(daily_returns)
    if n < 2:
        return {"sharpe": None, "sharpe_days": n, "sharpe_reason": "insufficient"}
    mean = sum(daily_returns) / n
    var = sum((r - mean) ** 2 for r in daily_returns) / (n - 1)
    std = math.sqrt(var)
    if not math.isfinite(std) or std <= 1e-12:
        return {"sharpe": None, "sharpe_days": n, "sharpe_reason": "flat"}
    return {
        "sharpe": (mean / std) * math.sqrt(252.0),
        "sharpe_days": n,
        "sharpe_reason": "ok",
    }


def _format_sharpe(series: dict[str, Any]) -> tuple[str, str, str, str]:
    """Return (display_text, css_class, tooltip, subtext) for annualized Sharpe ratio."""
    sharpe = series.get("sharpe")
    days = int(series.get("sharpe_days") or 0)
    reason = str(series.get("sharpe_reason") or "")
    if sharpe is None:
        if reason == "flat":
            return (
                "—",
                "",
                f"日次リターン{days}日（変動なし・標準偏差0のため算出不可）",
                "変動なし",
            )
        return (
            "—",
            "",
            "観測日数不足（シャープレシオ算出には日次リターン2日以上が必要）",
            "観測不足",
        )
    if days < SHARPE_MIN_DAYS:
        return (
            "—",
            "",
            (
                f"日次リターン{days}日のみ。年率換算すると極端な値（参考 {sharpe:.2f}）になるため、"
                f"{SHARPE_MIN_DAYS}日以上たまってから表示します"
            ),
            f"観測{days}日・{SHARPE_MIN_DAYS}日で表示",
        )
    cls = "positive" if sharpe > 0 else "negative" if sharpe < 0 else ""
    return (
        f"{sharpe:.2f}",
        cls,
        f"日次リターン{days}日・年率換算(√252、無リスク金利0%) ※短期はブレが大きい",
        f"日次{days}日・年率",
    )


def _market_vs_sma200() -> float | None:
    """1321's distance from its 200-day SMA from the daily published regime snapshot."""
    try:
        doc = json.loads(MARKET_REGIME_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    for row in doc.get("indices") or []:
        if row.get("ticker") == "1321.T" and row.get("ok", True):
            val = row.get("vs_ma200")
            if isinstance(val, (int, float)) and math.isfinite(val):
                return float(val)
    return None


def market_note_html(vs_ma200: float | None) -> str:
    """One-line explanation of why bull-gated accounts are (not) trading today."""
    if vs_ma200 is None:
        return ""
    pct = vs_ma200 * 100.0
    if pct > 0:
        state = f'<strong class="positive">上（+{pct:.1f}%）</strong>'
        effect = "DUKE・BB下限＋RSI・RSI回復は新規エントリー可能、切替口座(SMA200)はDUKEモードです。"
    elif pct < 0:
        state = f'<strong class="negative">下（{pct:.1f}%）</strong>'
        effect = (
            "このためDUKE・BB下限＋RSI・RSI回復の単体口座は<strong>新規エントリーを停止</strong>中"
            "（約定0件は不具合ではありません）。切替口座(SMA200)はBB＋RSIモードで売買します。"
        )
    else:
        state = "<strong>同値</strong>"
        effect = "切替口座は現金待機です。"
    return (
        '<div class="info-box market-note">'
        f"<strong>いまの地合い：</strong>日経225 ETF（1321）は200日線の{state}。{effect}"
        "</div>"
    )


def _activity_note(book: dict[str, Any], vs_ma200: float | None) -> str:
    """Short 'what is this account doing now' text for the summary table."""
    strategy = str(book.get("strategy") or "")
    positions = book.get("positions") or {}
    decisions = book.get("decisions") or []
    last = decisions[-1] if decisions else {}
    cands = last.get("candidates") or []
    n_pos, n_cand = len(positions), len(cands)
    if strategy in BENCHMARK_STRATEGIES:
        return "指数を保有" if n_pos else "購入待ち"
    if strategy in REGIME_SWITCHES:
        kinds = {str(p.get("kind")) for p in positions.values()} | {str(c.get("kind")) for c in cands}
        mode = "DUKE" if "duke" in kinds else "BB＋RSI" if "bb" in kinds else None
        if mode is None:
            return f"現金待機（保有{n_pos}）" if n_pos else "現金待機・候補なし"
        return f"{mode}モード・保有{n_pos}・候補{n_cand}"
    if strategy in BULL_GATED_STRATEGIES and vs_ma200 is not None and vs_ma200 <= 0 and n_pos == 0:
        return "地合い停止中（1321が200日線の下）"
    return f"保有{n_pos}・候補{n_cand}"


def _benchmark_points(all_books: list[dict[str, Any]], strategy: str = "nikkei_hold") -> list[tuple[str, float]]:
    for b in all_books:
        if b.get("strategy") == strategy:
            return [
                (str(r["date"]), float(r["equity"]))
                for r in b.get("equity") or []
                if r.get("date") and r.get("equity") is not None
            ]
    return []


def _excess_vs_benchmark(book: dict[str, Any], bench: list[tuple[str, float]]) -> float | None:
    """Strategy return minus 1321-account return over the strategy's own observed window."""
    rows = [r for r in book.get("equity") or [] if r.get("date") and r.get("equity") is not None]
    if not rows or not bench or book.get("strategy") in BENCHMARK_STRATEGIES:
        return None
    init = _initial_cash(book)
    first, last = str(rows[0]["date"]), str(rows[-1]["date"])
    before = [v for d, v in bench if d < first]
    upto = [v for d, v in bench if d <= last]
    if not upto:
        return None
    base_val = before[-1] if before else _initial_cash(book)
    bench_ret = upto[-1] / base_val - 1.0
    strat_ret = float(rows[-1]["equity"]) / init - 1.0
    return (strat_ret - bench_ret) * 100.0


def _padded_y_range(values: list[float], initial_cash: float) -> list[float]:
    if not values:
        pad = max(initial_cash * 0.02, 30_000.0)
        return [initial_cash - pad, initial_cash + pad]
    lo = min(*values, initial_cash)
    hi = max(*values, initial_cash)
    span = hi - lo
    min_span = max(initial_cash * 0.02, 30_000.0)
    if span < min_span:
        mid = (hi + lo) / 2.0
        half = min_span / 2.0
        return [mid - half, mid + half]
    pad = span * 0.12
    return [lo - pad, hi + pad]


def plot_forward_equity_comparison(all_books: list[dict[str, Any]]) -> go.Figure | None:
    """Overlay equity curves for every registered forward strategy."""
    fig = go.Figure()
    all_values: list[float] = []
    initial_cash = _initial_cash(all_books[0]) if all_books else 3_000_000.0
    plotted = 0

    for idx, b in enumerate(all_books):
        series = _equity_series(b)
        if not series["dates"]:
            continue
        plotted += 1
        strategy = str(b.get("strategy") or f"strategy_{idx}")
        label = str(b.get("label") or strategy)
        color = _strategy_color(strategy, idx)
        is_bench = strategy in BENCHMARK_STRATEGIES
        dash = "dash" if strategy == "nikkei_hold" else "dot" if strategy == "topix_hold" else "solid"
        width = 2.0 if is_bench else 2.5
        mode = "lines+markers" if len(series["dates"]) <= 20 else "lines"

        all_values.extend(series["values"])
        fig.add_trace(
            go.Scatter(
                x=series["dates"],
                y=series["values"],
                name=label,
                mode=mode,
                line=dict(color=color, width=width, dash=dash),
                marker=dict(size=5),
                customdata=list(zip(series["returns_pct"], series["positions"])),
                hovertemplate=(
                    "<b>%{fullData.name}</b><br>"
                    "評価額: ¥%{y:,.0f} (%{customdata[0]:+.2f}%) · 保有 %{customdata[1]}<extra></extra>"
                ),
            )
        )

    if plotted == 0:
        return None

    fig.add_hline(
        y=initial_cash,
        line_dash="dot",
        line_color="#64748b",
        opacity=0.75,
        annotation_text=f"初期資金 ¥{initial_cash:,.0f}",
        annotation_position="bottom right",
        annotation_font=dict(color="#94a3b8", size=11),
    )
    fig.update_layout(
        xaxis_title="観測日",
        yaxis_title="評価額（円）",
        yaxis=dict(
            tickprefix="¥",
            tickformat=",",
            range=_padded_y_range(all_values, initial_cash),
            gridcolor="rgba(148,163,184,0.15)",
        ),
        xaxis=dict(gridcolor="rgba(148,163,184,0.12)"),
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(15,23,42,0.55)",
        height=490,
        margin=dict(l=78, r=24, t=24, b=120),
        hovermode="x unified",
        legend=dict(
            orientation="h",
            yanchor="top",
            y=-0.24,
            xanchor="left",
            x=0,
            font=dict(size=11),
        ),
    )
    return fig


def plot_forward_strategy_equity(
    book: dict[str, Any],
    all_books: list[dict[str, Any]] | None = None,
    ticker_names: dict[str, str] | None = None,
) -> go.Figure | None:
    """Detailed equity curve & drawdown chart for a single forward strategy."""
    series = _equity_series(book)
    if not series["dates"]:
        return None

    strategy = str(book.get("strategy") or "")
    label = str(book.get("label") or strategy)
    init = series["initial_cash"]
    color = _strategy_color(strategy)
    mode = "lines+markers" if len(series["dates"]) <= 30 else "lines"

    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        row_heights=[0.68, 0.32],
        vertical_spacing=0.07,
    )

    all_values = list(series["values"])
    fig.add_trace(
        go.Scatter(
            x=series["dates"],
            y=series["values"],
            name=label,
            mode=mode,
            line=dict(color=color, width=2.8),
            marker=dict(size=6),
            customdata=list(zip(series["returns_pct"], series["positions"])),
            hovertemplate=(
                "<b>%{fullData.name}</b><br>"
                "評価額: ¥%{y:,.0f} (%{customdata[0]:+.2f}%) · 保有 %{customdata[1]}<extra></extra>"
            ),
        ),
        row=1,
        col=1,
    )

    # Overlay benchmark ETF accounts (excluding self) for direct comparison.
    date_set = set(series["dates"])
    for other in all_books or []:
        other_id = str(other.get("strategy") or "")
        if other_id == strategy or other_id not in BENCHMARK_STRATEGIES:
            continue
        other_series = _equity_series(other)
        aligned = [
            (d, v, r)
            for d, v, r in zip(
                other_series["dates"],
                other_series["values"],
                other_series["returns_pct"],
            )
            if d in date_set
        ]
        if not aligned:
            continue
        bx, by, br = zip(*aligned)
        all_values.extend(by)
        dash = "dash" if other_id == "nikkei_hold" else "dot"
        fig.add_trace(
            go.Scatter(
                x=list(bx),
                y=list(by),
                name=str(other.get("label") or other_id),
                mode="lines",
                line=dict(color=_strategy_color(other_id), width=1.6, dash=dash),
                customdata=list(br),
                hovertemplate=(
                    "<b>%{fullData.name}</b><br>"
                    "評価額: ¥%{y:,.0f} (%{customdata:+.2f}%)<extra></extra>"
                ),
            ),
            row=1,
            col=1,
        )

    # Annotate fill dates (buy/sell markers) along the strategy curve.
    names = ticker_names or {}
    eq_by_date = dict(zip(series["dates"], series["values"]))
    fills_by_side: dict[str, dict[str, list[str]]] = {"buy": {}, "sell": {}}
    for f in book.get("fills") or []:
        fdate = str(f.get("date") or "")
        side = str(f.get("side") or "")
        if fdate not in eq_by_date or side not in fills_by_side:
            continue
        t = str(f.get("ticker") or "")
        tlabel = _holding_label(t, names)
        detail = f"{tlabel} {float(f.get('shares') or 0):,.0f}株 @ ¥{float(f.get('price') or 0):,.1f}"
        fills_by_side[side].setdefault(fdate, []).append(detail)

    for side, marker_label, symbol, marker_color in (
        ("buy", "買い約定日", "triangle-up", "#22c55e"),
        ("sell", "売り約定日", "triangle-down", "#ef4444"),
    ):
        grouped = fills_by_side[side]
        if not grouped:
            continue
        fx = sorted(grouped.keys())
        fy = [eq_by_date[d] for d in fx]
        ftext = ["<br>".join(grouped[d]) for d in fx]
        fig.add_trace(
            go.Scatter(
                x=fx,
                y=fy,
                name=marker_label,
                mode="markers",
                marker=dict(symbol=symbol, size=10, color=marker_color, line=dict(width=1, color="#0f172a")),
                text=ftext,
                hovertemplate=f"<b>{marker_label}</b> (%{{x}})<br>%{{text}}<extra></extra>",
            ),
            row=1,
            col=1,
        )

    fig.add_hline(
        y=init,
        line_dash="dot",
        line_color="#64748b",
        opacity=0.75,
        row=1,
        col=1,
    )

    # Drawdown subplot
    fig.add_trace(
        go.Scatter(
            x=series["dates"],
            y=series["drawdowns_pct"],
            name="ドローダウン (%)",
            mode="lines",
            line=dict(color="#f97316", width=1.8),
            fill="tozeroy",
            fillcolor="rgba(249,115,22,0.18)",
            hovertemplate="ドローダウン: %{y:.2f}%<extra></extra>",
            showlegend=False,
        ),
        row=2,
        col=1,
    )
    fig.add_hline(y=0, line_dash="dot", line_color="#64748b", opacity=0.7, row=2, col=1)

    min_dd = min(series["drawdowns_pct"]) if series["drawdowns_pct"] else 0.0
    dd_floor = min(min_dd * 1.25, -2.0) if min_dd < 0 else -5.0

    fig.update_yaxes(
        title_text="評価額（円）",
        tickprefix="¥",
        tickformat=",",
        range=_padded_y_range(all_values, init),
        gridcolor="rgba(148,163,184,0.15)",
        row=1,
        col=1,
    )
    fig.update_yaxes(
        title_text="DD (%)",
        ticksuffix="%",
        range=[dd_floor, 0.5],
        gridcolor="rgba(148,163,184,0.15)",
        row=2,
        col=1,
    )
    fig.update_xaxes(gridcolor="rgba(148,163,184,0.12)")
    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(15,23,42,0.55)",
        height=460,
        margin=dict(l=78, r=24, t=48, b=36),
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.03, xanchor="left", x=0, font=dict(size=11)),
    )
    return fig


def _mini_equity_svg(book: dict[str, Any], idx: int = 0) -> str:
    """Render a lightweight responsive inline SVG equity curve for a strategy card."""
    series = _equity_series(book)
    dates = series["dates"]
    values = series["values"]
    init = series["initial_cash"]
    strategy = str(book.get("strategy") or f"strategy_{idx}")
    label = str(book.get("label") or strategy)

    if not dates:
        return (
            '<div class="muted" style="font-size:0.8rem;padding:1.25rem 0;text-align:center;">'
            f"観測開始待ち（初期資金 ¥{init:,.0f}）</div>"
        )

    width, height = 360.0, 112.0
    pad_l, pad_r, pad_t, pad_b = 8.0, 8.0, 14.0, 20.0
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b

    y_lo, y_hi = _padded_y_range(values, init)
    y_span = max(y_hi - y_lo, 1.0)

    def _x(i: int) -> float:
        if len(values) == 1:
            return pad_l + plot_w / 2.0
        return pad_l + (i / (len(values) - 1)) * plot_w

    def _y(v: float) -> float:
        return pad_t + (1.0 - (v - y_lo) / y_span) * plot_h

    last_val = values[-1]
    if last_val > init + 1e-6:
        stroke = "#22c55e"
    elif last_val < init - 1e-6:
        stroke = "#ef4444"
    else:
        stroke = _strategy_color(strategy, idx)

    grad_id = "eqg_" + re.sub(r"[^a-zA-Z0-9_-]", "_", strategy)
    pts = [(_x(i), _y(v)) for i, v in enumerate(values)]
    poly_pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    baseline_y = _y(init)
    bottom_y = pad_t + plot_h

    area_path = ""
    if len(pts) >= 2:
        area_pts = f"{pts[0][0]:.1f},{bottom_y:.1f} {poly_pts} {pts[-1][0]:.1f},{bottom_y:.1f}"
        area_path = f'<polygon points="{area_pts}" fill="url(#{grad_id})" />'

    dots = ""
    if len(pts) <= 25:
        dots = "".join(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.3" fill="{stroke}" />'
            for x, y in pts
        )
    else:
        lx, ly = pts[-1]
        dots = f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="3.0" fill="{stroke}" />'

    start_d = escape(dates[0])
    end_d = escape(dates[-1])
    hi_label = f"高 ¥{max(values):,.0f}"
    lo_label = f"安 ¥{min(values):,.0f}"

    return (
        f'<div class="equity-svg-wrap">'
        f'<svg viewBox="0 0 {int(width)} {int(height)}" role="img" aria-label="{escape(label)}の資産曲線">'
        f"<defs>"
        f'<linearGradient id="{grad_id}" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0%" stop-color="{stroke}" stop-opacity="0.28"/>'
        f'<stop offset="100%" stop-color="{stroke}" stop-opacity="0.02"/>'
        f"</linearGradient>"
        f"</defs>"
        f'<line x1="{pad_l:.1f}" y1="{baseline_y:.1f}" x2="{width - pad_r:.1f}" y2="{baseline_y:.1f}" '
        f'stroke="#64748b" stroke-width="1" stroke-dasharray="3,3" opacity="0.75" />'
        f"{area_path}"
        f'<polyline points="{poly_pts}" fill="none" stroke="{stroke}" stroke-width="2" '
        f'stroke-linejoin="round" stroke-linecap="round" />'
        f"{dots}"
        f'<text x="{pad_l:.1f}" y="10" fill="#94a3b8" font-size="9">{escape(hi_label)}</text>'
        f'<text x="{width - pad_r:.1f}" y="10" fill="#94a3b8" font-size="9" text-anchor="end">{escape(lo_label)}</text>'
        f'<text x="{pad_l:.1f}" y="{height - 4:.1f}" fill="#94a3b8" font-size="9">{start_d}</text>'
        f'<text x="{width - pad_r:.1f}" y="{height - 4:.1f}" fill="#94a3b8" font-size="9" text-anchor="end">{end_d}</text>'
        f"</svg>"
        f"</div>"
    )


def strategy_equity_grid_html(
    all_books: list[dict[str, Any]],
    *,
    depth: int = 0,
) -> str:
    """Grid of individual equity curve cards for every registered forward strategy."""
    prefix = "../" * depth
    cards: list[str] = []
    for idx, b in enumerate(all_books):
        series = _equity_series(b)
        init = series["initial_cash"]
        strategy = str(b.get("strategy") or "")
        label = str(b.get("label") or strategy)
        if series["values"]:
            last_val = series["values"][-1]
            ret_val = series["returns_pct"][-1]
            ret_cls = "positive" if ret_val > 0 else "negative" if ret_val < 0 else ""
            ret_html = f'<span class="{ret_cls}">{ret_val:+.2f}%</span>' if ret_cls else f"{ret_val:+.2f}%"
            money = f"¥{last_val:,.0f}"
            dd = series["max_dd_pct"]
            dd_str = f"{dd:.2f}%" if dd is not None else "—"
        else:
            money = f"¥{float(b.get('cash', init)):,.0f}"
            ret_html = "—（観測前）"
            dd_str = "—"

        status_ja = STATUS.get(b.get("status", ""), str(b.get("status") or ""))
        pf_str, pf_cls, pf_tip, _ = _format_profit_factor(_trade_stats(b))
        pf_val_html = f'<strong class="{pf_cls}">{pf_str}</strong>' if pf_cls else f"<strong>{pf_str}</strong>"
        sr_str, sr_cls, sr_tip, _ = _format_sharpe(series)
        sr_val_html = f'<strong class="{sr_cls}">{sr_str}</strong>' if sr_cls else f"<strong>{sr_str}</strong>"
        svg = _mini_equity_svg(b, idx)
        cards.append(
            f'<div class="equity-card" data-strategy="{escape(strategy)}">'
            f'<div class="equity-card-head">'
            f'<a href="{prefix}forward/{escape(strategy)}.html">{escape(label)}</a>'
            f'<span class="badge">{escape(status_ja)}</span>'
            f"</div>"
            f'<div class="equity-card-stats">'
            f"<span>評価額 <strong>{money}</strong> ({ret_html})</span>"
            f"<span>最大DD {dd_str}</span>"
            f'<span title="{escape(pf_tip)}">PF {pf_val_html}</span>'
            f'<span title="{escape(sr_tip)}">Sharpe {sr_val_html}</span>'
            f"<span>約定 {len(b.get('fills') or [])}件</span>"
            f"</div>"
            f"{svg}"
            f"</div>"
        )
    return f'<div class="equity-grid">{"".join(cards)}</div>'


def forward_equity_overview_html(
    depth: int = 0,
    *,
    all_books: list[dict[str, Any]] | None = None,
) -> str:
    """Combined comparison equity curve + per-strategy equity curve cards for all strategies."""
    book_list = all_books if all_books is not None else books()
    if not book_list:
        return '<p class="muted">登録済みのフォワード戦略はありません。</p>'

    fig = plot_forward_equity_comparison(book_list)
    if fig is not None:
        comp_html = fig_to_html_block(fig, include_plotlyjs="cdn", div_id="forward-equity-all")
    else:
        comp_html = '<p class="muted">観測データが蓄積されると全戦略の比較資産曲線を表示します。</p>'

    grid_html = strategy_equity_grid_html(book_list, depth=depth)
    return (
        f"<h3>全戦略の資産曲線（比較）</h3>"
        f'<p class="muted">各戦略の初期資金300万円からの評価額推移です。凡例クリックで戦略の表示切替ができます。</p>'
        f"{comp_html}"
        f"<h3>戦略別の資産曲線（全{len(book_list)}戦略）</h3>"
        f"{grid_html}"
    )


def summary_html(depth: int = 0, *, all_books: list[dict[str, Any]] | None = None) -> str:
    rows = []
    prefix = "../" * depth
    book_list = all_books if all_books is not None else books()
    vs_ma200 = _market_vs_sma200()
    bench = _benchmark_points(book_list)
    # Strategies first (best return on top), index ETF accounts last as the yardstick.
    def _sort_key(b: dict[str, Any]) -> tuple[int, float]:
        eq = b["equity"][-1]["equity"] if b.get("equity") else _initial_cash(b)
        return (1 if b.get("strategy") in BENCHMARK_STRATEGIES else 0, -float(eq))

    for b in sorted(book_list, key=_sort_key):
        series = _equity_series(b)
        eq = b["equity"][-1] if b.get("equity") else None
        ret_val = (eq["equity"] / _initial_cash(b) - 1) * 100 if eq else None
        if ret_val is None:
            ret_cell = "<td>—（観測前）</td>"
        else:
            cls = "positive" if ret_val > 0 else "negative" if ret_val < 0 else ""
            ret_cell = f'<td class="num {cls}">{ret_val:+.2f}%</td>'
        excess = _excess_vs_benchmark(b, bench)
        if excess is None:
            ex_cell = '<td class="num muted">—</td>'
        else:
            cls = "positive" if excess > 0 else "negative" if excess < 0 else ""
            ex_cell = f'<td class="num {cls}">{excess:+.2f}pt</td>'
        money = f"¥{(eq['equity'] if eq else b['cash']):,.0f}"
        dd = f"{series['max_dd_pct']:.2f}%" if series["max_dd_pct"] is not None else "—"
        pf_str, pf_cls, pf_tip, _ = _format_profit_factor(_trade_stats(b))
        pf_cell = f'<td class="num {pf_cls}" title="{escape(pf_tip)}">{pf_str}</td>'
        sr_str, sr_cls, sr_tip, _ = _format_sharpe(series)
        sr_cell = f'<td class="num {sr_cls}" title="{escape(sr_tip)}">{sr_str}</td>'
        is_bench = b.get("strategy") in BENCHMARK_STRATEGIES
        row_cls = ' class="bench-row"' if is_bench else ""
        badge = ' <span class="badge">基準</span>' if is_bench else ""
        rows.append(
            f"<tr{row_cls}><td class=\"sticky-col\"><a href='{prefix}forward/{b['strategy']}.html'>{escape(b['label'])}</a>"
            f"{badge}</td>"
            f"{ret_cell}{ex_cell}<td class=\"num\">{money}</td>"
            f"<td>{escape(_activity_note(b, vs_ma200))}</td>"
            f"<td class=\"num\">{dd}</td>{pf_cell}{sr_cell}"
            f"<td class=\"num\">{len(b['fills'])}</td>"
            f"<td>{escape(STATUS.get(b['status'], b['status']))}</td>"
            f"<td>{escape(b['start_date'])}</td>"
            f"<td>{escape(b['last_session'] or '—')}</td></tr>"
        )
    return (
        market_note_html(vs_ma200)
        + '<div class="table-scroll"><table class="data-table"><thead><tr>'
        '<th class="sticky-col">戦略</th><th class="num">リターン</th>'
        '<th class="num" title="同じ期間の日経225 ETF保有口座とのリターン差（ポイント）">日経ETF比</th>'
        '<th class="num">評価額</th><th>いまの状態</th>'
        '<th class="num">最大DD</th>'
        '<th title="プロフィットファクター（確定決済の総利益 ÷ 総損失。決済なしは —、損失0は ∞）">PF</th>'
        f'<th title="シャープレシオ（日次評価額リターン・年率換算√252・無リスク金利0%。{SHARPE_MIN_DAYS}日未満は —）">Sharpe</th>'
        "<th>約定</th><th>状態</th><th>登録日</th><th>最終観測日</th>"
        "</tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>"
        '<p class="muted small-note">'
        "並びは評価額の高い順（指数ETF口座は比較用に最下段）。スマホでは表を横にスクロールできます。"
        "日経ETF比＝同じ観測期間の日経225 ETF保有口座とのリターン差。"
        "PF＝確定決済の総利益÷総損失（決済なしは —、損失0で利益のみは ∞）。"
        f"Sharpe＝日次評価額リターンの年率換算（√252、無リスク金利0%）。観測{SHARPE_MIN_DAYS}日未満は数値が極端になるため —。</p>"
    )


def _strategy_metrics_html(book: dict[str, Any]) -> str:
    series = _equity_series(book)
    init = series["initial_cash"]
    if series["values"]:
        last_val = series["values"][-1]
        ret_val = series["returns_pct"][-1]
        ret_cls = " positive" if ret_val > 0 else " negative" if ret_val < 0 else ""
        ret_str = f"{ret_val:+.2f}%"
        dd_str = f"{series['max_dd_pct']:.2f}%" if series["max_dd_pct"] is not None else "—"
    else:
        last_val = float(book.get("cash", init))
        ret_cls = ""
        ret_str = "—（観測前）"
        dd_str = "—"

    stats = _trade_stats(book)
    pf_str, pf_cls, pf_tip, pf_sub = _format_profit_factor(stats)
    pf_metric_cls = f" {pf_cls}" if pf_cls else ""
    sr_str, sr_cls, sr_tip, sr_sub = _format_sharpe(series)
    sr_metric_cls = f" {sr_cls}" if sr_cls else ""
    cash_val = float(book.get("cash", 0.0))
    n_pos = len(book.get("positions") or {})
    n_fills = len(book.get("fills") or [])
    return f"""
    <div class="metrics">
      <div class="metric"><label>評価額</label><value>¥{last_val:,.0f}</value></div>
      <div class="metric{ret_cls}"><label>リターン</label><value>{ret_str}</value></div>
      <div class="metric"><label>最大DD</label><value>{dd_str}</value></div>
      <div class="metric{pf_metric_cls}" title="{escape(pf_tip)}"><label>PF</label><value>{pf_str}</value><small>{escape(pf_sub)}</small></div>
      <div class="metric{sr_metric_cls}" title="{escape(sr_tip)}"><label>Sharpe</label><value>{sr_str}</value><small>{escape(sr_sub)}</small></div>
      <div class="metric"><label>保有銘柄数</label><value>{n_pos}</value></div>
      <div class="metric"><label>約定件数</label><value>{n_fills}</value></div>
      <div class="metric"><label>現金</label><value>¥{cash_val:,.0f}</value></div>
    </div>
    """


def export_forward_pages(out: Path) -> None:
    directory = out / "forward"
    directory.mkdir(parents=True, exist_ok=True)
    selection = json.loads(Path("config/forward/selection.json").read_text(encoding="utf-8"))
    ticker_names = _load_ticker_names()
    all_books = books()

    for b in all_books:
        evidence = selection["strategies"].get(b["strategy"])
        rationale = ""
        if evidence:
            rationale = (
                f"<section><h2>追加した根拠（過去の参考検証）</h2>"
                f"<p class=\"muted\">フォワードテストは過去の研究成績（バイアスあり）に基づき開始されたため、参考値です。<a href=\"../research/index.html\">正しい方法による検証結果を見る →</a></p>"
                f"<p>{escape(selection['period'])}：リターン {evidence['return_pct']:+.2f}%、"
                f"最大下落 {evidence['max_dd_pct']:.2f}%、決済 {evidence['closed_trades']}件。"
                f"未解決の企業行動・期末評価フラグなし。</p>"
                f"<p>広範囲の検証でプラスを残した、DUKEと異なる反発型の候補です。"
                f"{escape(selection['note'])} この数値をフォワード成績には加算しません。</p></section>"
            )
        else:
            rationale = '<p class="muted">本検証は研究目的で、投資助言ではありません。<a href="../research/index.html">正しい方法による検証結果を見る →</a></p>'

        fig = plot_forward_strategy_equity(b, all_books=all_books, ticker_names=ticker_names)
        if fig is not None:
            div_id = "equity-curve-" + re.sub(r"[^a-zA-Z0-9_-]", "_", str(b["strategy"]))
            equity_section = (
                f'<section id="equity-curve"><h2>資産曲線 &amp; ドローダウン</h2>'
                f'<p class="muted">初期資金 ¥{_initial_cash(b):,.0f} からの評価額推移とピークからの下落率です。'
                f"比較用に指数ETF保有を点線で重ねています。</p>"
                f"{fig_to_html_block(fig, include_plotlyjs='cdn', div_id=div_id)}"
                f"</section>"
            )
        else:
            equity_section = (
                f'<section id="equity-curve"><h2>資産曲線 &amp; ドローダウン</h2>'
                f'<p class="muted">観測データがまだありません（初期資金 ¥{_initial_cash(b):,.0f}）。'
                f"登録後の取引日が記録されると資産曲線を表示します。</p></section>"
            )

        def _fill_pnl_cell(fill: dict[str, Any]) -> str:
            if fill.get("side") != "sell" or fill.get("pnl") is None:
                return '<td class="muted">—</td>'
            pnl = float(fill["pnl"])
            cls = "positive" if pnl > 0 else "negative" if pnl < 0 else ""
            return f'<td class="{cls}">{pnl:+,.0f}円</td>' if cls else f"<td>{pnl:+,.0f}円</td>"

        fills = "".join(
            f"<tr><td>{escape(f['date'])}</td>"
            f"<td>{yahoo_jp_anchor(f['ticker'], label=_holding_label(f['ticker'], ticker_names))}</td>"
            f"<td>{_KIND_LABELS.get(str(f.get('strategy_kind')), '—')}</td>"
            f"<td>{'買い' if f['side'] == 'buy' else '売り'}</td>"
            f"<td>{f['shares']:,.0f}</td><td>{f['price']:,.2f}</td><td>{f['fee']:,.2f}</td>"
            f"{_fill_pnl_cell(f)}</tr>"
            for f in reversed(b["fills"])
        )
        pending = (
            "".join(
                f"<li>{yahoo_jp_anchor(o['ticker'], label=_holding_label(o['ticker'], ticker_names))}："
                f"{'買い' if o['side'] == 'buy' else '売り'} {o['shares']:,.0f}株／口（判断日 {escape(o['signal_date'])}）</li>"
                for o in b["pending"]
            )
            or "<li>注文なし</li>"
        )
        held = (
            "".join(
                f"<li>{yahoo_jp_anchor(t, label=_holding_label(t, ticker_names))}："
                f"{_KIND_LABELS.get(str(p.get('kind')), '')} "
                f"{p['shares']:,.0f}株／口・評価単価 {p['mark']:,.2f}円</li>"
                for t, p in b["positions"].items()
            )
            or "<li>保有なし</li>"
        )
        issues = "".join(
            f"<li>{escape(i['date'])} {escape(i['ticker'])}：{escape(i['reason'])}</li>"
            for i in b["issues"]
        )
        if b["strategy"] == "bnf_deep_kairi_20":
            duke_rule = (
                "国内普通株のうち、直近の月末時点で過去20営業日の売買代金平均が上位300の銘柄を対象にします。"
                "終値が25日移動平均（当日を含む）の80%以下、つまり乖離率−20%以下になった銘柄を、乖離が深い順に翌営業日の寄りで買います。"
                "最大5銘柄・1銘柄20%・100株単位で、業種の上限と損切りはありません。"
            )
            reversion_rule = (
                "終値が25日移動平均以上に戻ったら翌寄りで売却し、戻らなくても保有10取引日で翌寄りに売却します。"
                "2026-12-05の事前登録一括検証（docs/strategy_batch_2026-12-05.md）で全基準を満たした唯一の案を、ルールを凍結して登録したものです。"
                "研究の検証では10日目の引けで売っていたため、ここでは半日遅く売る点だけが異なります。"
            )
        elif b["strategy"] in REGIME_SWITCHES:
            market_sma = REGIME_SWITCHES[b["strategy"]]
            duke_rule = (
                f"日経225 ETFが{market_sma}日線より上のときだけ、DUKE第2ステージで買います。"
                "財務条件は使わず、持ち合い後の52週高値突破・前日の出来高増・売買代金5億円以上を条件にします。"
                "最大5銘柄、1銘柄20%を5分割、同業種2銘柄まで。損切り線または252取引日で売却します。"
            )
            reversion_rule = (
                f"日経225 ETFが{market_sma}日線より下のときだけ、終値が前日時点の20日ボリンジャーバンド下限（−2σ）以下、"
                "前日のRSI14が30以下の銘柄を買います。最大5銘柄、1銘柄20%を一括購入し、前日時点のATR14の2倍で損切り、"
                f"120取引日で売却します。固定利確はありません。地合いが変わったら翌始値で売却し、{market_sma}日線が不明または同値の日は現金とします。"
            )
        else:
            duke_rule = (
                "DUKEは日経225 ETFが200日線より上のとき、移動平均線が上昇基調の銘柄から、"
                "持ち合い後の52週高値突破・前日の出来高増・売買代金5億円以上を選びます。"
                "利益がある場合に分割して追加し、損切り線または252取引日で売却します。"
            )
            reversion_rule = (
                "BB下限＋RSIは終値が前日時点の20日ボリンジャーバンド下限（−2σ）以下、前日のRSI14が30以下で購入候補。"
                "RSI回復は前々日から前日にRSI14が35を上抜き、当日終値が前日時点の200日EMAより上の銘柄を選びます。"
                "RSIは単純平均式です。両戦略とも日経225 ETFが200日線より上・売買代金5億円以上が条件。"
                "最大5銘柄・同業種2銘柄・100株単位・1銘柄20%を一括購入。追加購入・固定利確なし、"
                "前日時点のATR14の2倍で損切り、最大120取引日で売却します。"
            )

        body = f"""{_strategy_metrics_html(b)}
        {equity_section}
        <section><h2>{escape(b['label'])}</h2><p>登録日：{escape(b['start_date'])}。状態：{escape(STATUS.get(b['status'], b['status']))}</p>
        <p>登録後の取引日から判断を記録し、保存した注文を次の取引日の始値で仮想約定します。初期資金は各300万円。過去の研究リターンを引き継ぎません。</p>
        {summary_html(1, all_books=all_books)}</section>{rationale}<section><h2>売買条件</h2><p>DUKEは財務条件なし・第2ステージ・最大5銘柄・1銘柄20%を5分割・同業種2銘柄まで・100株単位。日経225とTOPIXは各ETFを10口単位で購入して保有します。全口座で配当・分配金を除いた価格ベースの成績です。</p>
        <p>片道費用0.105%・滑り0.03%。日足による約定推定で、実際の約定記録ではありません。分割は保存データで調整し、欠損や不明な大幅変動が出た口座は要確認として停止します。</p>
        <p>{escape(duke_rule)}</p>
        <p>{escape(reversion_rule)}</p>
        <p>個別株3戦略の対象は登録時の国内株一覧全件。毎回の取得率が95%未満なら新規注文を停止します。長期参考比較とは数量・配当調整の条件が異なり、実用的な条件での再検証です。</p></section>
        <section><h2>保有</h2><ul>{held}</ul><h2>次回の注文</h2><ul>{pending}</ul></section>
        <section><h2>約定記録</h2><div style="overflow-x:auto"><table><thead><tr><th>日付</th><th>銘柄</th><th>戦略種別</th><th>売買</th><th>数量</th><th>価格</th><th>費用</th><th>確定損益</th></tr></thead><tbody>{fills or '<tr><td colspan="8">まだ約定はありません</td></tr>'}</tbody></table></div></section>
        <section><h2>確認が必要な事項</h2><ul>{issues or '<li>記録された停止理由はありません。企業行動を完全に検証したことを意味しません。</li>'}</ul></section>
        <p><a href="{b['strategy']}.json">判断・注文・約定の記録</a></p>"""
        (directory / f"{b['strategy']}.json").write_text(
            json.dumps(b, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (directory / f"{b['strategy']}.html").write_text(
            wrap_page(
                title="フォワードテスト — " + b["label"],
                subtitle="日々の判断と仮想約定を保存",
                body=body,
                generated=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                nav_active="paper",
                depth=1,
            ),
            encoding="utf-8",
        )
