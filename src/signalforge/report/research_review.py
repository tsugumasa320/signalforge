"""Publish only the current audited snapshot; never rank legacy experiment data."""
from __future__ import annotations

from datetime import datetime, timezone
from html import escape
import json
import math
from pathlib import Path
from typing import Any

import plotly.graph_objects as go

from signalforge.report.static_html import fig_to_html_block, wrap_page

SNAPSHOT = Path("data/published/research_review.json")
LABELS = {
    "duke_stage2": "DUKE 第2ステージ・5分割",
    "13210": "日経225 ETF保有",
    "13060": "TOPIX ETF保有",
    "pullback": "移動平均の押し目",
    "donchian20": "20日ドンチャン",
    "smooth_donchian": "改良ドンチャン",
}

EXIT_SHORT_LABELS = {
    "no_fixed_target": "固定利食いなし",
    "middle_band": "20日線回復",
    "rsi_cross_50": "RSI50上抜け",
    "take_profit_1atr": "+1ATR利食い",
    "take_profit_2atr": "+2ATR利食い",
}

STRATEGY_COLORS = {
    "duke_stage2": "#38bdf8",
    "bb_rsi_120": "#a855f7",
    "rsi_recovery_120": "#f472b6",
    "switch": "#22c55e",
    "1321_buy_hold": "#94a3b8",
    "13210": "#94a3b8",
    "13060": "#cbd5e1",
    "pullback": "#f59e0b",
    "donchian20": "#ef4444",
    "smooth_donchian": "#fb7185",
}

_DARK_LAYOUT: dict[str, Any] = {
    "template": "plotly_dark",
    "paper_bgcolor": "rgba(0,0,0,0)",
    "plot_bgcolor": "rgba(15,23,42,0.55)",
    "font": {"color": "#e2e8f0", "size": 12},
}


class _PlotlyLoader:
    """Emit Plotly CDN script tag exactly once across all charts on the page."""

    def __init__(self) -> None:
        self._loaded = False

    def render(self, fig: go.Figure, *, div_id: str) -> str:
        include: bool | str = False if self._loaded else "cdn"
        self._loaded = True
        return fig_to_html_block(fig, include_plotlyjs=include, div_id=div_id)


def load_review() -> dict[str, Any]:
    doc = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    if doc.get("schema_version") != 1:
        raise ValueError("Unsupported research review schema version")
    return doc


def _calmar(cagr_pct: float | None, max_dd_pct: float | None) -> float | None:
    if cagr_pct is None or max_dd_pct is None:
        return None
    dd = abs(float(max_dd_pct))
    if not math.isfinite(dd) or dd <= 1e-9 or not math.isfinite(float(cagr_pct)):
        return None
    return float(cagr_pct) / dd


def _fmt_ratio(value: float | None) -> str:
    if value is None:
        return "—"
    if math.isinf(value):
        return "∞"
    if not math.isfinite(value):
        return "—"
    return f"{value:.2f}"


def _fmt_pct(value: float | None, *, signed: bool = True) -> str:
    if value is None or not math.isfinite(float(value)):
        return "—"
    return f"{float(value):+.2f}%" if signed else f"{float(value):.2f}%"


def _ratio_cls(value: float | None, *, threshold: float = 0.0) -> str:
    if value is None or (not math.isfinite(value) and not math.isinf(value)):
        return ""
    if value > threshold:
        return "positive"
    if value < threshold:
        return "negative"
    return ""


def _compute_sharpe(returns_pct: list[float]) -> float | None:
    """Annualized Sharpe ratio from daily return series in percent (rf=0, ddof=1, sqrt(252))."""
    if len(returns_pct) < 2:
        return None
    decimals = [float(r) / 100.0 for r in returns_pct if math.isfinite(float(r))]
    if len(decimals) < 2:
        return None
    mean = sum(decimals) / len(decimals)
    var = sum((r - mean) ** 2 for r in decimals) / (len(decimals) - 1)
    std = math.sqrt(var)
    if not math.isfinite(std) or std <= 1e-12:
        return None
    return (mean / std) * math.sqrt(252.0)


def _metric_from_row(row: dict[str, Any], key: str) -> float | None:
    val = row.get(key)
    if val is None:
        return None
    try:
        num = float(val)
        return num if (math.isfinite(num) or math.isinf(num)) else None
    except (TypeError, ValueError):
        return None


def _build_kpi_cards(doc: dict[str, Any]) -> str:
    matched = doc.get("matched_comparison") or {}
    whole = matched.get("whole_period") or {}
    sw = whole.get("switch") or {}
    bh = whole.get("1321_buy_hold") or {}
    sessions = matched.get("sessions") or {}
    bear_sample = (doc.get("bear_market") or {}).get("sample") or {}
    period = doc.get("period") or {}

    cards: list[str] = []
    if period:
        cards.append(
            '<div class="metric">'
            "<label>検証期間 / 対象</label>"
            f"<value>{doc.get('stock_count', 0):,}銘柄</value>"
            f"<small>{escape(str(period.get('start', '')))}〜{escape(str(period.get('end', '')))}</small>"
            "</div>"
        )
    if sw and bh:
        diff = float(sw["return_pct"]) - float(bh["return_pct"])
        cls = "positive" if diff > 0 else "negative"
        cards.append(
            f'<div class="metric {cls}">'
            "<label>地合い切替 SMA200</label>"
            f"<value>{sw['return_pct']:+.1f}%</value>"
            f"<small>1321比 {diff:+.1f}pt（通常コスト）</small>"
            "</div>"
        )
    bull_n = int(sessions.get("bull_sessions") or 0)
    bear_n = int(sessions.get("bear_sessions") or 0)
    total_n = bull_n + bear_n
    if total_n > 0:
        cards.append(
            '<div class="metric">'
            "<label>地合い比率（200日線）</label>"
            f"<value>{bull_n / total_n * 100:.0f}% / {bear_n / total_n * 100:.0f}%</value>"
            f"<small>上昇 {bull_n:,}日 ・ 下落 {bear_n:,}日</small>"
            "</div>"
        )
    ep_total = int(bear_sample.get("episodes_20plus_sessions") or 0)
    ep_win = int(bear_sample.get("bb_episodes_beating_1321") or 0)
    ep_pos = int(bear_sample.get("bb_profitable_episodes") or 0)
    if ep_total > 0:
        cards.append(
            '<div class="metric">'
            "<label>下落20日+区間 BB勝率</label>"
            f"<value>{ep_win} / {ep_total}回</value>"
            f"<small>プラス {ep_pos}回 ・ 対1321勝ち {ep_win}回</small>"
            "</div>"
        )
    cards.append(
        '<div class="metric">'
        "<label>採用判断</label>"
        "<value>保留</value>"
        "<small>後半劣後・コスト耐性確認中</small>"
        "</div>"
    )
    return f'<div class="metrics">{"".join(cards)}</div>'


def _build_regime_ratio_chart(
    matched_comparison: dict[str, Any],
    loader: _PlotlyLoader,
) -> str:
    sessions = (matched_comparison or {}).get("sessions") or {}
    bull_n = int(sessions.get("bull_sessions") or 0)
    bear_n = int(sessions.get("bear_sessions") or 0)
    total = bull_n + bear_n
    if total <= 0:
        return ""

    bull_pct = bull_n / total * 100.0
    bear_pct = bear_n / total * 100.0
    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            name=f"上昇局面（1321 > SMA200）",
            y=["全検証期間"],
            x=[bull_pct],
            orientation="h",
            marker=dict(color="#38bdf8"),
            text=[f"上昇 {bull_n:,}日 ({bull_pct:.1f}%)"],
            textposition="inside",
            insidetextanchor="middle",
            hovertemplate=f"上昇局面: {bull_n:,}営業日 ({bull_pct:.1f}%)<extra></extra>",
        )
    )
    fig.add_trace(
        go.Bar(
            name="下落局面（1321 < SMA200）",
            y=["全検証期間"],
            x=[bear_pct],
            orientation="h",
            marker=dict(color="#a855f7"),
            text=[f"下落 {bear_n:,}日 ({bear_pct:.1f}%)"],
            textposition="inside",
            insidetextanchor="middle",
            hovertemplate=f"下落局面: {bear_n:,}営業日 ({bear_pct:.1f}%)<extra></extra>",
        )
    )
    fig.update_layout(
        **_DARK_LAYOUT,
        title="検証期間の地合い構成（全2,603営業日のうち約73%が上昇相場）",
        barmode="stack",
        xaxis=dict(range=[0, 100], ticksuffix="%", showgrid=False),
        yaxis=dict(showticklabels=False),
        height=135,
        margin=dict(l=16, r=16, t=40, b=28),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    return loader.render(fig, div_id="research-regime-ratio-chart")


def _build_long_results_chart(
    rows: list[dict[str, Any]],
    labels: dict[str, str],
    loader: _PlotlyLoader,
) -> str:
    """Build dark-theme grouped bar chart of cumulative return vs max drawdown."""
    if not rows:
        return ""

    names = [labels.get(r.get("case", r["strategy"]), r["strategy"]) for r in rows]
    returns = [float(r["return_pct"]) for r in rows]
    drawdowns = [float(r["max_dd_pct"]) for r in rows]
    bar_colors = [
        STRATEGY_COLORS.get(str(r.get("strategy", "")), "#38bdf8")
        for r in rows
    ]

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            name="累積リターン (%)",
            x=names,
            y=returns,
            marker=dict(color=bar_colors),
            text=[f"{v:+.1f}%" for v in returns],
            textposition="outside",
            hovertemplate="%{x}<br>累積リターン: %{y:+.2f}%<extra></extra>",
        )
    )
    fig.add_trace(
        go.Bar(
            name="最大下落率 (%)",
            x=names,
            y=drawdowns,
            marker=dict(color="rgba(239, 68, 68, 0.55)", line=dict(color="#ef4444", width=1)),
            text=[f"{v:.1f}%" for v in drawdowns],
            textposition="outside",
            hovertemplate="%{x}<br>最大下落率: %{y:.2f}%<extra></extra>",
        )
    )
    fig.add_hline(y=0, line_color="rgba(148,163,184,0.4)", line_width=1)
    fig.update_layout(
        **_DARK_LAYOUT,
        title="長期戦略比較（累積リターン vs 最大下落率）",
        barmode="group",
        xaxis=dict(gridcolor="rgba(148,163,184,0.12)"),
        yaxis=dict(title="%", gridcolor="rgba(148,163,184,0.15)"),
        height=400,
        margin=dict(l=64, r=24, t=52, b=80),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    return loader.render(fig, div_id="research-long-chart")


def _build_risk_return_scatter(
    long_results: list[dict[str, Any]],
    matched_comparison: dict[str, Any],
    labels: dict[str, str],
    loader: _PlotlyLoader,
) -> str:
    """Scatter of Max Drawdown (x, right = smaller drawdown) vs CAGR (y, up = higher return)."""
    points: list[dict[str, Any]] = []
    bench_x: float | None = None
    bench_y: float | None = None

    text_positions = {
        "duke_stage2": "top center",
        "switch": "middle right",
        "13210": "middle left",
        "13060": "bottom left",
        "pullback": "top center",
        "donchian20": "top right",
        "smooth_donchian": "bottom right",
    }

    for r in long_results or []:
        key = str(r.get("strategy", ""))
        x_val = float(r["max_dd_pct"])
        y_val = float(r["cagr_pct"])
        if key == "13210":
            bench_x, bench_y = x_val, y_val
        points.append(
            {
                "name": labels.get(key, key),
                "x": x_val,
                "y": y_val,
                "ret": float(r["return_pct"]),
                "calmar": _calmar(y_val, x_val),
                "color": STRATEGY_COLORS.get(key, "#38bdf8"),
                "symbol": "diamond" if key in ("13210", "13060") else "circle",
                "textpos": text_positions.get(key, "top center"),
            }
        )

    sw = ((matched_comparison or {}).get("whole_period") or {}).get("switch")
    if sw and sw.get("cagr_pct") is not None and sw.get("max_dd_pct") is not None:
        x_val = float(sw["max_dd_pct"])
        y_val = float(sw["cagr_pct"])
        points.append(
            {
                "name": "地合い切替 SMA200",
                "x": x_val,
                "y": y_val,
                "ret": float(sw["return_pct"]),
                "calmar": _calmar(y_val, x_val),
                "color": STRATEGY_COLORS["switch"],
                "symbol": "star",
                "textpos": text_positions["switch"],
            }
        )

    if not points:
        return ""

    fig = go.Figure()
    for pt in points:
        calmar_str = _fmt_ratio(pt["calmar"])
        fig.add_trace(
            go.Scatter(
                x=[pt["x"]],
                y=[pt["y"]],
                mode="markers+text",
                name=pt["name"],
                text=[f" {pt['name']} "],
                textposition=pt["textpos"],
                marker=dict(
                    size=15 if pt["symbol"] == "star" else 12,
                    color=pt["color"],
                    symbol=pt["symbol"],
                    line=dict(color="#0f172a", width=1.5),
                ),
                hovertemplate=(
                    f"<b>{escape(pt['name'])}</b><br>"
                    f"年率 (CAGR): {pt['y']:+.2f}%<br>"
                    f"最大下落率: {pt['x']:.2f}%<br>"
                    f"累積リターン: {pt['ret']:+.2f}%<br>"
                    f"カルマー比: {calmar_str}<extra></extra>"
                ),
            )
        )

    if bench_x is not None and bench_y is not None:
        fig.add_vline(
            x=bench_x,
            line_dash="dot",
            line_color="rgba(148,163,184,0.45)",
            annotation_text="1321 最大DD",
            annotation_position="bottom left",
        )
        fig.add_hline(
            y=bench_y,
            line_dash="dot",
            line_color="rgba(148,163,184,0.45)",
            annotation_text="1321 年率",
            annotation_position="top left",
        )
    fig.add_hline(y=0, line_color="rgba(148,163,184,0.3)", line_width=1)
    fig.update_layout(
        **_DARK_LAYOUT,
        title="リスク・リターン配置図（右上ほど高年率・低ドローダウン）",
        xaxis=dict(
            title="最大下落率 (%)  ← リスク大 ｜ リスク小 →",
            gridcolor="rgba(148,163,184,0.15)",
            range=[-104, 6],
        ),
        yaxis=dict(
            title="年率リターン CAGR (%)",
            gridcolor="rgba(148,163,184,0.15)",
            range=[-26, 24],
        ),
        height=420,
        margin=dict(l=64, r=24, t=52, b=56),
        showlegend=False,
    )
    return loader.render(fig, div_id="research-risk-return-chart")


def _build_equity_curve_chart(
    matched_comparison: dict[str, Any],
    loader: _PlotlyLoader,
) -> str:
    """Build equity trajectory chart.

    Uses full daily/periodic ``equity_curves`` series when present in the snapshot;
    otherwise plots milestone equity progression (initial -> 2016-2020 -> 2026-08)
    for switch vs 1321 buy-and-hold.
    """
    if not matched_comparison:
        return ""

    equity_curves = matched_comparison.get("equity_curves") or {}
    whole_period = matched_comparison.get("whole_period") or {}
    period_splits = matched_comparison.get("period_splits") or []
    account = matched_comparison.get("account") or {}
    initial_cash = float(account.get("initial_cash") or 3_000_000.0)
    period = matched_comparison.get("period") or {}
    start_label = str(period.get("start") or "2016-01-04")
    end_label = str(period.get("end") or "2026-08-28")

    fig = go.Figure()

    if equity_curves:
        for key, series in equity_curves.items():
            dates = series.get("dates") or []
            values = series.get("values") or []
            if not dates or not values:
                continue
            label = str(series.get("label") or key)
            color = STRATEGY_COLORS.get(key, "#38bdf8")
            dash = "dot" if "1321" in key else "solid"
            fig.add_trace(
                go.Scatter(
                    x=dates,
                    y=values,
                    mode="lines",
                    name=label,
                    line=dict(color=color, width=2.4, dash=dash),
                    hovertemplate=f"{escape(label)}<br>%{{x}}: ¥%{{y:,.0f}}<extra></extra>",
                )
            )
        title = "資産曲線（初期300万円からの評価額推移）"
    else:
        split_2016_2020 = next(
            (row for row in period_splits if row.get("window") == "2016_2020"),
            None,
        )
        sw_final = (whole_period.get("switch") or {}).get("final_equity")
        bh_final = (whole_period.get("1321_buy_hold") or {}).get("final_equity")
        if sw_final is None and bh_final is None:
            return ""

        x_points = [start_label]
        sw_y = [initial_cash]
        bh_y = [initial_cash]
        if split_2016_2020:
            x_points.append("2020-12-30（前半期末）")
            sw_y.append(float(split_2016_2020["switch"]["final_equity"]))
            bh_y.append(float(split_2016_2020["1321_buy_hold"]["final_equity"]))
        x_points.append(f"{end_label}（期末）")
        if sw_final is not None:
            sw_y.append(float(sw_final))
        if bh_final is not None:
            bh_y.append(float(bh_final))

        if len(sw_y) == len(x_points):
            fig.add_trace(
                go.Scatter(
                    x=x_points,
                    y=sw_y,
                    mode="lines+markers+text",
                    name="上昇DUKE・下落BB＋RSI切替",
                    line=dict(color=STRATEGY_COLORS["switch"], width=3),
                    marker=dict(size=9),
                    text=[f"¥{v/1e4:,.0f}万" for v in sw_y],
                    textposition="top center",
                    hovertemplate="地合い切替<br>%{x}: ¥%{y:,.0f}<extra></extra>",
                )
            )
        if len(bh_y) == len(x_points):
            fig.add_trace(
                go.Scatter(
                    x=x_points,
                    y=bh_y,
                    mode="lines+markers+text",
                    name="1321買い持ち",
                    line=dict(color=STRATEGY_COLORS["1321_buy_hold"], width=2.5, dash="dot"),
                    marker=dict(size=8),
                    text=[f"¥{v/1e4:,.0f}万" for v in bh_y],
                    textposition="bottom center",
                    hovertemplate="1321買い持ち<br>%{x}: ¥%{y:,.0f}<extra></extra>",
                )
            )
        title = "資産推移マイルストーン（初期300万円 → 前半期末 → 全期間期末）"

    fig.add_hline(
        y=initial_cash,
        line_dash="dash",
        line_color="rgba(148,163,184,0.35)",
        annotation_text="初期300万円",
        annotation_position="bottom right",
    )
    fig.update_layout(
        **_DARK_LAYOUT,
        title=title,
        xaxis=dict(gridcolor="rgba(148,163,184,0.12)"),
        yaxis=dict(
            title="評価額 (円)",
            tickformat=",.0f",
            tickprefix="¥",
            gridcolor="rgba(148,163,184,0.15)",
        ),
        height=390,
        margin=dict(l=88, r=24, t=52, b=52),
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
    )
    return loader.render(fig, div_id="research-equity-chart")


def _build_regime_leaders_chart(
    matched_comparison: dict[str, Any],
    loader: _PlotlyLoader,
) -> str:
    """Compare bull/bear regime strategies against same-regime 1321 benchmark."""
    leaders = (matched_comparison or {}).get("regime_leaders") or []
    if not leaders:
        return ""

    categories = [f"{r['regime']}\n({r['strategy']})" for r in leaders]
    strat_ret = [float(r["return_pct"]) for r in leaders]
    bench_ret = [float((r.get("benchmark") or {}).get("return_pct", 0.0)) for r in leaders]
    strat_dd = [float(r["max_dd_pct"]) for r in leaders]
    bench_dd = [float((r.get("benchmark") or {}).get("max_dd_pct", 0.0)) for r in leaders]

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            name="戦略（累積リターン）",
            x=categories,
            y=strat_ret,
            marker=dict(color=["#38bdf8", "#a855f7"][: len(categories)]),
            text=[f"{v:+.1f}%" for v in strat_ret],
            textposition="outside",
            hovertemplate="%{x}<br>戦略リターン: %{y:+.2f}%<extra></extra>",
        )
    )
    fig.add_trace(
        go.Bar(
            name="同局面の1321保有",
            x=categories,
            y=bench_ret,
            marker=dict(color="#94a3b8"),
            text=[f"{v:+.1f}%" for v in bench_ret],
            textposition="outside",
            hovertemplate="%{x}<br>1321保有: %{y:+.2f}%<extra></extra>",
        )
    )
    fig.add_trace(
        go.Bar(
            name="戦略 最大下落率",
            x=categories,
            y=strat_dd,
            marker=dict(color="rgba(239, 68, 68, 0.55)", line=dict(color="#ef4444", width=1)),
            text=[f"{v:.1f}%" for v in strat_dd],
            textposition="outside",
            hovertemplate="%{x}<br>戦略最大DD: %{y:.2f}%<extra></extra>",
        )
    )
    fig.add_trace(
        go.Bar(
            name="1321 最大下落率",
            x=categories,
            y=bench_dd,
            marker=dict(color="rgba(148, 163, 184, 0.3)", line=dict(color="#94a3b8", width=1)),
            text=[f"{v:.1f}%" for v in bench_dd],
            textposition="outside",
            hovertemplate="%{x}<br>1321最大DD: %{y:.2f}%<extra></extra>",
        )
    )
    fig.add_hline(y=0, line_color="rgba(148,163,184,0.4)", line_width=1)
    fig.update_layout(
        **_DARK_LAYOUT,
        title="局面別の成績比較（上昇・下落とも1321を上回る）",
        barmode="group",
        xaxis=dict(gridcolor="rgba(148,163,184,0.12)"),
        yaxis=dict(title="%", gridcolor="rgba(148,163,184,0.15)"),
        height=370,
        margin=dict(l=56, r=20, t=52, b=56),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
    )
    return loader.render(fig, div_id="research-regime-leaders-chart")


def _build_period_splits_chart(
    matched_comparison: dict[str, Any],
    loader: _PlotlyLoader,
) -> str:
    """Compare 2016-2020 vs 2021-2026 performance of switch vs 1321 buy-and-hold."""
    splits = (matched_comparison or {}).get("period_splits") or []
    if not splits:
        return ""

    window_labels = {
        "2016_2020": "前半 2016〜2020",
        "2021_2026": "後半 2021〜2026年8月",
    }
    x_labels = [window_labels.get(str(r["window"]), str(r["window"])) for r in splits]
    sw_vals = [float(r["switch"]["return_pct"]) for r in splits]
    bh_vals = [float(r["1321_buy_hold"]["return_pct"]) for r in splits]
    diffs = [s - b for s, b in zip(sw_vals, bh_vals)]

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            name="地合い切替 SMA200",
            x=x_labels,
            y=sw_vals,
            marker=dict(color=STRATEGY_COLORS["switch"]),
            text=[f"{v:+.1f}%<br>({d:+.1f}pt)" for v, d in zip(sw_vals, diffs)],
            textposition="outside",
            hovertemplate="%{x}<br>地合い切替: %{y:+.2f}%<extra></extra>",
        )
    )
    fig.add_trace(
        go.Bar(
            name="1321買い持ち",
            x=x_labels,
            y=bh_vals,
            marker=dict(color=STRATEGY_COLORS["1321_buy_hold"]),
            text=[f"{v:+.1f}%" for v in bh_vals],
            textposition="outside",
            hovertemplate="%{x}<br>1321買い持ち: %{y:+.2f}%<extra></extra>",
        )
    )
    fig.add_hline(y=0, line_color="rgba(148,163,184,0.4)", line_width=1)
    fig.update_layout(
        **_DARK_LAYOUT,
        title="期間分割比較（前半は圧勝・後半は1321に逆転負け）",
        barmode="group",
        xaxis=dict(gridcolor="rgba(148,163,184,0.12)"),
        yaxis=dict(title="累積リターン (%)", gridcolor="rgba(148,163,184,0.15)", range=[0, max(sw_vals + bh_vals) * 1.25]),
        height=370,
        margin=dict(l=56, r=20, t=52, b=56),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
    )
    return loader.render(fig, div_id="research-period-splits-chart")


def _build_metrics_table(matched_comparison: dict[str, Any]) -> str:
    """Build detailed metrics table with CAGR, MaxDD, Calmar, Sharpe, and Profit Factor."""
    if not matched_comparison:
        return ""

    regime_leaders = matched_comparison.get("regime_leaders") or []
    whole_period = matched_comparison.get("whole_period") or {}
    if not regime_leaders and not whole_period:
        return ""

    rows: list[dict[str, Any]] = []
    for leader in regime_leaders:
        rows.append(
            {
                "strategy": f"{leader.get('regime', '')}：{leader.get('strategy', '')}",
                "return_pct": leader.get("return_pct"),
                "cagr_pct": leader.get("cagr_pct"),
                "max_dd_pct": leader.get("max_dd_pct"),
                "sharpe": _metric_from_row(leader, "sharpe"),
                "profit_factor": _metric_from_row(leader, "profit_factor"),
                "final_equity": leader.get("final_equity"),
                "closed_trades": leader.get("closed_trades"),
            }
        )
        bench = leader.get("benchmark") or {}
        if bench:
            rows.append(
                {
                    "strategy": f"{leader.get('regime', '')}：{bench.get('strategy', '')}（基準）",
                    "return_pct": bench.get("return_pct"),
                    "cagr_pct": bench.get("cagr_pct"),
                    "max_dd_pct": bench.get("max_dd_pct"),
                    "sharpe": _metric_from_row(bench, "sharpe"),
                    "profit_factor": _metric_from_row(bench, "profit_factor"),
                    "final_equity": bench.get("final_equity"),
                    "closed_trades": bench.get("closed_trades"),
                }
            )

    if whole_period.get("switch"):
        sw = whole_period["switch"]
        rows.append(
            {
                "strategy": "地合い切替 SMA200（全期間）",
                "return_pct": sw.get("return_pct"),
                "cagr_pct": sw.get("cagr_pct"),
                "max_dd_pct": sw.get("max_dd_pct"),
                "sharpe": _metric_from_row(sw, "sharpe"),
                "profit_factor": _metric_from_row(sw, "profit_factor"),
                "final_equity": sw.get("final_equity"),
                "closed_trades": sw.get("closed_trades"),
            }
        )

    if whole_period.get("1321_buy_hold"):
        idx = whole_period["1321_buy_hold"]
        rows.append(
            {
                "strategy": "1321買い持ち（全期間）",
                "return_pct": idx.get("return_pct"),
                "cagr_pct": idx.get("cagr_pct"),
                "max_dd_pct": idx.get("max_dd_pct"),
                "sharpe": _metric_from_row(idx, "sharpe"),
                "profit_factor": _metric_from_row(idx, "profit_factor"),
                "final_equity": idx.get("final_equity"),
                "closed_trades": idx.get("closed_trades"),
            }
        )

    has_sharpe = any(r["sharpe"] is not None for r in rows)
    has_pf = any(r["profit_factor"] is not None for r in rows)

    table_rows = []
    for row in rows:
        calmar = _calmar(row.get("cagr_pct"), row.get("max_dd_pct"))
        sharpe = row["sharpe"]
        pf = row["profit_factor"]
        ret_cls = _ratio_cls(row.get("return_pct"), threshold=0.0)
        calmar_cls = _ratio_cls(calmar, threshold=0.5)
        sharpe_cls = _ratio_cls(sharpe, threshold=0.0)
        pf_cls = _ratio_cls(pf, threshold=1.0)
        eq = row.get("final_equity")
        eq_str = f"¥{float(eq):,.0f}" if eq is not None else "—"
        trades = row.get("closed_trades")
        trades_str = f"{int(trades):,}" if trades is not None else "—"
        table_rows.append(
            "<tr>"
            f"<td>{escape(str(row['strategy']))}</td>"
            f"<td class=\"{ret_cls}\">{_fmt_pct(row.get('return_pct'))}</td>"
            f"<td>{_fmt_pct(row.get('cagr_pct'))}</td>"
            f"<td class=\"negative\">{_fmt_pct(row.get('max_dd_pct'), signed=False)}</td>"
            f"<td class=\"{calmar_cls}\">{_fmt_ratio(calmar)}</td>"
            f"<td class=\"{sharpe_cls}\">{_fmt_ratio(sharpe)}</td>"
            f"<td class=\"{pf_cls}\">{_fmt_ratio(pf)}</td>"
            f"<td>{eq_str}</td>"
            f"<td>{trades_str}</td>"
            "</tr>"
        )

    missing_notes = []
    if not has_sharpe or not has_pf:
        missing_notes.append(
            "※ 現在の公開スナップショット（research_review.json）には日次評価額系列と個別決済損益が未収録のため、"
            "シャープレシオ・プロフィットファクターは「—」表示です（代わりに年率÷最大下落率のカルマー比を表示しています。"
            "元データ再集計でスナップショットに値が追加されると自動表示されます）。"
        )
    if not matched_comparison.get("equity_curves"):
        missing_notes.append(
            "※ 資産推移グラフは公開スナップショット内の前半期末（2020年）および全期間期末の評価額を結んだマイルストーン表示です"
            "（日次資産曲線はフォワードテスト側で閲覧できます）。"
        )
    note_html = "".join(f'<p class="muted">{escape(n)}</p>' for n in missing_notes)

    return (
        "<h3>リスク・効率指標サマリー</h3>"
        '<div style="overflow-x:auto"><table><thead><tr>'
        "<th>戦略</th><th>累積リターン</th><th>年率 (CAGR)</th><th>最大下落率</th>"
        "<th>カルマー比</th><th>シャープレシオ</th><th>PF</th><th>期末評価額</th><th>決済数</th>"
        "</tr></thead><tbody>"
        + "".join(table_rows)
        + "</tbody></table></div>"
        + note_html
    )


def _build_bear_chart(
    results: list[dict[str, Any]],
    loader: _PlotlyLoader,
) -> str:
    if not results:
        return ""
    fig = go.Figure()
    names = [str(r["strategy"]) for r in results]
    returns = [float(r["return_pct"]) for r in results]
    drawdowns = [float(r["max_dd_pct"]) for r in results]
    colors = ["#a855f7", "#94a3b8", "#64748b", "#ef4444"][: len(results)]
    fig.add_trace(
        go.Bar(
            name="累積リターン (%)",
            x=names,
            y=returns,
            marker=dict(color=colors),
            text=[f"{v:+.1f}%" for v in returns],
            textposition="outside",
            hovertemplate="%{x}<br>累積リターン: %{y:+.2f}%<extra></extra>",
        )
    )
    fig.add_trace(
        go.Bar(
            name="最大下落率 (%)",
            x=names,
            y=drawdowns,
            marker=dict(color="rgba(239, 68, 68, 0.55)", line=dict(color="#ef4444", width=1)),
            text=[f"{v:.1f}%" for v in drawdowns],
            textposition="outside",
            hovertemplate="%{x}<br>最大下落率: %{y:.2f}%<extra></extra>",
        )
    )
    fig.add_hline(y=0, line_color="rgba(148,163,184,0.4)", line_width=1)
    fig.update_layout(
        **_DARK_LAYOUT,
        title="下落局面の戦略比較（累積リターン vs 最大下落率）",
        barmode="group",
        xaxis=dict(gridcolor="rgba(148,163,184,0.12)"),
        yaxis=dict(title="%", gridcolor="rgba(148,163,184,0.15)"),
        height=380,
        margin=dict(l=64, r=24, t=48, b=80),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    return loader.render(fig, div_id="research-bear-chart")


def _build_bear_exit_chart(
    study: dict[str, Any],
    loader: _PlotlyLoader,
) -> str:
    """Compare bear-market exit rules across cost multiples and trade counts."""
    exits = study.get("exit_sensitivity") or []
    if not exits:
        return ""

    x_labels = [
        f"{EXIT_SHORT_LABELS.get(str(row['name']), str(row['name']))}<br>({int(row['closed_trades'])}回)"
        for row in exits
    ]
    cost_specs = [
        ("1", "通常コスト (1x)", "#a855f7"),
        ("2", "コスト2倍 (2x)", "#38bdf8"),
        ("3", "コスト3倍 (3x)", "#f59e0b"),
    ]
    fig = go.Figure()
    for mult, label, color in cost_specs:
        ys = [
            float(row["costs"][mult]["return_pct"]) if mult in (row.get("costs") or {}) else None
            for row in exits
        ]
        if not any(v is not None for v in ys):
            continue
        fig.add_trace(
            go.Bar(
                name=label,
                x=x_labels,
                y=ys,
                marker=dict(color=color),
                text=[f"{v:+.1f}%" if v is not None else "" for v in ys],
                textposition="outside",
                hovertemplate=f"%{{x}}<br>{label}: %{{y:+.2f}}%<extra></extra>",
            )
        )

    bench_bear = next(
        (float(r["return_pct"]) for r in (study.get("results") or []) if "1321" in str(r.get("strategy", ""))),
        None,
    )
    if bench_bear is not None:
        fig.add_hline(
            y=bench_bear,
            line_dash="dot",
            line_color="#94a3b8",
            annotation_text=f"1321 下落局面保有 ({bench_bear:+.1f}%)",
            annotation_position="top right",
        )
    fig.update_layout(
        **_DARK_LAYOUT,
        title="下落局面の利食いルール別コスト感度（括弧内は売買回数）",
        barmode="group",
        xaxis=dict(gridcolor="rgba(148,163,184,0.12)"),
        yaxis=dict(title="累積リターン (%)", gridcolor="rgba(148,163,184,0.15)", range=[0, 130]),
        height=380,
        margin=dict(l=64, r=24, t=52, b=72),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
    )
    return loader.render(fig, div_id="research-bear-exit-chart")


def _build_bear_breakout_chart(
    study: dict[str, Any],
    loader: _PlotlyLoader,
) -> str:
    """Visualize why the bear-market 52w breakout candidate was rejected."""
    breakout = study.get("new_high_breakout") or {}
    results = breakout.get("results") or []
    comparators = breakout.get("comparators") or []
    if not results and not comparators:
        return ""

    names: list[str] = []
    returns: list[float] = []
    drawdowns: list[float] = []
    colors: list[str] = []

    bb_ref = next(
        (r for r in (study.get("results") or []) if "BB下限" in str(r.get("strategy", ""))),
        None,
    )
    if bb_ref is not None:
        names.append("参考: BB下限＋RSI（下落局面）")
        returns.append(float(bb_ref["return_pct"]))
        drawdowns.append(float(bb_ref["max_dd_pct"]))
        colors.append("#a855f7")

    for row in comparators:
        names.append(str(row["strategy"]))
        returns.append(float(row["return_pct"]))
        drawdowns.append(float(row["max_dd_pct"]))
        colors.append("#f59e0b" if "DUKE" in str(row["strategy"]) else "#fb7185")

    for row in results:
        mult = int(row["cost_multiple"])
        names.append(f"52週高値＋RS案（コスト{mult}倍）")
        returns.append(float(row["return_pct"]))
        drawdowns.append(float(row["max_dd_pct"]))
        colors.append("#ef4444")

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            name="累積リターン (%)",
            x=names,
            y=returns,
            marker=dict(color=colors),
            text=[f"{v:+.1f}%" for v in returns],
            textposition="outside",
            hovertemplate="%{x}<br>累積リターン: %{y:+.2f}%<extra></extra>",
        )
    )
    fig.add_trace(
        go.Bar(
            name="最大下落率 (%)",
            x=names,
            y=drawdowns,
            marker=dict(color="rgba(148, 163, 184, 0.35)", line=dict(color="#94a3b8", width=1)),
            text=[f"{v:.1f}%" for v in drawdowns],
            textposition="outside",
            hovertemplate="%{x}<br>最大下落率: %{y:.2f}%<extra></extra>",
        )
    )
    fig.add_hline(y=0, line_color="rgba(148,163,184,0.45)", line_width=1)
    fig.update_layout(
        **_DARK_LAYOUT,
        title="下落中の高値ブレイク案は全コスト条件で大幅マイナス（不採用の根拠）",
        barmode="group",
        xaxis=dict(gridcolor="rgba(148,163,184,0.12)"),
        yaxis=dict(title="%", gridcolor="rgba(148,163,184,0.15)"),
        height=390,
        margin=dict(l=64, r=24, t=52, b=96),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    return loader.render(fig, div_id="research-bear-breakout-chart")


def _build_regime_cost_chart(
    study: dict[str, Any],
    loader: _PlotlyLoader,
) -> str:
    thresholds = study.get("long_thresholds") or []
    bench = study.get("benchmark_costs") or []
    if not thresholds:
        return ""
    x_labels = ["通常コスト (1x)", "コスト2倍 (2x)", "コスト3倍 (3x)"]
    fig = go.Figure()
    palette = {150: "#14b8a6", 200: "#22c55e", 250: "#f59e0b"}
    for row in thresholds:
        ma = int(row["ma_sessions"])
        ys = [float(row["cost_1x"]), float(row["cost_2x"]), float(row["cost_3x"])]
        fig.add_trace(
            go.Scatter(
                x=x_labels,
                y=ys,
                mode="lines+markers+text",
                name=f"地合い切替 SMA{ma}",
                line=dict(color=palette.get(ma, "#38bdf8"), width=2.5),
                marker=dict(size=8),
                text=[f"{v:+.0f}%" for v in ys],
                textposition="top center",
                hovertemplate=f"SMA{ma}<br>%{{x}}: %{{y:+.2f}}%<extra></extra>",
            )
        )
    if len(bench) >= 3:
        ys = [float(bench[0]), float(bench[1]), float(bench[2])]
        fig.add_trace(
            go.Scatter(
                x=x_labels,
                y=ys,
                mode="lines+markers+text",
                name="1321買い持ち",
                line=dict(color="#94a3b8", width=2, dash="dot"),
                marker=dict(size=7),
                text=[f"{v:+.0f}%" for v in ys],
                textposition="bottom center",
                hovertemplate="1321買い持ち<br>%{x}: %{y:+.2f}%<extra></extra>",
            )
        )
    fig.update_layout(
        **_DARK_LAYOUT,
        title="地合い切替 SMA150/200/250 コスト感度比較（コスト増で急低下）",
        xaxis=dict(gridcolor="rgba(148,163,184,0.12)"),
        yaxis=dict(title="累積リターン (%)", gridcolor="rgba(148,163,184,0.15)"),
        height=370,
        margin=dict(l=64, r=24, t=52, b=48),
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
    )
    return loader.render(fig, div_id="research-regime-cost-chart")


def _build_recent_execution_chart(
    recent_execution: list[dict[str, Any]],
    recent_units: list[dict[str, Any]],
    loader: _PlotlyLoader,
) -> str:
    """Compare recent 1-year realistic execution (100-share board lots vs fractional vs 1321)."""
    items: list[tuple[str, float, float, str]] = []

    bench = next((r for r in (recent_execution or []) if "1321" in str(r.get("case", ""))), None)
    if bench:
        items.append(("1321買い持ち（1口単位）", float(bench["return_pct"]), float(bench["max_dd_pct"]), "#22c55e"))

    lot_row = next((r for r in (recent_units or []) if r.get("case") == "raw_price_board_lots"), None)
    frac_row = next((r for r in (recent_units or []) if r.get("case") == "raw_price_fractional"), None)
    if lot_row:
        items.append(("DUKE / 切替（100株単位）", float(lot_row["return_pct"]), float(lot_row["max_dd_pct"]), "#38bdf8"))
    if frac_row:
        items.append(("DUKE（端数購入を許可）", float(frac_row["return_pct"]), float(frac_row["max_dd_pct"]), "#f59e0b"))

    bb_row = next((r for r in (recent_execution or []) if "BB下落" in str(r.get("case", ""))), None)
    if bb_row:
        items.append(("BB下落のみ（下落日なし）", float(bb_row["return_pct"]), float(bb_row["max_dd_pct"]), "#64748b"))

    if not items:
        return ""

    names = [x[0] for x in items]
    rets = [x[1] for x in items]
    dds = [x[2] for x in items]
    colors = [x[3] for x in items]

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            name="累積リターン (%)",
            x=names,
            y=rets,
            marker=dict(color=colors),
            text=[f"{v:+.1f}%" for v in rets],
            textposition="outside",
            hovertemplate="%{x}<br>累積リターン: %{y:+.2f}%<extra></extra>",
        )
    )
    fig.add_trace(
        go.Bar(
            name="最大下落率 (%)",
            x=names,
            y=dds,
            marker=dict(color="rgba(239, 68, 68, 0.55)", line=dict(color="#ef4444", width=1)),
            text=[f"{v:.1f}%" for v in dds],
            textposition="outside",
            hovertemplate="%{x}<br>最大下落率: %{y:.2f}%<extra></extra>",
        )
    )
    fig.add_hline(y=0, line_color="rgba(148,163,184,0.45)", line_width=1)
    fig.update_layout(
        **_DARK_LAYOUT,
        title="直近1年・実売買条件での比較（100株単位 vs 端数購入 vs 1321）",
        barmode="group",
        xaxis=dict(gridcolor="rgba(148,163,184,0.12)"),
        yaxis=dict(title="%", gridcolor="rgba(148,163,184,0.15)"),
        height=370,
        margin=dict(l=64, r=24, t=52, b=64),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    return loader.render(fig, div_id="research-recent-execution-chart")


def _build_sensitivity_chart(
    sensitivity: list[dict[str, Any]],
    long_results: list[dict[str, Any]],
    loader: _PlotlyLoader,
) -> str:
    """Visualize concentration risk when excluding top 1 / top 3 winning stocks."""
    if not sensitivity:
        return ""

    case_labels = {
        "baseline": "DUKE・修正後（全銘柄）",
        "without_top1": "利益最大1銘柄を除外",
        "without_top3": "利益上位3銘柄を除外",
    }
    names = [case_labels.get(str(r.get("case", "")), str(r.get("case", ""))) for r in sensitivity]
    rets = [float(r["return_pct"]) for r in sensitivity]
    dds = [float(r["max_dd_pct"]) for r in sensitivity]
    colors = ["#38bdf8", "#f59e0b", "#ef4444"][: len(names)]

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            name="累積リターン (%)",
            x=names,
            y=rets,
            marker=dict(color=colors),
            text=[f"{v:+.1f}%" for v in rets],
            textposition="outside",
            hovertemplate="%{x}<br>累積リターン: %{y:+.2f}%<extra></extra>",
        )
    )
    fig.add_trace(
        go.Bar(
            name="最大下落率 (%)",
            x=names,
            y=dds,
            marker=dict(color="rgba(239, 68, 68, 0.45)", line=dict(color="#ef4444", width=1)),
            text=[f"{v:.1f}%" for v in dds],
            textposition="outside",
            hovertemplate="%{x}<br>最大下落率: %{y:.2f}%<extra></extra>",
        )
    )

    nikkei = next((float(r["return_pct"]) for r in (long_results or []) if r.get("strategy") == "13210"), None)
    topix = next((float(r["return_pct"]) for r in (long_results or []) if r.get("strategy") == "13060"), None)
    if nikkei is not None:
        fig.add_hline(
            y=nikkei,
            line_dash="dot",
            line_color="#94a3b8",
            annotation_text=f"日経225 ETF ({nikkei:+.1f}%)",
            annotation_position="top right",
        )
    if topix is not None:
        fig.add_hline(
            y=topix,
            line_dash="dash",
            line_color="#cbd5e1",
            annotation_text=f"TOPIX ETF ({topix:+.1f}%)",
            annotation_position="bottom right",
        )
    fig.add_hline(y=0, line_color="rgba(148,163,184,0.4)", line_width=1)
    fig.update_layout(
        **_DARK_LAYOUT,
        title="少数銘柄への利益依存度（上位1銘柄を除くだけで日経225を下回る）",
        barmode="group",
        xaxis=dict(gridcolor="rgba(148,163,184,0.12)"),
        yaxis=dict(title="%", gridcolor="rgba(148,163,184,0.15)", range=[-60, max(rets) * 1.18]),
        height=380,
        margin=dict(l=64, r=24, t=52, b=56),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
    )
    return loader.render(fig, div_id="research-sensitivity-chart")


def review_banner(depth: int = 0) -> str:
    d = load_review()
    prefix = "../" * depth
    status = d.get("status", "")
    if status == "corrected":
        banner_class = 'style="background: rgba(234, 179, 8, 0.12); border: 1px solid rgba(234, 179, 8, 0.35);"'
        status_label = "訂正のお知らせ"
    elif status == "verification_failed":
        banner_class = 'style="background: rgba(239, 68, 68, 0.12); border: 1px solid rgba(239, 68, 68, 0.35);"'
        status_label = "⚠️ 検証失敗"
    else:
        banner_class = 'style="background: rgba(59, 130, 246, 0.12); border: 1px solid rgba(59, 130, 246, 0.35);"'
        status_label = "検証状況"
    return (
        f'<section id="research-review"><h2>{status_label}</h2>'
        f'<div class="info-box" {banner_class}><strong>{escape(d["headline"])}</strong></div>'
        f"<p>検証日：{escape(d['review_date'])}</p>"
        f'<p><a href="{prefix}research/index.html">正しい方法による検証結果を見る →</a></p></section>'
    )


def _table(rows: list[dict[str, Any]], labels: dict[str, str]) -> str:
    cells = "".join(
        "<tr>"
        f"<td>{escape(labels.get(r.get('case', r['strategy']), r['strategy']))}</td>"
        f"<td class=\"{_ratio_cls(r.get('return_pct'))}\">{r['return_pct']:+.2f}%</td>"
        f"<td>{r['cagr_pct']:+.2f}%</td>"
        f"<td class=\"negative\">{r['max_dd_pct']:.2f}%</td>"
        f"<td>{_fmt_ratio(_calmar(r.get('cagr_pct'), r.get('max_dd_pct')))}</td>"
        f"<td>{_fmt_ratio(_metric_from_row(r, 'sharpe'))}</td>"
        f"<td>{_fmt_ratio(_metric_from_row(r, 'profit_factor'))}</td>"
        "</tr>"
        for r in rows
    )
    return (
        '<div style="overflow-x:auto"><table><thead><tr>'
        "<th>条件</th><th>累積リターン</th><th>年率</th><th>最大下落率</th>"
        "<th>カルマー比</th><th>シャープレシオ</th><th>PF</th>"
        "</tr></thead><tbody>"
        + cells
        + "</tbody></table></div>"
    )


def _bear_market_section(study: dict[str, Any] | None, loader: _PlotlyLoader) -> str:
    if not study:
        return ""
    bear_chart = _build_bear_chart(study.get("results") or [], loader)
    exit_chart = _build_bear_exit_chart(study, loader)
    breakout_chart = _build_bear_breakout_chart(study, loader)

    result_rows = "".join(
        f"<tr><td>{escape(row['strategy'])}</td>"
        f"<td class=\"{_ratio_cls(row['return_pct'])}\">{row['return_pct']:+.2f}%</td>"
        f"<td class=\"negative\">{row['max_dd_pct']:.2f}%</td>"
        f"<td>¥{row['final_equity_jpy']:,.0f}</td></tr>"
        for row in study["results"]
    )
    cost_rows = "".join(
        f"<tr><td>{row['cost_multiple']}倍</td>"
        f"<td class=\"{_ratio_cls(row['return_pct'])}\">{row['return_pct']:+.2f}%</td>"
        f"<td class=\"negative\">{row['max_dd_pct']:.2f}%</td></tr>"
        for row in study["cost_sensitivity"]
    )

    def exit_cells(row: dict[str, Any], multiple: int) -> str:
        result = row["costs"].get(str(multiple))
        if result is None:
            return "<td>—</td><td>—</td>"
        return (
            f"<td class=\"{_ratio_cls(result['return_pct'])}\">{result['return_pct']:+.2f}%</td>"
            f"<td class=\"negative\">{result['max_dd_pct']:.2f}%</td>"
        )

    exit_rows = "".join(
        f"<tr><td>{escape(row['rule'])}</td>{exit_cells(row, 1)}{exit_cells(row, 2)}"
        f"{exit_cells(row, 3)}<td>{row['closed_trades']}</td></tr>"
        for row in study.get("exit_sensitivity", [])
    )
    breakout = study.get("new_high_breakout", {})
    breakout_cost_rows = "".join(
        f"<tr><td>{row['cost_multiple']}倍</td>"
        f"<td class=\"negative\">{row['return_pct']:+.2f}%</td>"
        f"<td class=\"negative\">{row['max_dd_pct']:.2f}%</td>"
        f"<td>¥{row['final_equity_jpy']:,.0f}</td></tr>"
        for row in breakout.get("results", [])
    )
    breakout_comparators = "".join(
        f"<tr><td>{escape(row['strategy'])}</td>"
        f"<td class=\"{_ratio_cls(row['return_pct'])}\">{row['return_pct']:+.2f}%</td>"
        f"<td class=\"negative\">{row['max_dd_pct']:.2f}%</td><td>{row['buys']}</td>"
        f"<td>{row['mean_invested_pct']:.1f}%</td></tr>"
        for row in breakout.get("comparators", [])
    )
    breakout_rules = "".join(
        f"<li><strong>{escape(label)}:</strong> {escape(value)}</li>"
        for label, value in (
            ("買い条件", breakout.get("rules", {}).get("entry", "")),
            ("銘柄選択・資金配分", breakout.get("rules", {}).get("selection", "")),
            ("売却条件", breakout.get("rules", {}).get("exit", "")),
        )
        if value
    )
    rules = "".join(
        f"<li><strong>{escape(label)}:</strong> {escape(value)}</li>"
        for label, value in (
            ("買い候補", study["rules"]["entry"]),
            ("銘柄選択・資金配分", study["rules"]["selection"]),
            ("売却・損切り", study["rules"]["exit"]),
        )
    )
    limitations = "".join(f"<li>{escape(note)}</li>" for note in study["limitations"])
    sample = study["sample"]
    return f"""<section><h2>下落局面の追加検証</h2>
    <p>{escape(study['period']['start'])}〜{escape(study['period']['end'])}。日経225 ETF（1321）が200日線を下回る間の売買を検証しました。下回ったのは{sample['below_200_sessions']:,}/{sample['sessions']:,}営業日、区間は{sample['below_200_periods']}回です。</p>
    <div class="info-box"><strong>候補: BB下限＋RSIの反発買い</strong><p>{escape(study['status'])}</p></div>
    {bear_chart}
    <div style="overflow-x:auto"><table><thead><tr><th>条件</th><th>累積リターン</th><th>最大下落率</th><th>期末資産（300万円開始）</th></tr></thead><tbody>{result_rows}</tbody></table></div>
    <p>BB案は2σです（20日ボリンジャー下限）。固定利食い目標はありません。指数が200日線を回復した翌営業日、保有120営業日到達、または2ATRの損切りで手仕舞います。</p>
    <ul>{rules}</ul>
    <h3>売買コストを増やした感度</h3>
    <div style="overflow-x:auto"><table><thead><tr><th>通常コストに対する倍率</th><th>累積リターン</th><th>最大下落率</th></tr></thead><tbody>{cost_rows}</tbody></table></div>
    <h3>利食いルールの比較</h3>
    <p>入口・2ATR損切り・120営業日上限・指数200日線回復時の退出を揃えて比較しました。固定利食いなし案と、20日中心線回復・RSI50上抜け・+1ATR/+2ATR目標を比較しています。</p>
    {exit_chart}
    <div style="overflow-x:auto"><table><thead><tr><th>退出ルール</th><th colspan="2">通常コスト</th><th colspan="2">コスト2倍</th><th colspan="2">コスト3倍</th><th>売買回数</th></tr><tr><th></th><th>累積リターン</th><th>最大下落率</th><th>累積リターン</th><th>最大下落率</th><th>累積リターン</th><th>最大下落率</th><th></th></tr></thead><tbody>{exit_rows}</tbody></table></div>
    <p>通常コストではRSI50上抜けが固定利食いなしをわずかに上回りましたが、売買回数が増え、コスト2倍・3倍では下回りました。今回の探索結果だけでは採用せず、フォワード口座にも登録していません。</p>
    <h3>下落中の52週高値ブレイク</h3>
    <p>指数が200日線下でも、個別株が強い状態で252営業日高値を更新するルールを検証しました。52週高値を使う既存のDUKE第2ステージ、20日Donchianとは入口・出口条件が異なるため、以下は参考比較です。</p>
    {breakout_chart}
    <ul>{breakout_rules}</ul>
    <div style="overflow-x:auto"><table><thead><tr><th>52週高値＋相対強度案のコスト倍率</th><th>累積リターン</th><th>最大下落率</th><th>期末資産</th></tr></thead><tbody>{breakout_cost_rows}</tbody></table></div>
    <div style="overflow-x:auto"><table><thead><tr><th>参考比較（各戦略の元の退出設定）</th><th>累積リターン</th><th>最大下落率</th><th>買い注文</th><th>平均投資比率</th></tr></thead><tbody>{breakout_comparators}</tbody></table></div>
    <p>新規案は通常コストでも大きくマイナスで、コストを増やすとさらに悪化しました。今回の条件では採用しません。比較対象とは保有期間・退出設定が異なり、現存銘柄の調整後価格を使う探索結果です。</p>
    <p>20営業日以上続いた下落区間は{sample['episodes_20plus_sessions']}回（最長{sample['longest_episode_sessions']}営業日）。BB案がプラスだったのは{sample['bb_profitable_episodes']}回、1321の下落局面保有を上回ったのは{sample['bb_episodes_beating_1321']}回です。</p>
    <ul>{limitations}</ul>
    <p class="muted">BB下落ルール単体と地合い切替口座は別の比較です。最新のフォワード登録状況は下の地合い切替欄を参照してください。</p></section>"""


def _regime_switch_section(
    study: dict[str, Any] | None,
    recent_units: list[dict[str, Any]],
    loader: _PlotlyLoader,
) -> str:
    if not study:
        return ""
    cost_chart = _build_regime_cost_chart(study, loader)
    recent_chart = _build_recent_execution_chart(
        study.get("recent_execution") or [],
        recent_units,
        loader,
    )
    rows = "".join(
        f"<tr><td>SMA{row['ma_sessions']}</td>"
        f"<td class=\"{_ratio_cls(row['cost_1x'])}\">{row['cost_1x']:+.2f}%</td>"
        f"<td class=\"{_ratio_cls(row['cost_2x'])}\">{row['cost_2x']:+.2f}%</td>"
        f"<td class=\"{_ratio_cls(row['cost_3x'])}\">{row['cost_3x']:+.2f}%</td>"
        f"<td class=\"negative\">{row['max_dd_1x']:.2f}%</td></tr>"
        for row in study["long_thresholds"]
    )
    lot_rows = "".join(
        f"<tr><td>{escape(row['case'])}</td>"
        f"<td class=\"{_ratio_cls(row['return_pct'])}\">{row['return_pct']:+.2f}%</td>"
        f"<td class=\"negative\">{row['max_dd_pct']:.2f}%</td><td>{row['buys']}</td><td>{row['closed_trades']}</td></tr>"
        for row in study["recent_execution"]
    )
    variants = "".join(f"<li>{escape(value)}</li>" for value in study["forward"]["variants"])
    limitations = "".join(f"<li>{escape(value)}</li>" for value in study["limitations"])
    sample = study["recent_regime_sessions"]
    return f"""<section><h2>上昇・下落の一口座切替</h2>
    <p>上昇局面はDUKE第2ステージ、下落局面はBB下限＋RSI、線と同値・判定不能の日は現金とする固定案を比較しました。評価区間は{escape(study['period']['start'])}〜{escape(study['period']['end'])}です。</p>
    <p>長期の保存Yahooデータでは、SMA150/200/250で結果が大きく動きました。これは過去期間内の感応度で、最大値のSMA150を採用する根拠にはしません。</p>
    {cost_chart}
    <div style="overflow-x:auto"><table><thead><tr><th>地合い判定</th><th>通常コスト</th><th>コスト2倍</th><th>コスト3倍</th><th>通常コスト最大下落率</th></tr></thead><tbody>{rows}</tbody></table></div>
    <p>同条件の1321買い持ちは、通常・2倍・3倍コストでそれぞれ {study['benchmark_costs'][0]:+.2f}%・{study['benchmark_costs'][1]:+.2f}%・{study['benchmark_costs'][2]:+.2f}% でした。全て端株・調整後価格・現存銘柄を使った探索結果です。</p>
    <h3>100株単位・月次銘柄マスターでの直近確認</h3>
    <p>{escape(study['recent_period']['start'])}〜{escape(study['recent_period']['end'])}。この期間は200日線より上{sample['bull']:,}日、下回った日は{sample['bear']:,}日でした。BB下落戦略は売買がなく、下落成績は未確認です。</p>
    {recent_chart}
    <div style="overflow-x:auto"><table><thead><tr><th>条件</th><th>累積リターン</th><th>最大下落率</th><th>買い注文</th><th>決済</th></tr></thead><tbody>{lot_rows}</tbody></table></div>
    <h3>フォワード登録</h3><p>{escape(study['forward']['status'])}</p><ul>{variants}</ul>
    <ul>{limitations}</ul></section>"""


def _matched_regime_section(study: dict[str, Any] | None, loader: _PlotlyLoader) -> str:
    if not study:
        return ""

    equity_chart = _build_equity_curve_chart(study, loader)
    leaders_chart = _build_regime_leaders_chart(study, loader)
    splits_chart = _build_period_splits_chart(study, loader)
    metrics_table = _build_metrics_table(study)

    sub_charts_html = ""
    if leaders_chart or splits_chart:
        sub_charts_html = f'<div class="grid-2"><div>{leaders_chart}</div><div>{splits_chart}</div></div>'

    regime_rows = "".join(
        f"<tr><td>{escape(row['regime'])}：{escape(row['strategy'])}</td>"
        f"<td class=\"{_ratio_cls(row['return_pct'])}\">{row['return_pct']:+.2f}%</td>"
        f"<td class=\"negative\">{row['max_dd_pct']:.2f}%</td>"
        f"<td>{escape(row['benchmark']['strategy'])}</td>"
        f"<td class=\"{_ratio_cls(row['benchmark']['return_pct'])}\">{row['benchmark']['return_pct']:+.2f}%</td>"
        f"<td class=\"negative\">{row['benchmark']['max_dd_pct']:.2f}%</td></tr>"
        for row in study["regime_leaders"]
    )
    switch = study["whole_period"]["switch"]
    index = study["whole_period"]["1321_buy_hold"]
    whole_rows = (
        f"<tr><td>上昇DUKE・下落BB＋RSI切替</td>"
        f"<td class=\"{_ratio_cls(switch['return_pct'])}\">{switch['return_pct']:+.2f}%</td>"
        f"<td>{switch['cagr_pct']:+.2f}%</td><td class=\"negative\">{switch['max_dd_pct']:.2f}%</td>"
        f"<td>¥{switch['final_equity']:,.0f}</td></tr>"
        f"<tr><td>1321買い持ち</td>"
        f"<td class=\"{_ratio_cls(index['return_pct'])}\">{index['return_pct']:+.2f}%</td>"
        f"<td>{index['cagr_pct']:+.2f}%</td><td class=\"negative\">{index['max_dd_pct']:.2f}%</td>"
        f"<td>¥{index['final_equity']:,.0f}</td></tr>"
    )
    cost_rows = "".join(
        f"<tr><td>{row['cost_multiple']}倍</td>"
        f"<td class=\"{_ratio_cls(row['switch']['return_pct'])}\">{row['switch']['return_pct']:+.2f}%</td>"
        f"<td class=\"{_ratio_cls(row['1321_buy_hold']['return_pct'])}\">{row['1321_buy_hold']['return_pct']:+.2f}%</td></tr>"
        for row in study["cost_sensitivity"]
    )
    window_labels = {"2016_2020": "2016〜2020", "2021_2026": "2021〜2026年8月"}
    split_rows = "".join(
        f"<tr><td>{window_labels.get(row['window'], escape(row['window']))}</td>"
        f"<td class=\"{_ratio_cls(row['switch']['return_pct'])}\">{row['switch']['return_pct']:+.2f}%</td>"
        f"<td class=\"{_ratio_cls(row['1321_buy_hold']['return_pct'])}\">{row['1321_buy_hold']['return_pct']:+.2f}%</td></tr>"
        for row in study["period_splits"]
    )
    limits = "".join(f"<li>{escape(note)}</li>" for note in study["limitations"])
    sessions = study["sessions"]
    account = study["account"]
    fee = account["fee_each_side"] * 100
    slip = account["slippage_each_side"] * 100
    parity = study.get("engine_parity", {})
    parity_note = (
        "DUKE・BB単独にした場合、注文と日次残高が共通シミュレーターに一致しました。"
        if parity.get("duke") and parity.get("bb")
        else "注文・日次残高の照合が完了していません。"
    )
    return f"""<section><h2>同じ条件での地合い別比較</h2>
    <p>{escape(study['period']['start'])}〜{escape(study['period']['end'])}。保存済み日足の{study['universe_size']:,}銘柄を使い、200日線より上を上昇、下を下落と判定しました（上昇{sessions['bull_sessions']:,}日・下落{sessions['bear_sessions']:,}日）。</p>
    <p>初期資金¥{account['initial_cash']:,.0f}、最大{account['max_positions']}銘柄、1銘柄{account['per_name_planned_weight']*100:.0f}%まで、同業種最大{account['sector_limit']}銘柄。シグナルは引け後、翌始値で売買し、片道手数料{fee:.3f}%・滑り{slip:.3f}%を適用。DUKEは5分割、売買代金は5億円の代理条件です。</p>
    {equity_chart}
    {sub_charts_html}
    {metrics_table}
    <h3>局面別成績</h3>
    <p>該当する地合いだけ売買し、他の期間は現金にした口座の結果です。</p>
    <div style="overflow-x:auto"><table><thead><tr><th>局面・戦略</th><th>累積リターン</th><th>最大下落率</th><th>同局面の基準</th><th>基準リターン</th><th>基準最大下落率</th></tr></thead><tbody>{regime_rows}</tbody></table></div>
    <h3>全期間を一口座で切り替えた結果</h3>
    <div style="overflow-x:auto"><table><thead><tr><th>条件</th><th>累積リターン</th><th>年率</th><th>最大下落率</th><th>期末評価額</th></tr></thead><tbody>{whole_rows}</tbody></table></div>
    <p>通常コストでは切替案が上回りましたが、コスト2倍・3倍では1321買い持ちを下回ります。</p>
    <div style="overflow-x:auto"><table><thead><tr><th>通常コストに対する倍率</th><th>切替</th><th>1321買い持ち</th></tr></thead><tbody>{cost_rows}</tbody></table></div>
    <h3>期間を分けた比較</h3>
    <div style="overflow-x:auto"><table><thead><tr><th>期間</th><th>切替</th><th>1321買い持ち</th></tr></thead><tbody>{split_rows}</tbody></table></div>
    <p>{parity_note} ただし調整後価格・端数株による探索用の成績で、実運用の優位性は確認できていません。実際の100株単位による短期確認は下の「地合い切替」欄に分けて掲載します。</p>
    <ul>{limits}</ul></section>"""


def export_research_review(output_dir: Path) -> Path:
    d = load_review()
    status = d.get("status", "")
    
    # Build verification method section
    method = d.get("verification_method", {})
    method_items = "".join(
        f"<li><strong>{key}:</strong> {escape(value)}</li>"
        for key, value in [
            ("検証期間", method.get("period", "")),
            ("ユニバース", method.get("universe", "")),
            ("約定", method.get("execution", "")),
            ("コスト", method.get("costs", "")),
            ("ルール", method.get("rules", "")),
            ("資金", method.get("capital", "")),
            ("上場廃止", method.get("delisting", ""))
        ]
        if value
    )
    method_section = f'<section><h2>検証方法</h2><ul>{method_items}</ul></section>' if method_items else ""
    
    # Build verified results table
    verified_results = d.get("verified_results", [])
    result_rows = "".join(
        f"<tr>"
        f"<td>{escape(r.get('strategy_label', r.get('strategy', '')))}</td>"
        f"<td class=\"{_ratio_cls(r.get('cagr_pct'))}\">{r.get('cagr_pct', 0):+.1f}%</td>"
        f"<td>{r.get('sharpe', 0):.2f}</td>"
        f"<td class=\"negative\">{r.get('max_dd_pct', 0):.1f}%</td>"
        f"<td>{r.get('oos_sharpe', 0):.2f}</td>"
        f"<td>{escape(r.get('note', ''))}</td>"
        f"</tr>"
        for r in verified_results
    )
    results_table = (
        '<div style="overflow-x:auto"><table><thead><tr>'
        '<th>戦略</th><th>年率</th><th>Sharpe</th><th>最大DD</th><th>OOS Sharpe</th><th>備考</th>'
        f'</tr></thead><tbody>{result_rows}</tbody></table></div>'
    ) if verified_results else ""
    
    # Build conclusion
    concl = d.get("conclusion", {})
    concl_items = "".join(
        f"<li><strong>{key}:</strong> {escape(value)}</li>"
        for key, value in [
            ("結論", concl.get("summary", "")),
            ("取引回数", concl.get("trade_count", "")),
            ("注意", concl.get("recommendation", ""))
        ]
        if value
    )
    conclusion_section = f'<section><h2>結論</h2><ul>{concl_items}</ul></section>' if concl_items else ""
    
    # Build limitations
    notes = "".join(f"<li>{escape(n)}</li>" for n in d.get("limitations", []))
    limitations_section = f'<section><h2>検証の限界</h2><ul>{notes}</ul></section>' if notes else ""
    
    # Build removed results notice
    removed = d.get("removed_biased_results", {})
    if removed:
        removed_items = "".join(f"<li>{escape(s)}</li>" for s in removed.get("removed_sections", []))
        removed_section = (
            f'<section><h2>削除した旧結果</h2>'
            f'<p>{escape(removed.get("reason", ""))}</p>'
            f'<ul>{removed_items}</ul></section>'
        )
    else:
        removed_section = ""
    
    bnf = d.get("bnf_followup") or {}
    bnf_section = ""
    if bnf:
        bnf_section = (
            "<section><h2>BNF型25日乖離率の追検証</h2>"
            f"<p>{escape(bnf.get('summary', ''))}</p>"
            '<p><a href="bnf_kairi_flat_verification.json">検証JSONを見る</a></p></section>'
        )

    def _quality_table(quality: dict[str, Any], title: str, json_href: str) -> str:
        if not quality:
            return ""
        qrows = "".join(
            "<tr>"
            f"<td>{escape(r.get('label', r.get('id', '')))}</td>"
            f"<td class=\"{_ratio_cls(r.get('cagr_pct'))}\">{float(r.get('cagr_pct', 0)):+.2f}%</td>"
            f"<td>{float(r.get('sharpe', 0)):.3f}</td>"
            f"<td class=\"negative\">{float(r.get('max_dd_pct', 0)):.1f}%</td>"
            f"<td>{float(r.get('oos_sharpe', 0)):.3f}</td>"
            f"<td>{int(r.get('trades', 0))}</td>"
            f"<td>{float(r.get('expectancy_pct', 0)):+.3f}%</td>"
            f"<td>{float(r.get('vs_nikkei_cagr', 0)):+.2f}%</td>"
            "</tr>"
            for r in quality.get("rows", [])
        )
        return (
            f"<section><h2>{escape(title)}</h2>"
            f"<p>{escape(quality.get('summary', ''))}</p>"
            '<div style="overflow-x:auto"><table><thead><tr>'
            "<th>ユニバース</th><th>年率</th><th>Sharpe</th><th>最大DD</th>"
            "<th>OOS Sharpe</th><th>取引数</th><th>期待値</th><th>vs日経年率</th>"
            f"</tr></thead><tbody>{qrows}</tbody></table></div>"
            '<p class="muted">時価総額は未使用（無料データなし）。業種上限は現行JPXマップの近似。</p>'
            f'<p><a href="{escape(json_href)}">比較JSONを見る</a></p></section>'
        )

    quality_section = _quality_table(
        d.get("bnf_universe_quality") or {},
        "BNFユニバース質フィルタ比較（シグナル固定）",
        "bnf_universe_quality_comparison.json",
    )
    duke_quality_section = _quality_table(
        d.get("duke_universe_quality") or {},
        "DUKEユニバース質フィルタ比較（シグナル固定）",
        "duke_universe_quality_comparison.json",
    )

    lowvol_section = _lowvol_pit_section(Path("data/published/lowvol_pit_verification.json"))
    batch_section = _strategy_batch_section(Path("data/published/strategy_batch_20261205.json"))

    body = f"""<section class="ex-banner" style="background:#1e3a5f;border:1px solid #3b82f6;border-radius:8px;padding:.8rem 1rem;margin-bottom:1rem">
<strong>🧭 <a href="explorer.html">戦略エクスプローラー</a></strong> — 全戦略の検証結果を、順張り・逆張り・寄り引けや対象銘柄で絞り込み、1段目（優位性）と2段目（資金ありの実際の成績）で比較できます。月ごとの傾向もここにあります。</section>
<section style="background:#3f1d1d;border:1px solid #ef4444;border-radius:8px;padding:.8rem 1rem;margin-bottom:1rem">
<strong>⚠ 訂正（2026-12-05）</strong> このページの下にある「売買代金上位300」を土台にした資金ありの検証（BNF型・低位株・機械学習・低ボラ・一括検証の個別株・組み合わせなど）は、
ユニバースの選び方に不具合（どの月も最新月の上位300を使う先読み）があり、実際より良く出ていました。修正して直近10年で取り直した結果は
<a href="explorer.html">戦略エクスプローラー</a>にあります。取り直した結果では、300万円・最大5銘柄で1321（日経平均）やTOPIXの買い持ちを上回った戦略はありません。</section>
<section><h1>正しい方法による検証結果</h1>
    <p>検証日：{escape(d.get('review_date', ''))}</p>
    <div class="info-box"><strong>{escape(d.get("headline", ""))}</strong></div>
    </section>
    {method_section}
    <section><h2>検証結果</h2>{results_table}</section>
    {bnf_section}
    {quality_section}
    {duke_quality_section}
    {lowvol_section}
    {batch_section}
    {conclusion_section}
    {limitations_section}
    {removed_section}
    <section><h2>フォワードテストについて</h2><p>{escape(d.get('paper_note', ''))}</p><p><a href="../index.html#paper">フォワード成績を見る</a></p></section>
    <p class="muted">本検証は研究目的で、投資助言ではありません。<a href="snapshot.json">検証データ（JSON）</a></p>"""
    
    directory = output_dir / "research"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "snapshot.json").write_text(
        json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    bnf_src = Path("data/published/bnf_kairi_flat_verification.json")
    if bnf_src.exists():
        (directory / "bnf_kairi_flat_verification.json").write_text(
            bnf_src.read_text(encoding="utf-8"), encoding="utf-8"
        )
    for name in (
        "strategy_batch_20261205.json",
        "index_anomalies_verification.json",
        "us_contrarian_verification.json",
        "xsec_batch_verification.json",
        "calendar_leverage_verification.json",
        "ml_rank_verification.json",
        "bnf_universe_quality_comparison.json",
        "duke_universe_quality_comparison.json",
    ):
        src = Path("data/published") / name
        if src.exists():
            (directory / name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    lowvol_src = Path("data/published/lowvol_pit_verification.json")
    if lowvol_src.exists():
        (directory / "lowvol_pit_verification.json").write_text(
            lowvol_src.read_text(encoding="utf-8"), encoding="utf-8"
        )
    path = directory / "index.html"
    path.write_text(
        wrap_page(
            title="正しい方法による検証結果 — SignalForge",
            subtitle="月次時点ユニバース・実手数料・イザナミ式",
            body=body,
            generated=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            nav_active="research",
            depth=1,
        ),
        encoding="utf-8",
    )
    return path


_LOWVOL_LABELS = {
    "A_lowvol_mom": "A 低ボラ＋モメンタム",
    "B_lowvol_mom_buf": "B Aに保有継続バッファ",
    "C_core50_B": "C 1321 50%＋B 50%",
}
_GATE_LABELS = {
    "1_cagr_beats_nikkei": "年率で指数超え",
    "2_oos_sharpe_ge_nikkei": "OOS Sharpe≥指数",
    "3_shallower_max_dd": "最大DDが浅い",
    "4_cagr_beats_nikkei_at_2x_slip": "コスト2倍でも指数超え",
    "5_ex_top3_beats_nikkei": "上位3銘柄除外でも指数超え",
}


def _lowvol_pit_section(path: Path) -> str:
    """Pre-registered low-vol PIT re-test: variants vs benchmark and pass/fail per gate."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    method = doc.get("method") or {}
    bench = doc.get("benchmark") or {}
    gates = doc.get("gates") or {}
    base_rows = [r for r in doc.get("results") or [] if abs(float(r.get("slippage_one_way_pct") or 0) - 0.05) < 1e-9]

    def _pct(v: Any, d: int = 1) -> str:
        return "—" if v is None else f"{float(v):+.{d}f}%"

    rows = [
        "<tr class=\"bench-row\"><td class=\"sticky-col\">1321保有（調整後・基準）</td>"
        f"<td class=\"num\">{_pct(bench.get('cagr_pct'))}</td><td class=\"num\">{float(bench.get('sharpe') or 0):.2f}</td>"
        f"<td class=\"num negative\">{float(bench.get('max_dd_pct') or 0):.1f}%</td>"
        f"<td class=\"num\">{float(bench.get('oos_sharpe') or 0):.2f}</td><td class=\"num\">—</td><td class=\"num\">100%</td><td>—</td></tr>"
    ]
    for r in base_rows:
        key = str(r.get("strategy"))
        g = gates.get(key) or {}
        verdict = '<span class="badge positive">合格</span>' if g.get("passed") else '<span class="badge negative">不採用</span>'
        rows.append(
            f"<tr><td class=\"sticky-col\">{escape(_LOWVOL_LABELS.get(key, key))}</td>"
            f"<td class=\"num {_ratio_cls(r.get('cagr_pct'))}\">{_pct(r.get('cagr_pct'))}</td>"
            f"<td class=\"num\">{float(r.get('sharpe') or 0):.2f}</td>"
            f"<td class=\"num negative\">{float(r.get('max_dd_pct') or 0):.1f}%</td>"
            f"<td class=\"num\">{float(r.get('oos_sharpe') or 0):.2f}</td>"
            f"<td class=\"num\">{'—' if r.get('profit_factor') is None else format(float(r['profit_factor']), '.2f')}</td>"
            f"<td class=\"num\">{float(r.get('avg_invested_pct') or 0):.0f}%</td>"
            f"<td>{verdict}</td></tr>"
        )
    gate_head = "".join(f"<th>{escape(v)}</th>" for v in _GATE_LABELS.values())
    gate_rows = "".join(
        f"<tr><td class=\"sticky-col\">{escape(_LOWVOL_LABELS.get(k, k))}</td>"
        + "".join(
            f"<td>{'✓' if (gates[k].get('gates') or {}).get(gk) else '✗'}</td>" for gk in _GATE_LABELS
        )
        + "</tr>"
        for k in gates
    )
    return (
        "<section><h2>低ボラ＋モメンタムの事前登録検証</h2>"
        f"<p>{escape(str(method.get('period', '')))}・{escape(str(method.get('universe', '')))}・"
        f"{escape(str(method.get('execution', '')))}・{escape(str(method.get('costs', '')))}。"
        "合格基準は結果を見る前に固定し、5つすべてを満たした場合だけフォワード候補とします。</p>"
        '<div class="table-scroll"><table class="data-table"><thead><tr>'
        '<th class="sticky-col">案（片道0.05%）</th><th class="num">年率</th><th class="num">Sharpe</th>'
        '<th class="num">最大DD</th><th class="num">OOS Sharpe</th><th class="num">PF</th><th class="num">平均投資比率</th><th>判定</th>'
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
        '<h3>合格基準ごとの判定</h3><div class="table-scroll"><table class="data-table"><thead><tr>'
        f'<th class="sticky-col">案</th>{gate_head}</tr></thead><tbody>{gate_rows}</tbody></table></div>'
        f"<p class=\"muted small-note\">{escape(str(method.get('period_note', '')))} "
        f"{escape(str(method.get('benchmark_note', '')))}</p>"
        '<p><a href="lowvol_pit_verification.json">検証JSONを見る</a></p></section>'
    )


def _strategy_batch_section(path: Path) -> str:
    """Pre-registered idea batch: one row per idea with verdict, benchmark first."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    b = doc.get("benchmark") or {}

    def _pct(v: Any) -> str:
        return "—" if v is None else f"{float(v):+.1f}%"

    def _num(v: Any, d: int) -> str:
        return "—" if v is None else f"{float(v):.{d}f}"

    def _row(label: str, group: str, r: dict[str, Any], verdict: str, note: str, cls: str = "") -> str:
        return (
            f"<tr{cls}><td class=\"sticky-col\">{escape(label)}</td><td>{escape(group)}</td>"
            f"<td class=\"num {_ratio_cls(r.get('cagr_pct'))}\">{_pct(r.get('cagr_pct'))}</td>"
            f"<td class=\"num\">{_pct(r.get('first_half_cagr_pct'))}</td>"
            f"<td class=\"num\">{_pct(r.get('second_half_cagr_pct'))}</td>"
            f"<td class=\"num negative\">{float(r.get('max_dd_pct') or 0):.1f}%</td>"
            f"<td class=\"num\">{_num(r.get('sharpe'), 2)}</td>"
            f"<td class=\"num\">{_num(r.get('profit_factor'), 2)}</td>"
            f"<td>{verdict}</td><td class=\"muted wrap\">{escape(note)}</td></tr>"
        )

    rows = [_row(str(b.get("label", "基準")), "基準", b, "—", "", ' class="bench-row"')]
    order = {"有望候補（要フォワード）": 0, "条件付き候補": 1, "不採用": 2}
    for r in sorted(doc.get("rows") or [], key=lambda x: (order.get(x.get("verdict"), 3), -float(x.get("cagr_pct") or 0))):
        v = str(r.get("verdict", ""))
        badge = "positive" if v.startswith("有望") else "" if v.startswith("条件付き") else "negative"
        rows.append(_row(str(r.get("label")), str(r.get("group")), r, f'<span class="badge {badge}">{escape(v)}</span>', str(r.get("note", ""))))
    rob = doc.get("robustness_bnf") or {}
    rob_items = "".join(f"<li>{escape(str(v))}</li>" for v in rob.values())
    return (
        "<section><h2>アイデア一括検証（2026-12-05・事前登録）</h2>"
        f"<p>{escape(str(doc.get('period', '')))}。合格基準：{escape(str(doc.get('gates', '')))}。"
        "論文・証券会社レポート・botter・5ch株板（cis・BNF）から集めた案を、結果を見る前に条件を固定して一度だけ検証しました。"
        "PFは個別株・機械学習が確定取引ベース、1321系は日次損益ベースです。</p>"
        '<div class="table-scroll"><table class="data-table"><thead><tr>'
        '<th class="sticky-col">案</th><th>対象</th><th class="num">年率</th><th class="num">前半</th><th class="num">後半</th>'
        '<th class="num">最大DD</th><th class="num">Sharpe</th>'
        '<th class="num" title="個別株・機械学習は確定取引の総利益÷総損失、1321系は日次損益ベース">PF</th><th>判定</th><th>メモ</th>'
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
        f"<h3>BNF型（深い乖離）の頑健性チェック</h3><ul>{rob_items}</ul>"
        '<p class="muted small-note">有望候補も生存者バイアス（上場廃止銘柄の欠落）が残る過去データの結果です。'
        "フォワードテストで確認するまで採用しません。</p>"
        '<p><a href="strategy_batch_20261205.json">一括検証の要約JSON</a> · '
        '<a href="xsec_batch_verification.json">個別株</a> · <a href="us_contrarian_verification.json">米国逆張り</a> · '
        '<a href="index_anomalies_verification.json">1321アノマリー</a> · '
        '<a href="calendar_leverage_verification.json">カレンダー・レバレッジ</a> · <a href="ml_rank_verification.json">機械学習</a></p></section>'
    )
