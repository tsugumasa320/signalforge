"""戦略エクスプローラー（research/explorer.html）：検証結果をブラウザで絞り込み・並べ替え・比較できるページ。

データは data/published の JSON から作って HTML に埋め込む（外部ライブラリなし。グラフは素の SVG）。
- signal_test_verification.json   : 資金を考えないシグナル検証（全戦略×対象銘柄）
- robustness_verification.json    : ロバスト性の3項目（PBO・DSR・損益分岐コスト）
- izanami_reports.json            : 月ごとの傾向（季節性）
- combo_search_verification.json  : 組み合わせ・パラメータ調整
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from signalforge.report.static_html import wrap_page

PUB = Path("data/published")


def _load(name: str) -> dict[str, Any] | None:
    p = PUB / name
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _r(x: Any, n: int = 4) -> Any:
    return round(x, n) if isinstance(x, (int, float)) else x


def build_data() -> dict[str, Any]:
    sig = _load("signal_test_verification.json") or {}
    rob = _load("robustness_verification.json") or {}
    iz = _load("izanami_reports.json") or {}
    combo = _load("combo_search_verification.json") or {}
    rows = []
    for r in sig.get("results", []):
        g = sig.get("gates", {}).get(r["key"], {})
        rows.append({
            "key": r["key"], "style": r["style"], "name": r["name"], "uni": r["universe_name"], "pass": bool(g.get("passed")),
            "n": r["trades"], "win": _r(r["win_rate"]), "aw": _r(r["avg_win_pct"]), "al": _r(r["avg_loss_pct"]),
            "e": _r(r["expectancy_pct"], 5), "e1": _r(r["h1_expectancy_pct"], 5), "e2": _r(r["h2_expectancy_pct"], 5),
            "e3": _r(r.get("expectancy_slip030_pct"), 5), "pf": r["profit_factor"], "pf1": r["h1_profit_factor"], "pf2": r["h2_profit_factor"],
            "sh": r["curve_sharpe"], "sh1": r["curve_first_half_sharpe"], "sh2": r["curve_second_half_sharpe"],
            "dd": _r((r["curve_max_dd_pct"] or 0) / 100), "hold": r["avg_hold_days"], "maxpos": r["max_open_positions"],
        })
    curves = {}
    for k, cv in sig.get("monthly_equity", {}).items():
        months = sorted(cv)
        curves[k] = {"m": months, "v": [cv[m] for m in months]}
    season = {}
    names = {"V1_buy_hold": "1321買い持ち", "X4_bnf_deep_kairi": "BNF型", "X5_low_price": "低位株"}
    for key, label in names.items():
        mr = iz.get("strategies", {}).get(key, {}).get("monthly_returns", {})
        by = {m: [] for m in range(1, 13)}
        for _y, months in mr.items():
            for m, v in months.items():
                if v is not None:
                    by[int(m)].append(v)
        season[label] = [{"avg": _r(sum(v) / len(v), 5) if v else None, "pos": _r(sum(1 for x in v if x > 0) / len(v), 3) if v else None,
                          "n": len(v)} for v in (by[m] for m in range(1, 13))]
    combos = []
    names_c = {"K1_bnf_sweep": "BNF型＋空き現金を1321で運用", "K2_bnf_1321_half": "BNF型と1321を半々", "K3_bnf_low_half": "BNF型と低位株を半々",
               "K4_bnf_low_1321": "BNF型・低位株・1321を3等分", "K5_bnfsweep_low": "（BNF型＋空き現金1321）と低位株を半々",
               "BNF_base": "BNF型（単体）", "LOW_base": "低位株（単体）", "T_bnf_tuned": "BNF型をパラメータ調整", "T_low_tuned": "低位株をパラメータ調整"}
    for r in combo.get("results", []):
        g = combo.get("gates", {}).get(r["strategy"], {})
        combos.append({"name": names_c.get(r["strategy"], r["strategy"]), "params": r.get("params", ""), "pass": bool(g.get("passed")),
                       "cagr": r["cagr_pct"], "h1": r["first_half_cagr_pct"], "h2": r["second_half_cagr_pct"], "sh": r["sharpe"],
                       "dd": r["max_dd_pct"], "pf": r.get("profit_factor"), "pfd": r["profit_factor_daily"]})
    combo_curves = {names_c.get(k, k): {"m": sorted(v), "v": [v[m] for m in sorted(v)]}
                    for k, v in combo.get("monthly_equity", {}).items() if k in names_c or k == "1321_buy_hold"}
    b = sig.get("benchmark", {})
    return {
        "generated": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "bench": {"sh1": b.get("first_half_sharpe"), "sh2": b.get("second_half_sharpe"), "sh": b.get("sharpe")},
        "rows": rows, "curves": curves, "season": season, "combos": combos, "combo_curves": combo_curves,
        "combo_bench": combo.get("benchmark", {}),
        "robust": rob.get("targets", {}), "criteria": rob.get("criteria", {}), "n_trials": rob.get("n_trials"),
    }


PAGE_CSS = """
.ex-tabs{display:flex;gap:.4rem;flex-wrap:wrap;margin:0 0 1rem}
.ex-tabs button{background:var(--card);color:var(--text);border:1px solid #334155;border-radius:6px;padding:.45rem .8rem;cursor:pointer;font-size:.9rem}
.ex-tabs button.on{background:var(--accent);border-color:var(--accent)}
.ex-panel{display:none}.ex-panel.on{display:block}
.ex-filters{display:flex;gap:.8rem 1.2rem;flex-wrap:wrap;align-items:center;margin:.5rem 0 1rem;font-size:.88rem}
.ex-filters label{cursor:pointer}
.ex-filters select{background:var(--card);color:var(--text);border:1px solid #334155;border-radius:4px;padding:.2rem .4rem}
.ex-table{width:100%;border-collapse:collapse;font-size:.82rem}
.ex-table th{position:sticky;top:0;background:#0b1220;cursor:pointer;user-select:none;white-space:nowrap;text-align:right;padding:.4rem .5rem;border-bottom:1px solid #334155}
.ex-table th.l,.ex-table td.l{text-align:left}
.ex-table td{text-align:right;padding:.35rem .5rem;border-bottom:1px solid #1e293b;white-space:nowrap}
.ex-table tr:hover td{background:#16233a}
.ex-table tr.sel td{background:#1d3357}
.ex-wrap{max-height:520px;overflow:auto;border:1px solid #334155;border-radius:8px}
.pos{color:var(--green)}.neg{color:var(--red)}.mut{color:var(--muted)}
.badge{display:inline-block;padding:.05rem .45rem;border-radius:9px;font-size:.75rem}
.badge.ok{background:#14532d;color:#bbf7d0}.badge.ng{background:#3f1d1d;color:#fecaca}
.tag-rev{color:#93c5fd}.tag-trend{color:#fca5a5}.tag-oc{color:#fde68a}.tag-oth{color:#c4b5fd}
.ex-card{background:var(--card);border:1px solid #334155;border-radius:8px;padding:1rem;margin:1rem 0}
.ex-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:.6rem}
.ex-kv label{display:block;font-size:.72rem;color:var(--muted)}.ex-kv b{font-size:1.1rem}
.ex-note{color:var(--muted);font-size:.8rem}
.ex-svg{width:100%;height:auto;display:block}
.ex-legend{display:flex;flex-wrap:wrap;gap:.3rem 1rem;font-size:.8rem;margin-top:.3rem}
.ex-legend span{cursor:pointer}.ex-legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:4px;vertical-align:middle}
.crit{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:.6rem;margin:.6rem 0}
.crit div{background:#0b1220;border:1px solid #334155;border-radius:6px;padding:.6rem}
.heat td{min-width:64px}
"""

PAGE_JS = r"""
const D = JSON.parse(document.getElementById('ex-data').textContent);
const COLORS = ['#94a3b8','#3b82f6','#f97316','#22c55e','#a855f7','#eab308','#ec4899','#14b8a6','#ef4444'];
const pct = (x, d=1) => x == null ? '—' : (x*100).toFixed(d) + '%';
const num = (x, d=2) => x == null ? '—' : Number(x).toFixed(d);
const cls = x => x == null ? 'mut' : (x > 0 ? 'pos' : (x < 0 ? 'neg' : ''));
const styleCls = s => ({'逆張り':'tag-rev','順張り':'tag-trend','寄り引け':'tag-oc'}[s] || 'tag-oth');
function el(tag, attrs={}, html='') { const e = document.createElement(tag); Object.entries(attrs).forEach(([k,v]) => e.setAttribute(k, v)); e.innerHTML = html; return e; }

// ---- tabs
document.querySelectorAll('.ex-tabs button').forEach(b => b.onclick = () => {
  document.querySelectorAll('.ex-tabs button').forEach(x => x.classList.toggle('on', x === b));
  document.querySelectorAll('.ex-panel').forEach(p => p.classList.toggle('on', p.id === b.dataset.p));
});

// ---- line chart (series: [{name, m:[], v:[]}]), normalised to 100 if norm
function lineChart(target, series, {norm=false, title=''}={}) {
  const W = 900, H = 340, L = 64, R = 16, T = 34, B = 30;
  const months = [...new Set(series.flatMap(s => s.m))].sort();
  const idx = new Map(months.map((m,i) => [m,i]));
  const off = new Set();
  function draw() {
    const vis = series.filter((s,i) => !off.has(i));
    const pts = vis.map(s => { const base = s.v.find(v => v != null) || 1; return s.m.map((m,j) => [idx.get(m), s.v[j] == null ? null : (norm ? s.v[j]/base*100 : s.v[j])]); });
    const all = pts.flat().map(p => p[1]).filter(v => v != null);
    const lo = norm ? Math.min(...all, 100) : 0, hi = Math.max(...all, 1);
    const step = (() => { const s = (hi-lo)/5, p = 10 ** Math.floor(Math.log10(s)); return p * [1,2,2.5,5,10].find(m => m*p >= s); })();
    const t0 = Math.floor(lo/step)*step, t1 = Math.ceil(hi/step)*step;
    const x = i => L + (W-L-R) * i / Math.max(1, months.length-1), y = v => T + (H-T-B) * (1 - (v-t0)/(t1-t0 || 1));
    let s = `<svg class="ex-svg" viewBox="0 0 ${W} ${H}"><text x="${L}" y="20" fill="#e2e8f0" font-size="14">${title}</text>`;
    for (let t = t0; t <= t1 + 1e-9; t += step) s += `<line x1="${L}" x2="${W-R}" y1="${y(t)}" y2="${y(t)}" stroke="#334155"/><text x="${L-6}" y="${y(t)+4}" fill="#94a3b8" font-size="11" text-anchor="end">${norm ? t.toFixed(0) : (t>=1e8? (t/1e8).toFixed(1)+'億' : (t/1e4).toFixed(0)+'万')}</text>`;
    months.forEach((m,i) => { if (m.endsWith('-01') && (+m.slice(0,4)) % 2 === 0) s += `<text x="${x(i)}" y="${H-10}" fill="#94a3b8" font-size="11" text-anchor="middle">${m.slice(0,4)}</text>`; });
    series.forEach((ser, k) => { if (off.has(k)) return; const p = pts[vis.indexOf(ser)]; let d = '', pen = false; p.forEach(([i,v]) => { if (v == null) { pen = false; return; } d += (pen ? 'L' : 'M') + x(i).toFixed(1) + ' ' + y(v).toFixed(1); pen = true; }); s += `<path d="${d}" fill="none" stroke="${COLORS[k % COLORS.length]}" stroke-width="${k===0?2.5:2}"/>`; });
    s += '</svg>';
    target.innerHTML = s;
    const lg = el('div', {class:'ex-legend'});
    series.forEach((ser,k) => { const sp = el('span', {}, `<i style="background:${COLORS[k % COLORS.length]}"></i>${ser.name}`); sp.style.opacity = off.has(k) ? .35 : 1; sp.onclick = () => { off.has(k) ? off.delete(k) : off.add(k); draw(); }; lg.appendChild(sp); });
    target.appendChild(lg);
  }
  draw();
}

function barChart(target, cats, series, {title='', fmt=v => pct(v,1)}={}) {
  const W = 900, H = 300, L = 56, R = 16, T = 34, B = 30;
  const off = new Set();
  function draw() {
    const vis = series.map((s,i) => [s,i]).filter(([s,i]) => !off.has(i));
    const all = vis.flatMap(([s]) => s.v).filter(v => v != null);
    const lo = Math.min(0, ...all), hi = Math.max(0, ...all);
    const step = (() => { const s = (hi-lo)/5 || 0.01, p = 10 ** Math.floor(Math.log10(s)); return p * [1,2,2.5,5,10].find(m => m*p >= s); })();
    const t0 = Math.floor(lo/step)*step, t1 = Math.ceil(hi/step)*step;
    const y = v => T + (H-T-B) * (1 - (v-t0)/(t1-t0 || 1));
    const band = (W-L-R)/cats.length, bw = Math.min(18, band*0.8/Math.max(1,vis.length));
    let s = `<svg class="ex-svg" viewBox="0 0 ${W} ${H}"><text x="${L}" y="20" fill="#e2e8f0" font-size="14">${title}</text>`;
    for (let t = t0; t <= t1 + 1e-9; t += step) s += `<line x1="${L}" x2="${W-R}" y1="${y(t)}" y2="${y(t)}" stroke="${Math.abs(t)<1e-12?'#64748b':'#334155'}"/><text x="${L-6}" y="${y(t)+4}" fill="#94a3b8" font-size="11" text-anchor="end">${fmt(t)}</text>`;
    cats.forEach((c,j) => {
      vis.forEach(([ser,k],q) => { const v = ser.v[j]; if (v == null) return; const x = L + j*band + (band - vis.length*bw)/2 + q*bw; s += `<rect x="${x}" y="${y(Math.max(0,v))}" width="${bw-1}" height="${Math.max(.5,Math.abs(y(v)-y(0)))}" fill="${COLORS[k % COLORS.length]}"><title>${c} ${ser.name}: ${fmt(v)}</title></rect>`; });
      s += `<text x="${L + j*band + band/2}" y="${H-10}" fill="#94a3b8" font-size="11" text-anchor="middle">${c}</text>`;
    });
    s += '</svg>';
    target.innerHTML = s;
    const lg = el('div', {class:'ex-legend'});
    series.forEach((ser,k) => { const sp = el('span', {}, `<i style="background:${COLORS[k % COLORS.length]}"></i>${ser.name}`); sp.style.opacity = off.has(k) ? .35 : 1; sp.onclick = () => { off.has(k) ? off.delete(k) : off.add(k); draw(); }; lg.appendChild(sp); });
    target.appendChild(lg);
  }
  draw();
}

// ---- strategies table
const COLS = [
  ['style','分類','l'], ['name','戦略','l'], ['uni','対象銘柄','l'], ['pass','判定','l'], ['n','取引回数'], ['win','勝率'], ['e','期待値'],
  ['e1','期待値 前半'], ['e2','期待値 後半'], ['e3','期待値 コスト0.3%'], ['pf','PF'], ['sh','Sharpe'], ['sh1','Sharpe 前半'], ['sh2','Sharpe 後半'], ['dd','最大DD'], ['hold','平均保有日数'],
];
let sortKey = 'sh', sortDir = -1, picked = new Set();
const fStyle = new Set(['逆張り','順張り','寄り引け','その他']);
function renderTable() {
  const uni = document.getElementById('f-uni').value, onlyPass = document.getElementById('f-pass').checked, q = document.getElementById('f-q').value.trim();
  let rows = D.rows.filter(r => fStyle.has(r.style) && (!uni || r.uni === uni) && (!onlyPass || r.pass) && (!q || r.name.includes(q)));
  rows.sort((a,b) => { const x = a[sortKey], y = b[sortKey]; if (x == null) return 1; if (y == null) return -1; return (x > y ? 1 : x < y ? -1 : 0) * sortDir; });
  const head = '<tr><th class="l">比較</th>' + COLS.map(([k,l,a]) => `<th data-k="${k}" class="${a||''}">${l}${sortKey===k?(sortDir>0?' ▲':' ▼'):''}</th>`).join('') + '</tr>';
  const body = rows.map(r => `<tr data-key="${r.key}" class="${picked.has(r.key)?'sel':''}"><td class="l"><input type="checkbox" ${picked.has(r.key)?'checked':''}></td>
    <td class="l ${styleCls(r.style)}">${r.style}</td><td class="l">${r.name}</td><td class="l">${r.uni}</td>
    <td class="l">${r.pass?'<span class="badge ok">合格</span>':'<span class="mut">—</span>'}</td>
    <td>${r.n.toLocaleString()}</td><td>${pct(r.win)}</td><td class="${cls(r.e)}">${pct(r.e,2)}</td><td class="${cls(r.e1)}">${pct(r.e1,2)}</td><td class="${cls(r.e2)}">${pct(r.e2,2)}</td>
    <td class="${cls(r.e3)}">${pct(r.e3,2)}</td><td>${num(r.pf)}</td><td class="${r.sh>D.bench.sh?'pos':''}">${num(r.sh)}</td><td>${num(r.sh1)}</td><td>${num(r.sh2)}</td><td class="neg">${pct(r.dd)}</td><td>${num(r.hold,1)}</td></tr>`).join('');
  const t = document.getElementById('ex-table');
  t.innerHTML = head + body;
  document.getElementById('ex-count').textContent = `${rows.length} / ${D.rows.length} 通り表示（合格 ${rows.filter(r=>r.pass).length}）`;
  t.querySelectorAll('th[data-k]').forEach(th => th.onclick = () => { const k = th.dataset.k; sortDir = sortKey === k ? -sortDir : -1; sortKey = k; renderTable(); });
  t.querySelectorAll('tr[data-key]').forEach(tr => {
    tr.querySelector('input').onclick = ev => { ev.stopPropagation(); const k = tr.dataset.key; picked.has(k) ? picked.delete(k) : picked.add(k); renderTable(); renderCompare(); };
    tr.onclick = () => showDetail(tr.dataset.key);
  });
}
function showDetail(key) {
  const r = D.rows.find(x => x.key === key), box = document.getElementById('ex-detail');
  const c = D.curves[key], b = D.curves['1321_buy_hold'];
  const years = {};
  if (c) c.m.forEach((m,i) => { years[m.slice(0,4)] = years[m.slice(0,4)] || {first:c.v[i]}; years[m.slice(0,4)].last = c.v[i]; });
  let prev = null; const yr = Object.entries(years).map(([y,o]) => { const st = prev ?? o.first; const ret = o.last/st - 1; prev = o.last; return [y, ret]; });
  box.innerHTML = `<div class="ex-card"><h3>${r.name} <span class="mut">／ ${r.uni}</span> ${r.pass?'<span class="badge ok">合格</span>':''}</h3>
   <div class="ex-grid">${[['取引回数',r.n.toLocaleString()],['勝率',pct(r.win)],['平均利益',pct(r.aw,2)],['平均損失',pct(r.al,2)],['期待値',pct(r.e,2)],['PF',num(r.pf)],['Sharpe',num(r.sh)],['最大DD',pct(r.dd)],['平均保有',num(r.hold,1)+'日'],['同時保有 最大',r.maxpos]].map(([l,v]) => `<div class="ex-kv"><label>${l}</label><b>${v}</b></div>`).join('')}</div>
   <div id="ex-dchart"></div><div id="ex-ychart"></div>
   <p class="ex-note">資産は「必要資金（同時保有の最大件数×100万円）＋損益の累計」。1321は300万円の買い持ち。100を起点にそろえて表示。</p></div>`;
  const ser = [{name:'1321買い持ち', ...b}, {name:r.name, ...c}].filter(s => s.m);
  lineChart(document.getElementById('ex-dchart'), ser, {norm:true, title:'資産曲線（起点=100）'});
  barChart(document.getElementById('ex-ychart'), yr.map(x => x[0]), [{name:'年ごとの利益率', v: yr.map(x => x[1])}], {title:'年ごとの利益率（必要資金に対して）'});
  box.scrollIntoView({behavior:'smooth', block:'nearest'});
}
function renderCompare() {
  const box = document.getElementById('ex-compare');
  if (!picked.size) { box.innerHTML = '<p class="ex-note">表の左のチェックで最大8つまで選ぶと、ここに資産曲線を重ねて表示します。</p>'; return; }
  const ser = [{name:'1321買い持ち', ...D.curves['1321_buy_hold']}];
  [...picked].slice(0,8).forEach(k => { const r = D.rows.find(x => x.key === k); ser.push({name:`${r.name}（${r.uni}）`, ...D.curves[k]}); });
  lineChart(box, ser, {norm:true, title:'選んだ戦略の資産曲線（起点=100）'});
}

// ---- robustness
function renderRobust() {
  const box = document.getElementById('ex-robust');
  const C = D.criteria;
  box.innerHTML = `<div class="ex-card"><h3>評価基準（3項目すべてで「ロバスト」）</h3>
  <div class="crit">
   <div><b>① 過剰最適化の確率（PBO）&lt; 0.5</b><p class="ex-note">条件を変えた全組み合わせを期間の半分ずつに分け、半分で一番良かった設定が残り半分で真ん中以下になる確率。Bailey, Borwein, López de Prado, Zhu (2017) Journal of Computational Finance。参考として同じ論文の「損失確率」（選んだ設定が残り半分で損失になる確率）も載せる。</p></div>
   <div><b>② 試行回数で割り引いたSharpe（DSR）≥ 0.95</b><p class="ex-note">これまでに試した戦略数（${D.n_trials}通り）と、損益の歪み・裾の厚さを考えても本当のSharpeが0より大きい確率。Bailey &amp; López de Prado (2014) Journal of Portfolio Management。</p></div>
   <div><b>③ 損益分岐コスト ≥ 片道0.3%</b><p class="ex-note">期待値が0になる片道コスト。文献の基準ではなく、小型株の売買コストの見積もり。</p></div>
  </div></div>`;
  Object.entries(D.robust).forEach(([k,t]) => {
    const e = t.evaluation, v = e.values, ck = e.checks, pd = e.pbo_detail, dd = e.dsr_detail;
    const card = el('div', {class:'ex-card'});
    const g = t.grid;
    const axes = t.axes;
    card.innerHTML = `<h3>${t.name} <span class="mut">／ ${t.style}・条件ずらしは「${t.grid_universe}」で${g.length}通り</span> ${e.robust?'<span class="badge ok">ロバスト</span>':'<span class="badge ng">基準未達</span>'}</h3>
     <p class="ex-note">基本設定：${t.base_label}</p>
     <div class="ex-grid">
      <div class="ex-kv"><label>① PBO（&lt;0.5）</label><b class="${ck.pbo?'pos':'neg'}">${num(v.pbo,3)}</b><div class="ex-note">損失確率 ${num(pd.prob_loss,3)}</div></div>
      <div class="ex-kv"><label>② DSR（≥0.95）</label><b class="${ck.dsr?'pos':'neg'}">${num(v.dsr,3)}</b><div class="ex-note">年率Sharpe ${num(dd.sharpe_annual)}／偶然で出うる水準 ${num(dd.sr0_annual)}</div></div>
      <div class="ex-kv"><label>③ 損益分岐コスト（≥0.3%）</label><b class="${ck.breakeven_cost?'pos':'neg'}">${pct(v.breakeven_cost,2)}</b></div>
      <div class="ex-kv"><label>参考：コスト2倍でも前後半プラスの割合</label><b>${pct(t.descriptive.share_positive_2x_both_halves,0)}</b></div>
     </div>
     <h4>条件をずらした成績（期待値）：台地か山か</h4><div class="ex-wrap" style="max-height:340px"><table class="ex-table heat"><tr><th class="l">${axes.join(' × ')}</th><th>取引回数</th><th>勝率</th><th>期待値</th><th>前半</th><th>後半</th><th>PF</th><th>コスト2倍で前後半プラス</th></tr>
      ${g.slice().sort((a,b) => b.expectancy - a.expectancy).map(x => { const a = Math.max(0, Math.min(1, x.expectancy / (t.descriptive.best_expectancy || 1))); return `<tr${x.is_base?' class="sel"':''}><td class="l">${x.label}${x.is_base?'（基本）':''}</td><td>${(x.trades||0).toLocaleString()}</td><td>${pct(x.win_rate)}</td><td style="background:rgba(34,197,94,${(a*0.45).toFixed(2)})">${pct(x.expectancy,2)}</td><td class="${cls(x.h1)}">${pct(x.h1,2)}</td><td class="${cls(x.h2)}">${pct(x.h2,2)}</td><td>${num(x.profit_factor)}</td><td>${x.ok_2x_both_halves?'○':'×'}</td></tr>`; }).join('')}</table></div>
     <div class="yr"></div>`;
    box.appendChild(card);
    barChart(card.querySelector('.yr'), t.years.map(y => String(y.year)), [{name:'年ごとの期待値（1取引）', v:t.years.map(y => y.expectancy_pct)}], {title:'基本設定の年ごとの期待値', fmt: v => pct(v,1)});
  });
}

// ---- season & combos
function renderSeason() {
  const cats = Array.from({length:12}, (_,i) => (i+1)+'月');
  const names = Object.keys(D.season);
  barChart(document.getElementById('ex-season-avg'), cats, names.map(n => ({name:n, v:D.season[n].map(x => x.avg)})), {title:'月ごとの平均利益率'});
  barChart(document.getElementById('ex-season-pos'), cats, names.map(n => ({name:n, v:D.season[n].map(x => x.pos)})), {title:'その月がプラスだった割合', fmt: v => pct(v,0)});
}
function renderCombos() {
  const t = document.getElementById('ex-combo-table'), b = D.combo_bench;
  t.innerHTML = '<tr><th class="l">案</th><th class="l">設定</th><th class="l">判定</th><th>年率</th><th>前半</th><th>後半</th><th>Sharpe</th><th>最大DD</th><th>PF（取引）</th><th>PF（日次）</th></tr>' +
   `<tr class="sel"><td class="l">1321買い持ち（基準）</td><td></td><td class="l mut">基準</td><td>${num(b.cagr_pct,1)}%</td><td>${num(b.first_half_cagr_pct,1)}%</td><td>${num(b.second_half_cagr_pct,1)}%</td><td>${num(b.sharpe)}</td><td class="neg">${num(b.max_dd_pct,1)}%</td><td>—</td><td>${num(b.profit_factor_daily)}</td></tr>` +
   D.combos.map(r => `<tr><td class="l">${r.name}</td><td class="l mut">${r.params||''}</td><td class="l">${r.pass?'<span class="badge ok">合格</span>':'<span class="badge ng">不合格</span>'}</td><td class="${cls(r.cagr)}">${num(r.cagr,1)}%</td><td>${num(r.h1,1)}%</td><td>${num(r.h2,1)}%</td><td>${num(r.sh)}</td><td class="neg">${num(r.dd,1)}%</td><td>${num(r.pf)}</td><td>${num(r.pfd)}</td></tr>`).join('');
  const ser = Object.entries(D.combo_curves).map(([n,c]) => ({name: n === '1321_buy_hold' ? '1321買い持ち' : n, ...c}));
  ser.sort((a,b) => (a.name === '1321買い持ち' ? -1 : b.name === '1321買い持ち' ? 1 : 0));
  lineChart(document.getElementById('ex-combo-chart'), ser, {title:'資産曲線（300万円・最大5銘柄）'});
}

// ---- init
const unis = [...new Set(D.rows.map(r => r.uni))];
document.getElementById('f-uni').innerHTML = '<option value="">すべての対象銘柄</option>' + unis.map(u => `<option>${u}</option>`).join('');
document.querySelectorAll('.f-style').forEach(cb => cb.onchange = () => { cb.checked ? fStyle.add(cb.value) : fStyle.delete(cb.value); renderTable(); });
['f-uni','f-pass','f-q'].forEach(id => document.getElementById(id).addEventListener('input', renderTable));
renderTable(); renderCompare(); renderRobust(); renderSeason(); renderCombos();
"""


def render_body(data: dict[str, Any]) -> str:
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return f"""<style>{PAGE_CSS}</style>
<p class="ex-note">検証結果を絞り込み・並べ替え・比較できるページです。表の列名を押すと並べ替え、行を押すと資産曲線と年ごとの成績、左のチェックで複数の戦略を重ねて比較できます。
本ページは研究目的で、投資助言ではありません。<a href="index.html">検証状況のページに戻る</a></p>
<div class="ex-tabs">
 <button class="on" data-p="p-list">戦略一覧（資金を考えない検証）</button>
 <button data-p="p-robust">ロバスト性</button>
 <button data-p="p-combo">組み合わせ・調整（資金あり）</button>
 <button data-p="p-season">月ごとの傾向</button>
</div>
<section id="p-list" class="ex-panel on">
 <p class="ex-note">イザナミの「資金を考えない」検証と同じ方式（条件を満たした銘柄を全部1取引100万円で買う。翌日の寄りで買い、片道0.05%）。
 判定＝前後半とも期待値&gt;0（コスト2倍）・取引PF&gt;1・Sharpeが1321（前半 {data['bench']['sh1']}／後半 {data['bench']['sh2']}）超え。</p>
 <div class="ex-filters">
  <span>分類：</span>
  <label><input type="checkbox" class="f-style" value="逆張り" checked> <span class="tag-rev">逆張り</span></label>
  <label><input type="checkbox" class="f-style" value="順張り" checked> <span class="tag-trend">順張り</span></label>
  <label><input type="checkbox" class="f-style" value="寄り引け" checked> <span class="tag-oc">寄り引け</span></label>
  <label><input type="checkbox" class="f-style" value="その他" checked> <span class="tag-oth">その他</span></label>
  <select id="f-uni"></select>
  <label><input type="checkbox" id="f-pass"> 合格だけ</label>
  <input id="f-q" placeholder="戦略名で絞り込み" style="background:var(--card);color:var(--text);border:1px solid #334155;border-radius:4px;padding:.2rem .4rem">
  <span id="ex-count" class="mut"></span>
 </div>
 <div class="ex-wrap"><table class="ex-table" id="ex-table"></table></div>
 <div id="ex-detail"></div>
 <div class="ex-card"><h3>比較</h3><div id="ex-compare"></div></div>
</section>
<section id="p-robust" class="ex-panel"><div id="ex-robust"></div></section>
<section id="p-combo" class="ex-panel">
 <p class="ex-note">300万円・最大5銘柄・100株単位で売買した場合。組み合わせは比率固定（月末に戻す）。パラメータ調整は前半のSharpeが最大の設定を選び、後半で判定。</p>
 <div class="ex-wrap"><table class="ex-table" id="ex-combo-table"></table></div>
 <div class="ex-card" id="ex-combo-chart"></div>
</section>
<section id="p-season" class="ex-panel">
 <p class="ex-note">2015年8月〜2026年11月の月末資産の前月比。各月は11〜12年分しかないので、差の多くは偶然の範囲です。BNF型はシグナルがない月は現金（0%）なので「プラスの割合」が低めに出ます。</p>
 <div class="ex-card" id="ex-season-avg"></div><div class="ex-card" id="ex-season-pos"></div>
</section>
<script type="application/json" id="ex-data">{blob}</script>
<script>{PAGE_JS}</script>"""


def export_strategy_explorer(output_dir: Path) -> Path | None:
    data = build_data()
    if not data["rows"]:
        return None
    directory = output_dir / "research"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "explorer.html"
    path.write_text(
        wrap_page(title="戦略エクスプローラー — SignalForge", subtitle="検証結果を絞り込み・並べ替え・比較する",
                  body=render_body(data), generated=data["generated"], nav_active="research", depth=1),
        encoding="utf-8",
    )
    return path
