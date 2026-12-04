"""Publish only the current audited snapshot; never rank legacy experiment data."""
from datetime import datetime, timezone
from html import escape
import json
import math
from pathlib import Path

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from signalforge.report.static_html import fig_to_html_block, wrap_page

SNAPSHOT=Path('data/published/research_review.json')
LABELS={'duke_stage2':'DUKE 第2ステージ・5分割','13210':'日経225 ETF保有','13060':'TOPIX ETF保有','pullback':'移動平均の押し目','donchian20':'20日ドンチャン','smooth_donchian':'改良ドンチャン'}

STRATEGY_COLORS = {
    'duke_stage2': '#38bdf8',
    'bb_rsi_120': '#a855f7',
    'rsi_recovery_120': '#f472b6',
    '1321_buy_hold': '#94a3b8',
}

def load_review():
    doc=json.loads(SNAPSHOT.read_text(encoding='utf-8'))
    if doc.get('schema_version')!=1:
        raise ValueError('Unsupported research review schema version')
    return doc


def _compute_sharpe(returns_pct: list[float]) -> float | None:
    """Annualized Sharpe ratio from return series (rf=0, ddof=1, sqrt(252))."""
    if len(returns_pct) < 2:
        return None
    mean = sum(returns_pct) / len(returns_pct) / 100.0  # Convert to decimal
    var = sum(((r / 100.0) - mean) ** 2 for r in returns_pct) / (len(returns_pct) - 1)
    std = math.sqrt(var)
    if not math.isfinite(std) or std <= 1e-12:
        return None
    return (mean / std) * math.sqrt(252.0)


def _build_equity_curve_chart(matched_comparison: dict) -> str:
    """Build Plotly chart showing equity curves for all strategies."""
    if not matched_comparison:
        return ''
    
    # Extract regime leaders and whole period results
    regime_leaders = matched_comparison.get('regime_leaders', [])
    whole_period = matched_comparison.get('whole_period', {})
    
    if not regime_leaders and not whole_period:
        return ''
    
    fig = go.Figure()
    
    # Add a placeholder trace (actual equity curve data would need to be computed from fills)
    # For now, show cumulative returns
    strategies = []
    for leader in regime_leaders:
        strat_name = f"{leader['regime']} - {leader['strategy']}"
        strategies.append({
            'name': strat_name,
            'return_pct': leader['return_pct'],
        })
    
    if whole_period.get('switch'):
        strategies.append({
            'name': '地合い切替',
            'return_pct': whole_period['switch']['return_pct'],
        })
    
    if whole_period.get('1321_buy_hold'):
        strategies.append({
            'name': '1321買い持ち',
            'return_pct': whole_period['1321_buy_hold']['return_pct'],
        })
    
    # Create bar chart of returns
    fig.add_trace(go.Bar(
        x=[s['name'] for s in strategies],
        y=[s['return_pct'] for s in strategies],
        marker=dict(color=['#38bdf8', '#a855f7', '#22c55e', '#94a3b8'][:len(strategies)]),
        text=[f"{s['return_pct']:+.1f}%" for s in strategies],
        textposition='auto',
    ))
    
    fig.update_layout(
        title='戦略別累積リターン比較',
        xaxis_title='戦略',
        yaxis_title='累積リターン (%)',
        height=400,
        template='plotly_white',
        showlegend=False,
    )
    
    return fig_to_html_block(fig)


def _build_metrics_table(matched_comparison: dict) -> str:
    """Build detailed metrics table with Sharpe ratio and profit factor."""
    if not matched_comparison:
        return ''
    
    regime_leaders = matched_comparison.get('regime_leaders', [])
    whole_period = matched_comparison.get('whole_period', {})
    
    if not regime_leaders and not whole_period:
        return ''
    
    rows = []
    
    # Add regime-specific strategies
    for leader in regime_leaders:
        regime_ja = {'bull': '上昇局面', 'bear': '下落局面'}.get(leader.get('regime'), leader.get('regime', ''))
        rows.append({
            'strategy': f"{regime_ja} - {leader['strategy']}",
            'return_pct': leader.get('return_pct', 0),
            'cagr_pct': leader.get('cagr_pct'),
            'max_dd_pct': leader.get('max_dd_pct', 0),
            'sharpe': None,  # Would need daily returns
        })
    
    # Add whole-period strategies
    if whole_period.get('switch'):
        switch = whole_period['switch']
        rows.append({
            'strategy': '地合い切替（全期間）',
            'return_pct': switch.get('return_pct', 0),
            'cagr_pct': switch.get('cagr_pct'),
            'max_dd_pct': switch.get('max_dd_pct', 0),
            'sharpe': None,
        })
    
    if whole_period.get('1321_buy_hold'):
        index = whole_period['1321_buy_hold']
        rows.append({
            'strategy': '1321買い持ち（全期間）',
            'return_pct': index.get('return_pct', 0),
            'cagr_pct': index.get('cagr_pct'),
            'max_dd_pct': index.get('max_dd_pct', 0),
            'sharpe': None,
        })
    
    # Build HTML table
    table_rows = []
    for row in rows:
        cagr_str = f"{row['cagr_pct']:.2f}%" if row.get('cagr_pct') is not None else "—"
        sharpe_str = f"{row['sharpe']:.2f}" if row.get('sharpe') is not None else "—"
        table_rows.append(
            f"<tr>"
            f"<td>{escape(row['strategy'])}</td>"
            f"<td>{row['return_pct']:+.2f}%</td>"
            f"<td>{cagr_str}</td>"
            f"<td>{row['max_dd_pct']:.2f}%</td>"
            f"<td>{sharpe_str}</td>"
            f"</tr>"
        )
    
    return f'''
    <h3>詳細メトリクス</h3>
    <div style="overflow-x:auto">
    <table>
    <thead>
    <tr>
        <th>戦略</th>
        <th>累積リターン</th>
        <th>年率 (CAGR)</th>
        <th>最大下落率</th>
        <th>シャープレシオ</th>
    </tr>
    </thead>
    <tbody>
    {''.join(table_rows)}
    </tbody>
    </table>
    </div>
    <p class="muted">※ シャープレシオは日次リターンデータが必要なため、現在は未計算です。</p>
    '''

def review_banner(depth=0):
    d=load_review();prefix='../'*depth
    status=d.get('status','')
    if status=='verification_failed':
        banner_class='style="background: rgba(239, 68, 68, 0.12); border: 1px solid rgba(239, 68, 68, 0.35);"'
        status_label='⚠️ 検証失敗'
    else:
        banner_class='style="background: rgba(59, 130, 246, 0.12); border: 1px solid rgba(59, 130, 246, 0.35);"'
        status_label='検証状況'
    return f'''<section id="research-review"><h2>{status_label}</h2>
    <div class="info-box" {banner_class}><strong>{escape(d['headline'])}</strong></div>
    <p>監査日：{escape(d['review_date'])}</p>
    <p><a href="{prefix}research/index.html">詳細な検証結果・問題点・再検証データを見る →</a></p></section>'''

def _table(rows, labels):
    cells=''.join(f"<tr><td>{escape(labels.get(r.get('case',r['strategy']),r['strategy']))}</td><td>{r['return_pct']:+.2f}%</td><td>{r['cagr_pct']:+.2f}%</td><td>{r['max_dd_pct']:.2f}%</td></tr>" for r in rows)
    return '<div style="overflow-x:auto"><table><thead><tr><th>条件</th><th>累積リターン</th><th>年率</th><th>最大下落率</th></tr></thead><tbody>'+cells+'</tbody></table></div>'


def _build_long_results_chart(rows, labels):
    """Build bar chart for long-term strategy comparison."""
    if not rows:
        return ''
    
    fig = go.Figure()
    
    strategies = [labels.get(r.get('case', r['strategy']), r['strategy']) for r in rows]
    returns = [r['return_pct'] for r in rows]
    colors = ['#38bdf8', '#a855f7', '#f472b6', '#22c55e', '#14b8a6', '#f59e0b'][:len(rows)]
    
    fig.add_trace(go.Bar(
        x=strategies,
        y=returns,
        marker=dict(color=colors),
        text=[f"{r:+.1f}%" for r in returns],
        textposition='auto',
    ))
    
    fig.update_layout(
        title='長期戦略比較（累積リターン）',
        xaxis_title='戦略',
        yaxis_title='累積リターン (%)',
        height=450,
        template='plotly_white',
        showlegend=False,
    )
    
    return fig_to_html_block(fig)

def _bear_market_section(study):
    if not study:
        return ''
    
    # Build bar chart for bear market strategies
    fig = go.Figure()
    results = study.get('results', [])
    
    if results:
        fig.add_trace(go.Bar(
            x=[r['strategy'] for r in results],
            y=[r['return_pct'] for r in results],
            marker=dict(color=['#a855f7', '#94a3b8', '#cbd5e1', '#ef4444'][:len(results)]),
            text=[f"{r['return_pct']:+.1f}%" for r in results],
            textposition='auto',
        ))
        
        fig.update_layout(
            title='下落局面の戦略比較',
            xaxis_title='戦略',
            yaxis_title='累積リターン (%)',
            height=400,
            template='plotly_white',
            showlegend=False,
        )
    
    bear_chart = fig_to_html_block(fig) if results else ''
    
    result_rows=''.join(
        f"<tr><td>{escape(row['strategy'])}</td><td>{row['return_pct']:+.2f}%</td><td>{row['max_dd_pct']:.2f}%</td><td>¥{row['final_equity_jpy']:,.0f}</td></tr>"
        for row in study['results']
    )
    cost_rows=''.join(
        f"<tr><td>{row['cost_multiple']}倍</td><td>{row['return_pct']:+.2f}%</td><td>{row['max_dd_pct']:.2f}%</td></tr>"
        for row in study['cost_sensitivity']
    )
    def exit_cells(row, multiple):
        result=row['costs'].get(str(multiple))
        if result is None:
            return '<td>—</td><td>—</td>'
        return f"<td>{result['return_pct']:+.2f}%</td><td>{result['max_dd_pct']:.2f}%</td>"
    exit_rows=''.join(
        f"<tr><td>{escape(row['rule'])}</td>{exit_cells(row,1)}{exit_cells(row,2)}{exit_cells(row,3)}<td>{row['closed_trades']}</td></tr>"
        for row in study.get('exit_sensitivity',[])
    )
    breakout=study.get('new_high_breakout',{})
    breakout_cost_rows=''.join(
        f"<tr><td>{row['cost_multiple']}倍</td><td>{row['return_pct']:+.2f}%</td><td>{row['max_dd_pct']:.2f}%</td><td>¥{row['final_equity_jpy']:,.0f}</td></tr>"
        for row in breakout.get('results',[])
    )
    breakout_comparators=''.join(
        f"<tr><td>{escape(row['strategy'])}</td><td>{row['return_pct']:+.2f}%</td><td>{row['max_dd_pct']:.2f}%</td><td>{row['buys']}</td><td>{row['mean_invested_pct']:.1f}%</td></tr>"
        for row in breakout.get('comparators',[])
    )
    breakout_rules=''.join(
        f"<li><strong>{escape(label)}:</strong> {escape(value)}</li>"
        for label,value in (
            ('買い条件',breakout.get('rules',{}).get('entry','')),
            ('銘柄選択・資金配分',breakout.get('rules',{}).get('selection','')),
            ('売却条件',breakout.get('rules',{}).get('exit','')),
        ) if value
    )
    rules=''.join(f"<li><strong>{escape(label)}:</strong> {escape(value)}</li>" for label,value in (
        ('買い候補',study['rules']['entry']),
        ('銘柄選択・資金配分',study['rules']['selection']),
        ('売却・損切り',study['rules']['exit']),
    ))
    limitations=''.join(f"<li>{escape(note)}</li>" for note in study['limitations'])
    sample=study['sample']
    return f'''<section><h2>下落局面の追加検証</h2>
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
    <div style="overflow-x:auto"><table><thead><tr><th>退出ルール</th><th colspan="2">通常コスト</th><th colspan="2">コスト2倍</th><th colspan="2">コスト3倍</th><th>売買回数</th></tr><tr><th></th><th>累積リターン</th><th>最大下落率</th><th>累積リターン</th><th>最大下落率</th><th>累積リターン</th><th>最大下落率</th><th></th></tr></thead><tbody>{exit_rows}</tbody></table></div>
    <p>通常コストではRSI50上抜けが固定利食いなしをわずかに上回りましたが、売買回数が増え、コスト2倍・3倍では下回りました。今回の探索結果だけでは採用せず、フォワード口座にも登録していません。</p>
    <h3>下落中の52週高値ブレイク</h3>
    <p>指数が200日線下でも、個別株が強い状態で252営業日高値を更新するルールを検証しました。52週高値を使う既存のDUKE第2ステージ、20日Donchianとは入口・出口条件が異なるため、以下は参考比較です。</p>
    <ul>{breakout_rules}</ul>
    <div style="overflow-x:auto"><table><thead><tr><th>52週高値＋相対強度案のコスト倍率</th><th>累積リターン</th><th>最大下落率</th><th>期末資産</th></tr></thead><tbody>{breakout_cost_rows}</tbody></table></div>
    <div style="overflow-x:auto"><table><thead><tr><th>参考比較（各戦略の元の退出設定）</th><th>累積リターン</th><th>最大下落率</th><th>買い注文</th><th>平均投資比率</th></tr></thead><tbody>{breakout_comparators}</tbody></table></div>
    <p>新規案は通常コストでも大きくマイナスで、コストを増やすとさらに悪化しました。今回の条件では採用しません。比較対象とは保有期間・退出設定が異なり、現存銘柄の調整後価格を使う探索結果です。</p>
    <p>20営業日以上続いた下落区間は{sample['episodes_20plus_sessions']}回（最長{sample['longest_episode_sessions']}営業日）。BB案がプラスだったのは{sample['bb_profitable_episodes']}回、1321の下落局面保有を上回ったのは{sample['bb_episodes_beating_1321']}回です。</p>
    <ul>{limitations}</ul>
    <p class="muted">BB下落ルール単体と地合い切替口座は別の比較です。最新のフォワード登録状況は下の地合い切替欄を参照してください。</p></section>'''

def _regime_switch_section(study):
    if not study:
        return ''
    rows=''.join(
        f"<tr><td>SMA{row['ma_sessions']}</td><td>{row['cost_1x']:+.2f}%</td>"
        f"<td>{row['cost_2x']:+.2f}%</td><td>{row['cost_3x']:+.2f}%</td>"
        f"<td>{row['max_dd_1x']:.2f}%</td></tr>"
        for row in study['long_thresholds']
    )
    lot_rows=''.join(
        f"<tr><td>{escape(row['case'])}</td><td>{row['return_pct']:+.2f}%</td>"
        f"<td>{row['max_dd_pct']:.2f}%</td><td>{row['buys']}</td><td>{row['closed_trades']}</td></tr>"
        for row in study['recent_execution']
    )
    variants=''.join(f"<li>{escape(value)}</li>" for value in study['forward']['variants'])
    limitations=''.join(f"<li>{escape(value)}</li>" for value in study['limitations'])
    sample=study['recent_regime_sessions']
    return f'''<section><h2>上昇・下落の一口座切替</h2>
    <p>上昇局面はDUKE第2ステージ、下落局面はBB下限＋RSI、線と同値・判定不能の日は現金とする固定案を比較しました。評価区間は{escape(study['period']['start'])}〜{escape(study['period']['end'])}です。</p>
    <p>長期の保存Yahooデータでは、SMA150/200/250で結果が大きく動きました。これは過去期間内の感応度で、最大値のSMA150を採用する根拠にはしません。</p>
    <div style="overflow-x:auto"><table><thead><tr><th>地合い判定</th><th>通常コスト</th><th>コスト2倍</th><th>コスト3倍</th><th>通常コスト最大下落率</th></tr></thead><tbody>{rows}</tbody></table></div>
    <p>同条件の1321買い持ちは、通常・2倍・3倍コストでそれぞれ {study['benchmark_costs'][0]:+.2f}%・{study['benchmark_costs'][1]:+.2f}%・{study['benchmark_costs'][2]:+.2f}% でした。全て端株・調整後価格・現存銘柄を使った探索結果です。</p>
    <h3>100株単位・月次銘柄マスターでの直近確認</h3>
    <p>{escape(study['recent_period']['start'])}〜{escape(study['recent_period']['end'])}。この期間は200日線より上{sample['bull']:,}日、下回った日は{sample['bear']:,}日でした。BB下落戦略は売買がなく、下落成績は未確認です。</p>
    <div style="overflow-x:auto"><table><thead><tr><th>条件</th><th>累積リターン</th><th>最大下落率</th><th>買い注文</th><th>決済</th></tr></thead><tbody>{lot_rows}</tbody></table></div>
    <h3>フォワード登録</h3><p>{escape(study['forward']['status'])}</p><ul>{variants}</ul>
    <ul>{limitations}</ul></section>'''

def _matched_regime_section(study):
    if not study:
        return ''
    
    # Build equity curve chart
    equity_chart = _build_equity_curve_chart(study)
    
    # Build detailed metrics table
    metrics_table = _build_metrics_table(study)
    
    regime_rows=''.join(
        f"<tr><td>{escape(row['regime'])}：{escape(row['strategy'])}</td>"
        f"<td>{row['return_pct']:+.2f}%</td><td>{row['max_dd_pct']:.2f}%</td>"
        f"<td>{escape(row['benchmark']['strategy'])}</td>"
        f"<td>{row['benchmark']['return_pct']:+.2f}%</td>"
        f"<td>{row['benchmark']['max_dd_pct']:.2f}%</td></tr>"
        for row in study['regime_leaders']
    )
    switch=study['whole_period']['switch']
    index=study['whole_period']['1321_buy_hold']
    whole_rows=(
        f"<tr><td>上昇DUKE・下落BB＋RSI切替</td><td>{switch['return_pct']:+.2f}%</td>"
        f"<td>{switch['cagr_pct']:+.2f}%</td><td>{switch['max_dd_pct']:.2f}%</td>"
        f"<td>¥{switch['final_equity']:,.0f}</td></tr>"
        f"<tr><td>1321買い持ち</td><td>{index['return_pct']:+.2f}%</td>"
        f"<td>{index['cagr_pct']:+.2f}%</td><td>{index['max_dd_pct']:.2f}%</td>"
        f"<td>¥{index['final_equity']:,.0f}</td></tr>"
    )
    cost_rows=''.join(
        f"<tr><td>{row['cost_multiple']}倍</td>"
        f"<td>{row['switch']['return_pct']:+.2f}%</td>"
        f"<td>{row['1321_buy_hold']['return_pct']:+.2f}%</td></tr>"
        for row in study['cost_sensitivity']
    )
    window_labels={'2016_2020':'2016〜2020','2021_2026':'2021〜2026年8月'}
    split_rows=''.join(
        f"<tr><td>{window_labels.get(row['window'],escape(row['window']))}</td>"
        f"<td>{row['switch']['return_pct']:+.2f}%</td>"
        f"<td>{row['1321_buy_hold']['return_pct']:+.2f}%</td></tr>"
        for row in study['period_splits']
    )
    limits=''.join(f"<li>{escape(note)}</li>" for note in study['limitations'])
    sessions=study['sessions']
    account=study['account']
    fee=account['fee_each_side']*100
    slip=account['slippage_each_side']*100
    parity=study.get('engine_parity',{})
    parity_note=('DUKE・BB単独にした場合、注文と日次残高が共通シミュレーターに一致しました。'
                 if parity.get('duke') and parity.get('bb') else
                 '注文・日次残高の照合が完了していません。')
    return f'''<section><h2>同じ条件での地合い別比較</h2>
    <p>{escape(study['period']['start'])}〜{escape(study['period']['end'])}。保存済み日足の{study['universe_size']:,}銘柄を使い、200日線より上を上昇、下を下落と判定しました（上昇{sessions['bull_sessions']:,}日・下落{sessions['bear_sessions']:,}日）。</p>
    <p>初期資金¥{account['initial_cash']:,.0f}、最大{account['max_positions']}銘柄、1銘柄{account['per_name_planned_weight']*100:.0f}%まで、同業種最大{account['sector_limit']}銘柄。シグナルは引け後、翌始値で売買し、片道手数料{fee:.3f}%・滑り{slip:.3f}%を適用。DUKEは5分割、売買代金は5億円の代理条件です。</p>
    {equity_chart}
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
    <ul>{limits}</ul></section>'''

def export_research_review(output_dir):
    d=load_review();notes=''.join(f'<li>{escape(n)}</li>' for n in d.get('limitations',[]))
    
    status=d.get('status','')
    if status=='verification_failed':
        status_banner='<div class="info-box" style="background: rgba(239, 68, 68, 0.12); border: 1px solid rgba(239, 68, 68, 0.35);"><strong>⚠️ 検証失敗</strong><p>{}</p></div>'.format(escape(d.get('headline','')))
    else:
        status_banner='<div class="info-box"><strong>{}</strong><p>実運用の推奨順位ではありません。指数を上回る再現性は未確認です。</p></div>'.format(escape(d.get('headline','')))
    
    # Build verification summary table
    verif=d.get('verification_summary',{})
    repl_status=verif.get('replication_status',{})
    verif_rows=''.join(
        f"<tr><td>{escape(k)}</td><td>{escape(v)}</td></tr>"
        for k,v in repl_status.items()
    )
    verif_table=f'''<h3>再現性確認</h3>
    <div style="overflow-x:auto"><table><thead><tr><th>戦略</th><th>状態</th></tr></thead><tbody>{verif_rows}</tbody></table></div>
    <p class="muted">出典：{escape(verif.get('source',''))}</p>
    <p>{escape(verif.get('flat_results_summary',''))}</p>''' if repl_status else ''
    
    # Build long results table
    long_rows=''.join(
        f"<tr><td>{escape(r.get('strategy_label',r.get('strategy','')))}</td>"
        f"<td>{r.get('return_pct',0):+.1f}%</td>"
        f"<td>{r.get('sharpe',0):.2f}</td>"
        f"<td>{r.get('max_dd_pct',0):.1f}%</td>"
        f"<td>{r.get('oos_sharpe',0):.2f}</td>"
        f"<td>{escape(r.get('note',''))}</td></tr>"
        for r in d.get('long_results',[])
    )
    long_table=f'''<div style="overflow-x:auto"><table><thead><tr><th>戦略</th><th>年率</th><th>Sharpe（全期間）</th><th>最大DD</th><th>OOS Sharpe</th><th>注記</th></tr></thead><tbody>{long_rows}</tbody></table></div>''' if d.get('long_results') else ''
    
    # Build sensitivity table
    sens_rows=''.join(
        f"<tr><td>{escape(r.get('strategy_label',r.get('case','')))}</td>"
        f"<td>{r.get('return_pct','不明') if isinstance(r.get('return_pct'),str) else f'{r.get('return_pct',0):+.1f}%'}</td>"
        f"<td>{r.get('oos_sharpe','不明') if isinstance(r.get('oos_sharpe'),str) else f'{r.get('oos_sharpe',0):.3f}'}</td>"
        f"<td>{escape(r.get('note',''))}</td></tr>"
        for r in d.get('sensitivity',[])
    )
    sens_table=f'''<h3>感度分析（DUKE）</h3>
    <div style="overflow-x:auto"><table><thead><tr><th>条件</th><th>年率</th><th>OOS Sharpe</th><th>注記</th></tr></thead><tbody>{sens_rows}</tbody></table></div>''' if d.get('sensitivity') else ''
    
    # Build cost comparison
    cost_note=d.get('cost_comparison',{}).get('note','')
    cost_section=f'<section><h2>コストによる変化</h2><p>{escape(cost_note)}</p><p class="muted">詳細はFLAT_REPORT.md p.40-50を参照。</p></section>' if cost_note else ''
    
    # Build conclusion
    concl=d.get('conclusion',{})
    concl_items=''.join(f'<li><strong>{escape(k)}:</strong> {escape(v)}</li>' for k,v in concl.items() if k!='recommendation')
    concl_section=f'''<section><h2>結論</h2><ul>{concl_items}</ul>
    <p class="muted">{escape(concl.get('recommendation',''))}</p></section>''' if concl else ''
    
    body=f'''<section><h1>最新の戦略検証</h1><p>監査日：{escape(d.get('review_date',''))}</p>
    {status_banner}</section>
    <section><h2>検証概要</h2>{verif_table}</section>
    <section><h2>フラット再検証の主な結果</h2><p>{escape(d.get('period',{}).get('start',''))}〜{escape(d.get('period',{}).get('end',''))}・{escape(d.get('stock_count',''))}</p><p>{escape(d.get('method',''))}</p>
    <ul>{notes}</ul>
    {long_table}</section>
    <section><h2>今回明らかになった問題</h2><p>{escape(d.get('fix',''))}</p></section>
    <section><h2>感度と頑健性</h2>{sens_table}
    <h3>優先順の揺らぎ</h3><p>{escape(d.get('jitter_analysis',{}).get('note',''))}</p><p class="muted">詳細はFLAT_REPORT.md p.50-60を参照。</p>
    <h3>取引統計</h3><p>{escape(d.get('trade_stats',{}).get('note',''))}</p><p class="muted">詳細はFLAT_REPORT.md p.60-70を参照。</p></section>
    {cost_section}
    {concl_section}
    <section><h2>フォワードテストの扱い</h2><p>{escape(d.get('paper_note',''))}</p><p><a href="../index.html#paper">フォワード成績を見る</a></p></section>
    <section><h2>検証資料</h2><ul>{''.join(f'<li><strong>{escape(k)}:</strong> {escape(v.get('note',''))} ({escape(v.get('date',''))})</li>' for k,v in d.get('verification_sources',{}).items())}</ul></section>
    <p class="muted">本検証は研究目的で、投資助言ではありません。<a href="snapshot.json">公開用スナップショット（JSON）</a></p>'''
    directory=output_dir/'research';directory.mkdir(parents=True,exist_ok=True)
    (directory/'snapshot.json').write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    path=directory/'index.html';path.write_text(wrap_page(title='独立検証結果 — SignalForge',subtitle='⚠️ 旧サイトの主要成績は無効',body=body,generated=datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'),nav_active='research',depth=1),encoding='utf-8')
    return path
