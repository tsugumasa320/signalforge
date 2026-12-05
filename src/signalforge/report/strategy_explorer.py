"""戦略エクスプローラー（research/explorer.html）：検証結果をブラウザで絞り込み・並べ替え・比較できるページ。

データは data/published の JSON から作って HTML に埋め込む（外部ライブラリなし。グラフは素の SVG）。
- signal_test_verification.json   : 資金を考えないシグナル検証（全戦略×対象銘柄）
- robustness_verification.json    : ロバスト性の3項目（PBO・DSR・損益分岐コスト）
- capital_test_verification.json  : 資金ありの比較（300万円）と1321・TOPIX、月ごとの傾向
- data/paper/forward_tests/*.json : フォワード口座（同じルールの資産曲線の続き）
"""
from __future__ import annotations

import itertools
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


FORWARD_MAP = {  # 資金ありの検証のキー → フォワード口座（同じルール）
    "BNF@U300": "bnf_deep_kairi_20",
    "1321_buy_hold": "nikkei_hold",
    "topix_buy_hold": "topix_hold",
}


def _forward_books() -> dict[str, Any]:
    out = {}
    for f in sorted(Path("data/paper/forward_tests").glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        eq = [(e["date"], e["equity"]) for e in d.get("equity", []) if e.get("equity") is not None]
        out[d.get("strategy", f.stem)] = {"label": d.get("label", f.stem), "start": d.get("start_date"),
                                          "d": [x[0] for x in eq], "v": [round(x[1], 0) for x in eq]}
    return out


def _season(curves: dict[str, dict[str, float]]) -> list[dict[str, Any]]:
    by = {m: [] for m in range(1, 13)}
    months = sorted(curves)
    for a, b in itertools.pairwise(months):
        if curves[a] and curves[b]:
            by[int(b[5:7])].append(curves[b] / curves[a] - 1)
    return [{"avg": _r(sum(v) / len(v), 5) if v else None, "pos": _r(sum(1 for x in v if x > 0) / len(v), 3) if v else None,
             "n": len(v)} for v in (by[m] for m in range(1, 13))]


def build_data() -> dict[str, Any]:
    sig = _load("signal_test_verification.json") or {}
    rob = _load("robustness_verification.json") or {}
    cap = _load("capital_test_verification.json") or {}
    rows = []
    need = {}
    for r in sig.get("results", []):
        g = sig.get("gates", {}).get(r["key"], {})
        need[r["key"]] = r.get("required_capital") or 0
        rows.append({
            "key": r["key"], "style": r["style"], "name": r["name"], "uni": r["universe_name"], "pass": bool(g.get("passed")),
            "n": r["trades"], "win": _r(r["win_rate"]), "aw": _r(r["avg_win_pct"]), "al": _r(r["avg_loss_pct"]),
            "e": _r(r["expectancy_pct"], 5), "e1": _r(r["h1_expectancy_pct"], 5), "e2": _r(r["h2_expectancy_pct"], 5),
            "e3": _r(r.get("expectancy_slip030_pct"), 5), "pf": r["profit_factor"], "pf1": r["h1_profit_factor"], "pf2": r["h2_profit_factor"],
            "sh": r["curve_sharpe"], "sh1": r["curve_first_half_sharpe"], "sh2": r["curve_second_half_sharpe"],
            "hold": r["avg_hold_days"], "maxpos": r["max_open_positions"], "pnl": r.get("total_pnl"),
        })
    pnl = {}  # 1取引100万円固定の損益の累計（万円）
    for k, cv in sig.get("monthly_equity", {}).items():
        if k not in need:
            continue
        months = sorted(cv)
        pnl[k] = {"m": months, "v": [round((cv[m] - need[k]) / 1e4, 1) for m in months]}
    caps = []
    names = {r["key"]: r for r in cap.get("results", [])}
    for k, r in names.items():
        g = cap.get("gates", {}).get(k, {})
        caps.append({"key": k, "name": r["name"], "uni": r["universe_name"], "style": r["style"], "pass": bool(g.get("passed")),
                     "ref": bool(r.get("reference")), "cagr": r["cagr_pct"], "h1": r["first_half_cagr_pct"], "h2": r["second_half_cagr_pct"],
                     "sh": r["sharpe"], "dd": r["max_dd_pct"], "pf": r.get("profit_factor"), "pfd": r["profit_factor_daily"],
                     "final": r["final"], "n": r.get("trades")})
    for key, lab in (("benchmark", "1321買い持ち（日経平均）"), ("topix", "TOPIX買い持ち（1306）")):
        b = cap.get(key)
        if b:
            caps.append({"key": b["strategy"], "name": lab, "uni": "", "style": "指数", "pass": None, "ref": False, "cagr": b["cagr_pct"],
                         "h1": b["first_half_cagr_pct"], "h2": b["second_half_cagr_pct"], "sh": b["sharpe"], "dd": b["max_dd_pct"],
                         "pf": None, "pfd": b["profit_factor_daily"], "final": b["final"], "n": None})
    cap_curves = {k: {"m": sorted(v), "v": [v[m] for m in sorted(v)]} for k, v in cap.get("monthly_equity", {}).items()}
    season = {}
    for key, lab in (("1321_buy_hold", "1321買い持ち"), ("topix_buy_hold", "TOPIX買い持ち")):
        if key in cap.get("monthly_equity", {}):
            season[lab] = _season(cap["monthly_equity"][key])
    for c in caps:
        if c["style"] != "指数" and c["key"] in cap.get("monthly_equity", {}):
            season[f'{c["name"]}（{c["uni"]}）'] = _season(cap["monthly_equity"][c["key"]])
    b = sig.get("benchmark", {})
    return {
        "generated": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "period": "2016-12-01〜（直近10年）",
        "bench": {"sh1": b.get("first_half_sharpe"), "sh2": b.get("second_half_sharpe"), "sh": b.get("sharpe")},
        "rows": rows, "pnl": pnl, "caps": caps, "cap_curves": cap_curves, "forward": _forward_books(), "fmap": FORWARD_MAP,
        "season": season, "robust": rob.get("targets", {}), "criteria": rob.get("criteria", {}), "n_trials": rob.get("n_trials"),
    }


PAGE_CSS = """
.ex-tabs{display:flex;gap:.4rem;flex-wrap:wrap;margin:0 0 1rem}
.ex-tabs button{background:var(--card);color:var(--text);border:1px solid #334155;border-radius:6px;padding:.45rem .8rem;cursor:pointer;font-size:.9rem}
.ex-tabs button.on{background:var(--accent);border-color:var(--accent)}
.ex-panel{display:none}.ex-panel.on{display:block}
.ex-filters{display:flex;gap:.6rem 1.1rem;flex-wrap:wrap;align-items:center;margin:.5rem 0 1rem;font-size:.86rem}
.ex-filters label{cursor:pointer}
.ex-filters select,.ex-filters input[type=text]{background:var(--card);color:var(--text);border:1px solid #334155;border-radius:4px;padding:.2rem .4rem}
.ex-table{width:100%;border-collapse:collapse;font-size:.82rem}
.ex-table th{position:sticky;top:0;background:#0b1220;cursor:pointer;user-select:none;white-space:nowrap;text-align:right;padding:.4rem .5rem;border-bottom:1px solid #334155}
.ex-table th.l,.ex-table td.l{text-align:left}
.ex-table td{text-align:right;padding:.35rem .5rem;border-bottom:1px solid #1e293b;white-space:nowrap}
.ex-table tr:hover td{background:#16233a}.ex-table tr.sel td{background:#1d3357}
.ex-wrap{max-height:520px;overflow:auto;border:1px solid #334155;border-radius:8px}
.pos{color:var(--green)}.neg{color:var(--red)}.mut{color:var(--muted)}
.badge{display:inline-block;padding:.05rem .45rem;border-radius:9px;font-size:.72rem}
.badge.ok{background:#14532d;color:#bbf7d0}.badge.ng{background:#3f1d1d;color:#fecaca}.badge.ref{background:#334155;color:#cbd5e1}.badge.fw{background:#1e3a8a;color:#bfdbfe}
.tag-rev{color:#93c5fd}.tag-trend{color:#fca5a5}.tag-oc{color:#fde68a}.tag-oth{color:#c4b5fd}.tag-idx{color:#cbd5e1}
.ex-card{background:var(--card);border:1px solid #334155;border-radius:8px;padding:1rem;margin:1rem 0}
.ex-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:.6rem}
.ex-kv label{display:block;font-size:.72rem;color:var(--muted)}.ex-kv b{font-size:1.1rem}
.ex-note{color:var(--muted);font-size:.8rem}
.ex-svg{width:100%;height:auto;display:block}
.ex-legend{display:flex;flex-wrap:wrap;gap:.3rem 1rem;font-size:.8rem;margin-top:.3rem}
.ex-legend span{cursor:pointer}.ex-legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:4px;vertical-align:middle}
.crit{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:.6rem;margin:.6rem 0}
.crit div{background:#0b1220;border:1px solid #334155;border-radius:6px;padding:.6rem}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:.6rem}
.tile{background:#f8fafc;color:#0f172a;border-radius:6px;padding:.45rem .55rem .3rem;cursor:pointer;border:2px solid transparent}
.tile:hover{border-color:#3b82f6}.tile.on{border-color:#f97316}
.tile h4{margin:0;font-size:.74rem;line-height:1.25;height:2.5em;overflow:hidden}
.tile .sub{font-size:.68rem;color:#475569;margin:.1rem 0}
.tile .st{display:flex;gap:.5rem;font-size:.68rem;color:#334155;flex-wrap:wrap}
.tile .st b{color:#0f172a}
.tile .p{color:#15803d}.tile .n{color:#b91c1c}
"""

PAGE_JS = r"""
const D = JSON.parse(document.getElementById('ex-data').textContent);
const COLORS = ['#94a3b8','#3b82f6','#f97316','#22c55e','#a855f7','#eab308','#ec4899','#14b8a6','#ef4444'];
const pct = (x, d=1) => x == null ? '—' : (x*100).toFixed(d) + '%';
const pp = (x, d=1) => x == null ? '—' : Number(x).toFixed(d) + '%';
const num = (x, d=2) => x == null ? '—' : Number(x).toFixed(d);
const man = x => x == null ? '—' : (Math.abs(x) >= 10000 ? (x/10000).toFixed(2) + '億' : Math.round(x).toLocaleString() + '万');
const cls = x => x == null ? 'mut' : (x > 0 ? 'pos' : (x < 0 ? 'neg' : ''));
const styleCls = s => ({'逆張り':'tag-rev','順張り':'tag-trend','寄り引け':'tag-oc','指数':'tag-idx'}[s] || 'tag-oth');
function el(tag, attrs={}, html='') { const e = document.createElement(tag); Object.entries(attrs).forEach(([k,v]) => e.setAttribute(k, v)); e.innerHTML = html; return e; }
document.querySelectorAll('.ex-tabs button').forEach(b => b.onclick = () => {
  document.querySelectorAll('.ex-tabs button').forEach(x => x.classList.toggle('on', x === b));
  document.querySelectorAll('.ex-panel').forEach(p => p.classList.toggle('on', p.id === b.dataset.p));
});
const niceStep = s => { s = s || 1; const p = 10 ** Math.floor(Math.log10(s)); return p * [1,2,2.5,5,10].find(m => m*p >= s); };

// ---- small chart for tiles: main line, optional reference lines, optional forward segment (daily) shaded
function spark(main, refs=[], fw=null, {zero=false}={}) {
  const W = 260, H = 110, L = 4, R = 4, T = 6, B = 14;
  const t = s => s.m.map(m => Date.parse(m.length === 7 ? m + '-15' : m));
  const all = [main, ...refs, ...(fw ? [fw] : [])];
  const xs = all.flatMap(t), x0 = Math.min(...xs), x1 = Math.max(...xs);
  const vs = all.flatMap(s => s.v).filter(v => v != null);
  let lo = Math.min(...vs, zero ? 0 : Infinity), hi = Math.max(...vs, zero ? 0 : -Infinity);
  if (lo === hi) { lo -= 1; hi += 1; }
  const x = d => L + (W-L-R) * (d - x0) / ((x1 - x0) || 1), y = v => T + (H-T-B) * (1 - (v-lo)/((hi-lo) || 1));
  const path = s => { const tt = t(s); let d = '', pen = false; s.v.forEach((v,i) => { if (v == null) { pen = false; return; } d += (pen?'L':'M') + x(tt[i]).toFixed(1) + ' ' + y(v).toFixed(1); pen = true; }); return d; };
  let svg = `<svg class="ex-svg" viewBox="0 0 ${W} ${H}">`;
  if (fw) { const fx = x(t(fw)[0]); svg += `<rect x="${fx}" y="${T}" width="${W-R-fx}" height="${H-T-B}" fill="#dbeafe"/><text x="${fx+2}" y="${T+9}" font-size="8" fill="#1d4ed8">フォワード</text>`; }
  if (zero && lo < 0 && hi > 0) svg += `<line x1="${L}" x2="${W-R}" y1="${y(0)}" y2="${y(0)}" stroke="#94a3b8" stroke-width=".6"/>`;
  refs.forEach(r => svg += `<path d="${path(r)}" fill="none" stroke="${r.color || '#cbd5e1'}" stroke-width="1"/>`);
  svg += `<path d="${path(main)}" fill="none" stroke="${main.color || '#2563eb'}" stroke-width="1.6"/>`;
  if (fw) svg += `<path d="${path(fw)}" fill="none" stroke="#1d4ed8" stroke-width="1.8"/>`;
  const y0 = new Date(x0).getFullYear(), y1 = new Date(x1).getFullYear();
  for (let yy = y0 + 1; yy <= y1; yy += 2) svg += `<text x="${x(Date.parse(yy+'-01-01'))}" y="${H-3}" font-size="8" fill="#64748b" text-anchor="middle">${yy}</text>`;
  return svg + '</svg>';
}
// 資金ありの曲線の後ろに、同じルールのフォワード口座を「最後の値から続く形」で足す
function forwardFor(key, curve) {
  const book = D.forward[D.fmap[key]];
  if (!book || !book.d.length || !curve) return null;
  const base = curve.v[curve.v.length - 1], first = book.v[0] || 1;
  return {m: book.d, v: book.v.map(v => v / first * base), label: book.label, start: book.start, last: book.v[book.v.length-1], first};
}

// ---- big charts
function lineChart(target, series, {title='', yfmt=null, zero=false}={}) {
  const W = 900, H = 340, L = 70, R = 16, T = 34, B = 30;
  const months = [...new Set(series.flatMap(s => s.m))].sort();
  const idx = new Map(months.map((m,i) => [m,i]));
  const off = new Set();
  function draw() {
    const all = series.filter((s,i) => !off.has(i)).flatMap(s => s.v).filter(v => v != null);
    let lo = Math.min(...all, zero ? 0 : Infinity), hi = Math.max(...all, zero ? 0 : -Infinity);
    const step = niceStep((hi-lo)/5), t0 = Math.floor(lo/step)*step, t1 = Math.ceil(hi/step)*step;
    const x = i => L + (W-L-R) * i / Math.max(1, months.length-1), y = v => T + (H-T-B) * (1 - (v-t0)/(t1-t0 || 1));
    const f = yfmt || (v => v.toLocaleString());
    let s = `<svg class="ex-svg" viewBox="0 0 ${W} ${H}"><text x="${L}" y="20" fill="#e2e8f0" font-size="14">${title}</text>`;
    for (let t = t0; t <= t1 + 1e-9; t += step) s += `<line x1="${L}" x2="${W-R}" y1="${y(t)}" y2="${y(t)}" stroke="${Math.abs(t)<1e-9?'#64748b':'#334155'}"/><text x="${L-6}" y="${y(t)+4}" fill="#94a3b8" font-size="11" text-anchor="end">${f(t)}</text>`;
    months.forEach((m,i) => { if (m.endsWith('-01') && (+m.slice(0,4)) % 2 === 1) s += `<text x="${x(i)}" y="${H-10}" fill="#94a3b8" font-size="11" text-anchor="middle">${m.slice(0,4)}</text>`; });
    series.forEach((ser, k) => { if (off.has(k)) return; let d = '', pen = false; ser.m.forEach((m,j) => { const v = ser.v[j]; if (v == null) { pen = false; return; } d += (pen ? 'L' : 'M') + x(idx.get(m)).toFixed(1) + ' ' + y(v).toFixed(1); pen = true; }); s += `<path d="${d}" fill="none" stroke="${COLORS[k % COLORS.length]}" stroke-width="2"/>`; });
    target.innerHTML = s + '</svg>';
    const lg = el('div', {class:'ex-legend'});
    series.forEach((ser,k) => { const sp = el('span', {}, `<i style="background:${COLORS[k % COLORS.length]}"></i>${ser.name}`); sp.style.opacity = off.has(k) ? .35 : 1; sp.onclick = () => { off.has(k) ? off.delete(k) : off.add(k); draw(); }; lg.appendChild(sp); });
    target.appendChild(lg);
  }
  draw();
}
function barChart(target, cats, series, {title='', fmt=v => pct(v,1)}={}) {
  const W = 900, H = 300, L = 64, R = 16, T = 34, B = 30;
  const off = new Set();
  function draw() {
    const vis = series.map((s,i) => [s,i]).filter(([s,i]) => !off.has(i));
    const all = vis.flatMap(([s]) => s.v).filter(v => v != null);
    const lo = Math.min(0, ...all), hi = Math.max(0, ...all);
    const step = niceStep((hi-lo)/5 || 0.01), t0 = Math.floor(lo/step)*step, t1 = Math.ceil(hi/step)*step;
    const y = v => T + (H-T-B) * (1 - (v-t0)/(t1-t0 || 1));
    const band = (W-L-R)/cats.length, bw = Math.min(18, band*0.8/Math.max(1,vis.length));
    let s = `<svg class="ex-svg" viewBox="0 0 ${W} ${H}"><text x="${L}" y="20" fill="#e2e8f0" font-size="14">${title}</text>`;
    for (let t = t0; t <= t1 + 1e-9; t += step) s += `<line x1="${L}" x2="${W-R}" y1="${y(t)}" y2="${y(t)}" stroke="${Math.abs(t)<1e-12?'#64748b':'#334155'}"/><text x="${L-6}" y="${y(t)+4}" fill="#94a3b8" font-size="11" text-anchor="end">${fmt(t)}</text>`;
    cats.forEach((c,j) => {
      vis.forEach(([ser,k],q) => { const v = ser.v[j]; if (v == null) return; const x = L + j*band + (band - vis.length*bw)/2 + q*bw; s += `<rect x="${x}" y="${y(Math.max(0,v))}" width="${bw-1}" height="${Math.max(.5,Math.abs(y(v)-y(0)))}" fill="${COLORS[k % COLORS.length]}"><title>${c} ${ser.name}: ${fmt(v)}</title></rect>`; });
      s += `<text x="${L + j*band + band/2}" y="${H-10}" fill="#94a3b8" font-size="11" text-anchor="middle">${c}</text>`;
    });
    target.innerHTML = s + '</svg>';
    const lg = el('div', {class:'ex-legend'});
    series.forEach((ser,k) => { const sp = el('span', {}, `<i style="background:${COLORS[k % COLORS.length]}"></i>${ser.name}`); sp.style.opacity = off.has(k) ? .35 : 1; sp.onclick = () => { off.has(k) ? off.delete(k) : off.add(k); draw(); }; lg.appendChild(sp); });
    target.appendChild(lg);
  }
  draw();
}

// ---- tab 1A: 資金ありのタイル（1321・TOPIX と同じ物差し）
function renderCapTiles() {
  const key = document.getElementById('cap-sort').value, dir = key === 'dd' ? -1 : 1;
  const caps = D.caps.slice().sort((a,b) => ((b[key] ?? -1e9) - (a[key] ?? -1e9)) * dir);
  const nk = D.cap_curves['1321_buy_hold'], tp = D.cap_curves['topix_buy_hold'];
  const box = document.getElementById('cap-tiles'); box.innerHTML = '';
  caps.forEach(c => {
    const cur = D.cap_curves[c.key]; if (!cur) return;
    const fw = forwardFor(c.key, cur);
    const refs = c.style === '指数' ? [] : [{...nk, color:'#94a3b8'}, {...tp, color:'#fcd34d'}];
    const badge = c.style === '指数' ? '<span class="badge ref">比較の基準</span>' : (c.pass ? '<span class="badge ok">合格</span>' : (c.ref ? '<span class="badge ref">参考</span>' : '<span class="badge ng">不合格</span>'));
    const t = el('div', {class:'tile'}, `<h4>${c.name}</h4><div class="sub">${c.uni || '300万円で買い持ち'} ${badge} ${fw ? '<span class="badge fw">フォワード中</span>' : ''}</div>
      ${spark({...cur, color: c.style === '指数' ? (c.key === 'topix_buy_hold' ? '#d97706' : '#475569') : '#2563eb'}, refs, fw)}
      <div class="st"><span>年率 <b class="${c.cagr>0?'p':'n'}">${pp(c.cagr)}</b></span><span>Sharpe <b>${num(c.sh)}</b></span><span>最大DD <b class="n">${pp(c.dd)}</b></span><span>PF <b>${num(c.pf ?? c.pfd)}</b></span><span>最終 <b>${man(c.final/1e4)}円</b></span>${fw ? `<span>フォワード <b>${pct(fw.last/fw.first-1,1)}</b>（${fw.start}〜）</span>` : ''}</div>`);
    box.appendChild(t);
  });
}

// ---- tab 1B: 資金を考えない検証のタイル
let tileSel = null;
const fStyle = new Set(['逆張り','順張り','寄り引け','その他']);
function filtered() {
  const uni = document.getElementById('f-uni').value, onlyPass = document.getElementById('f-pass').checked, q = document.getElementById('f-q').value.trim();
  return D.rows.filter(r => fStyle.has(r.style) && (!uni || r.uni === uni) && (!onlyPass || r.pass) && (!q || r.name.includes(q)));
}
function renderSigTiles() {
  const key = document.getElementById('sig-sort').value;
  const rows = filtered().sort((a,b) => (b[key] ?? -1e9) - (a[key] ?? -1e9));
  document.getElementById('ex-count').textContent = `${rows.length} / ${D.rows.length} 通り（合格 ${rows.filter(r=>r.pass).length}）`;
  const box = document.getElementById('sig-tiles'); box.innerHTML = '';
  rows.forEach(r => {
    const c = D.pnl[r.key]; if (!c) return;
    const last = c.v[c.v.length-1];
    const t = el('div', {class:'tile' + (tileSel === r.key ? ' on' : '')}, `<h4><span class="${styleCls(r.style)}" style="filter:brightness(.7)">${r.style}</span> ${r.name}</h4><div class="sub">${r.uni} ${r.pass ? '<span class="badge ok">合格</span>' : ''}</div>
      ${spark({...c, color: last >= 0 ? '#2563eb' : '#dc2626'}, [], null, {zero:true})}
      <div class="st"><span>期待値 <b class="${r.e>0?'p':'n'}">${pct(r.e,2)}</b></span><span>勝率 <b>${pct(r.win,0)}</b></span><span>PF <b>${num(r.pf)}</b></span><span>Sharpe <b>${num(r.sh)}</b></span><span>${r.n.toLocaleString()}回</span></div>`);
    t.onclick = () => { tileSel = r.key; showDetail(r.key); renderSigTiles(); };
    box.appendChild(t);
  });
}
function showDetail(key) {
  const r = D.rows.find(x => x.key === key), box = document.getElementById('ex-detail'), c = D.pnl[key];
  const yearly = {}; let prev = 0; c.m.forEach((m,i) => { yearly[m.slice(0,4)] = c.v[i]; });
  const yr = Object.entries(yearly).map(([y,v]) => { const d = v - prev; prev = v; return [y, d]; });
  box.innerHTML = `<div class="ex-card"><h3>${r.name} <span class="mut">／ ${r.uni}</span> ${r.pass?'<span class="badge ok">合格</span>':''}</h3>
   <div class="ex-grid">${[['取引回数',r.n.toLocaleString()],['勝率',pct(r.win)],['平均利益',pct(r.aw,2)],['平均損失',pct(r.al,2)],['期待値',pct(r.e,2)],['期待値 前半／後半',pct(r.e1,2)+' ／ '+pct(r.e2,2)],['PF',num(r.pf)],['Sharpe',num(r.sh)],['平均保有',num(r.hold,1)+'日'],['同時保有 最大',r.maxpos]].map(([l,v]) => `<div class="ex-kv"><label>${l}</label><b>${v}</b></div>`).join('')}</div>
   <div id="ex-dchart"></div><div id="ex-ychart"></div>
   <p class="ex-note">1取引100万円で、条件を満たした銘柄を全部買ったときの損益の累計（イザナミの資金を考えない検証と同じ）。資金の量が決まっていないので、1321・TOPIXとの比較は上の「資金ありの比較」で見てください。</p></div>`;
  lineChart(document.getElementById('ex-dchart'), [{name:'損益の累計（万円）', ...c}], {title:'損益の累計（1取引100万円）', yfmt: v => man(v), zero:true});
  barChart(document.getElementById('ex-ychart'), yr.map(x => x[0]), [{name:'年ごとの損益（万円）', v: yr.map(x => x[1])}], {title:'年ごとの損益（万円）', fmt: v => man(v)});
  box.scrollIntoView({behavior:'smooth', block:'start'});
}

// ---- tab 2: 表
const COLS = [['style','分類','l'], ['name','戦略','l'], ['uni','対象銘柄','l'], ['pass','判定','l'], ['n','取引回数'], ['win','勝率'], ['e','期待値'],
  ['e1','期待値 前半'], ['e2','期待値 後半'], ['e3','期待値 コスト0.3%'], ['pf','PF'], ['sh','Sharpe'], ['sh1','Sharpe 前半'], ['sh2','Sharpe 後半'], ['hold','平均保有日数']];
let sortKey = 'sh', sortDir = -1, picked = new Set();
function renderTable() {
  const rows = filtered();
  rows.sort((a,b) => { const x = a[sortKey], y = b[sortKey]; if (x == null) return 1; if (y == null) return -1; return (x > y ? 1 : x < y ? -1 : 0) * sortDir; });
  const head = '<tr><th class="l">比較</th>' + COLS.map(([k,l,a]) => `<th data-k="${k}" class="${a||''}">${l}${sortKey===k?(sortDir>0?' ▲':' ▼'):''}</th>`).join('') + '</tr>';
  const body = rows.map(r => `<tr data-key="${r.key}" class="${picked.has(r.key)?'sel':''}"><td class="l"><input type="checkbox" ${picked.has(r.key)?'checked':''}></td>
    <td class="l ${styleCls(r.style)}">${r.style}</td><td class="l">${r.name}</td><td class="l">${r.uni}</td>
    <td class="l">${r.pass?'<span class="badge ok">合格</span>':'<span class="mut">—</span>'}</td>
    <td>${r.n.toLocaleString()}</td><td>${pct(r.win)}</td><td class="${cls(r.e)}">${pct(r.e,2)}</td><td class="${cls(r.e1)}">${pct(r.e1,2)}</td><td class="${cls(r.e2)}">${pct(r.e2,2)}</td>
    <td class="${cls(r.e3)}">${pct(r.e3,2)}</td><td>${num(r.pf)}</td><td class="${r.sh>D.bench.sh?'pos':''}">${num(r.sh)}</td><td>${num(r.sh1)}</td><td>${num(r.sh2)}</td><td>${num(r.hold,1)}</td></tr>`).join('');
  const t = document.getElementById('ex-table'); t.innerHTML = head + body;
  t.querySelectorAll('th[data-k]').forEach(th => th.onclick = () => { const k = th.dataset.k; sortDir = sortKey === k ? -sortDir : -1; sortKey = k; renderTable(); });
  t.querySelectorAll('tr[data-key]').forEach(tr => {
    tr.querySelector('input').onclick = ev => { ev.stopPropagation(); const k = tr.dataset.key; picked.has(k) ? picked.delete(k) : picked.add(k); renderTable(); renderCompare(); };
  });
}
function renderCompare() {
  const box = document.getElementById('ex-compare');
  if (!picked.size) { box.innerHTML = '<p class="ex-note">表の左のチェックで最大8つまで選ぶと、損益の累計を重ねて表示します。</p>'; return; }
  const ser = [...picked].slice(0,8).map(k => { const r = D.rows.find(x => x.key === k); return {name:`${r.name}（${r.uni}）`, ...D.pnl[k]}; });
  lineChart(box, ser, {title:'損益の累計（1取引100万円・万円）', yfmt: v => man(v), zero:true});
}

// ---- tab 3: ロバスト性
function renderRobust() {
  const box = document.getElementById('ex-robust');
  box.innerHTML = `<div class="ex-card"><h3>評価基準（3項目すべてで「ロバスト」）</h3><div class="crit">
   <div><b>① 過剰最適化の確率（PBO）&lt; 0.5</b><p class="ex-note">条件を変えた全組み合わせを期間の半分ずつに分け、半分で一番良かった設定が残り半分で真ん中以下になる確率。Bailey, Borwein, López de Prado, Zhu (2017) Journal of Computational Finance。同じ論文の「損失確率」も参考に載せる。</p></div>
   <div><b>② 試行回数で割り引いたSharpe（DSR）≥ 0.95</b><p class="ex-note">これまでに試した戦略数（${D.n_trials}通り）と、損益の歪み・裾の厚さを考えても本当のSharpeが0より大きい確率。Bailey &amp; López de Prado (2014) Journal of Portfolio Management。</p></div>
   <div><b>③ 損益分岐コスト ≥ 片道0.3%</b><p class="ex-note">期待値が0になる片道コスト。文献の基準ではなく、小型株の売買コストの見積もり。</p></div></div></div>`;
  Object.values(D.robust).forEach(t => {
    const e = t.evaluation, v = e.values, ck = e.checks, pd = e.pbo_detail, dd = e.dsr_detail, g = t.grid;
    const card = el('div', {class:'ex-card'});
    card.innerHTML = `<h3>${t.name} <span class="mut">／ ${t.style}・条件ずらしは「${t.grid_universe}」で${g.length}通り</span> ${e.robust?'<span class="badge ok">ロバスト</span>':'<span class="badge ng">基準未達</span>'}</h3>
     <p class="ex-note">基本設定：${t.base_label}</p><div class="ex-grid">
      <div class="ex-kv"><label>① PBO（&lt;0.5）</label><b class="${ck.pbo?'pos':'neg'}">${num(v.pbo,3)}</b><div class="ex-note">損失確率 ${num(pd.prob_loss,3)}</div></div>
      <div class="ex-kv"><label>② DSR（≥0.95）</label><b class="${ck.dsr?'pos':'neg'}">${num(v.dsr,3)}</b><div class="ex-note">年率Sharpe ${num(dd.sharpe_annual)}／偶然で出うる水準 ${num(dd.sr0_annual)}</div></div>
      <div class="ex-kv"><label>③ 損益分岐コスト（≥0.3%）</label><b class="${ck.breakeven_cost?'pos':'neg'}">${pct(v.breakeven_cost,2)}</b></div>
      <div class="ex-kv"><label>参考：コスト2倍でも前後半プラスの割合</label><b>${pct(t.descriptive.share_positive_2x_both_halves,0)}</b></div></div>
     <h4>条件をずらした成績（期待値）：台地か山か</h4><div class="ex-wrap" style="max-height:340px"><table class="ex-table"><tr><th class="l">${t.axes.join(' × ')}</th><th>取引回数</th><th>勝率</th><th>期待値</th><th>前半</th><th>後半</th><th>PF</th><th>コスト2倍で前後半プラス</th></tr>
      ${g.slice().sort((a,b) => b.expectancy - a.expectancy).map(x => { const a = Math.max(0, Math.min(1, x.expectancy / (t.descriptive.best_expectancy || 1))); return `<tr${x.is_base?' class="sel"':''}><td class="l">${x.label}${x.is_base?'（基本）':''}</td><td>${(x.trades||0).toLocaleString()}</td><td>${pct(x.win_rate)}</td><td style="background:rgba(34,197,94,${(a*0.45).toFixed(2)})">${pct(x.expectancy,2)}</td><td class="${cls(x.h1)}">${pct(x.h1,2)}</td><td class="${cls(x.h2)}">${pct(x.h2,2)}</td><td>${num(x.profit_factor)}</td><td>${x.ok_2x_both_halves?'○':'×'}</td></tr>`; }).join('')}</table></div><div class="yr"></div>`;
    box.appendChild(card);
    barChart(card.querySelector('.yr'), t.years.map(y => String(y.year)), [{name:'年ごとの期待値（1取引）', v:t.years.map(y => y.expectancy_pct)}], {title:'基本設定の年ごとの期待値'});
  });
}

// ---- tab 4: 月ごとの傾向
function renderSeason() {
  const cats = Array.from({length:12}, (_,i) => (i+1)+'月'), names = Object.keys(D.season);
  barChart(document.getElementById('ex-season-avg'), cats, names.map(n => ({name:n, v:D.season[n].map(x => x.avg)})), {title:'月ごとの平均利益率'});
  barChart(document.getElementById('ex-season-pos'), cats, names.map(n => ({name:n, v:D.season[n].map(x => x.pos)})), {title:'その月がプラスだった割合', fmt: v => pct(v,0)});
}

const unis = [...new Set(D.rows.map(r => r.uni))];
document.getElementById('f-uni').innerHTML = '<option value="">すべての対象銘柄</option>' + unis.map(u => `<option>${u}</option>`).join('');
const rerender = () => { renderSigTiles(); renderTable(); };
document.querySelectorAll('.f-style').forEach(cb => cb.onchange = () => { cb.checked ? fStyle.add(cb.value) : fStyle.delete(cb.value); rerender(); });
['f-uni','f-pass','f-q','sig-sort'].forEach(id => document.getElementById(id).addEventListener('input', rerender));
document.getElementById('cap-sort').addEventListener('input', renderCapTiles);
renderCapTiles(); renderSigTiles(); renderTable(); renderCompare(); renderRobust(); renderSeason();
"""


def render_body(data: dict[str, Any]) -> str:
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    b = data["bench"]
    return f"""<style>{PAGE_CSS}</style>
<p class="ex-note">検証期間は {data['period']}。前半＝〜2020年、後半＝2021年〜。本ページは研究目的で、投資助言ではありません。<a href="index.html">検証状況のページに戻る</a></p>
<div class="ex-tabs">
 <button class="on" data-p="p-tiles">グラフ一覧</button>
 <button data-p="p-list">表で見る・比較</button>
 <button data-p="p-robust">ロバスト性</button>
 <button data-p="p-season">月ごとの傾向</button>
</div>
<section id="p-tiles" class="ex-panel on">
 <h3>資金ありの比較（300万円・最大5銘柄・100株単位）</h3>
 <p class="ex-note">1321（日経平均）・TOPIXと同じ物差しの資産曲線。灰色の線が1321、黄色の線がTOPIX。同じルールのフォワード口座があるものは、青い背景の部分に実際のフォワードの成績を続けて表示（バックテストの最後の値から続く形）。
 並べ替え：<select id="cap-sort"><option value="cagr">年率</option><option value="sh">Sharpe</option><option value="dd">最大DDが浅い順</option><option value="final">最終資産</option></select></p>
 <div class="tiles" id="cap-tiles"></div>
 <h3 style="margin-top:2rem">資金を考えない検証（イザナミ方式・全戦略）</h3>
 <p class="ex-note">条件を満たした銘柄を全部1取引100万円で買ったときの損益の累計。判定＝前後半とも期待値&gt;0（コスト2倍）・取引PF&gt;1・Sharpeが1321（前半 {b['sh1']}／後半 {b['sh2']}）超え。カードを押すと詳しい成績。</p>
 <div class="ex-filters">
  <span>分類：</span>
  <label><input type="checkbox" class="f-style" value="逆張り" checked> <span class="tag-rev">逆張り</span></label>
  <label><input type="checkbox" class="f-style" value="順張り" checked> <span class="tag-trend">順張り</span></label>
  <label><input type="checkbox" class="f-style" value="寄り引け" checked> <span class="tag-oc">寄り引け</span></label>
  <label><input type="checkbox" class="f-style" value="その他" checked> <span class="tag-oth">その他</span></label>
  <select id="f-uni"></select>
  <label><input type="checkbox" id="f-pass"> 合格だけ</label>
  <input type="text" id="f-q" placeholder="戦略名で絞り込み">
  並べ替え：<select id="sig-sort"><option value="sh">Sharpe</option><option value="e">期待値</option><option value="e2">後半の期待値</option><option value="pf">PF</option><option value="win">勝率</option><option value="n">取引回数</option><option value="pnl">損益合計</option></select>
  <span id="ex-count" class="mut"></span>
 </div>
 <div id="ex-detail"></div>
 <div class="tiles" id="sig-tiles"></div>
</section>
<section id="p-list" class="ex-panel">
 <p class="ex-note">「グラフ一覧」の絞り込みがそのまま効きます。列名を押すと並べ替え、左のチェックで損益の累計を重ねて比較。</p>
 <div class="ex-wrap"><table class="ex-table" id="ex-table"></table></div>
 <div class="ex-card"><h3>比較</h3><div id="ex-compare"></div></div>
</section>
<section id="p-robust" class="ex-panel"><div id="ex-robust"></div></section>
<section id="p-season" class="ex-panel">
 <p class="ex-note">資金ありの検証の月末資産の前月比（直近10年）。各月は10年分しかないので、差の多くは偶然の範囲です。</p>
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
