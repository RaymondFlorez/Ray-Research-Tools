"""Build the research terminal: one self-contained HTML file (no network needed to view it).

Three modes, switched in the page: Scientific (mathematics and diagnostics),
Analyst (evidence, assumptions, probabilities, scenarios) and Public (plain
English). Every forecast panel shows its reference date, uncertainty,
assumptions and validation status.

Usage:  python -m alphalytica.dashboard.build  ->  dashboard/index.html
"""

from __future__ import annotations

import json
from datetime import date

import numpy as np
import pandas as pd

from ..forecast import ledger
from ..paths import RESULTS, ROOT

OUT = ROOT / "dashboard" / "index.html"


def headline_curve(fc: dict, n_draws: int = 2000):
    """Recompute the headline conditional survival curve with an 80% band over parameter draws."""
    from ..survival.design import Standardiser, to_survdata
    from ..survival.models import ParametricSurvival, log_survival_np
    from ..validation.tournament import pooled_dataset

    name = fc["headline_model"]
    fam, _, xx = name.partition("+")
    age = fc["age_years"]
    full = pooled_dataset()
    i = full.index[full.war_id == "UCDP-13243-2022-02-24"][0]
    full.loc[i, "dur_lower"], full.loc[i, "dur_upper"] = age, np.inf
    st = Standardiser().fit(full)
    X = st.transform(full)
    m = ParametricSurvival(fam, use_covariates=bool(xx)).fit(to_survdata(full, X))
    th = m.param_draws(n_draws, np.random.default_rng(0))
    h = np.linspace(0, 10, 241)
    p = X.shape[1] if xx else 0
    eta = th[:, 0] + (th[:, 1:1 + p] @ X[full.index.get_loc(i)] if p else 0)
    sh = th[:, -1] if th.shape[1] > 1 + p else np.zeros(n_draws)
    lS = log_survival_np(fam, (age + h)[None, :], eta[:, None], sh[:, None])
    lS0 = log_survival_np(fam, np.array([[age]]), eta[:, None], sh[:, None])
    F = 1 - np.exp(lS - lS0)
    return dict(h=h.tolist(), mean=F.mean(0).tolist(), lo=np.quantile(F, 0.1, 0).tolist(),
                hi=np.quantile(F, 0.9, 0).tolist())


def _load(name):
    p = RESULTS / name
    return json.loads(p.read_text()) if p.exists() else None


def gather() -> dict:
    fc = _load("ukraine_forecast.json")
    summ = pd.read_csv(RESULTS / "tournament_summary.csv")
    comp = _load("tournament_comparisons.json")
    rows = pd.read_parquet(RESULTS / "tournament_rows.parquet")
    pit = {}
    for model in ("weibull", "lognormal", "weibull+X"):
        g = rows[(rows.model == model) & (rows.dataset == "pooled_cow_ucdp") & (rows.kind == "conditional")]
        from ..survival.metrics import pit_histogram

        pit[model] = pit_histogram(g.pit_lo.to_numpy(), g.pit_hi.to_numpy(), 10).tolist()
    ev = pd.read_csv(RESULTS / "evidence_registry.csv")
    ev = ev[~ev.variable.isin(["population_total_defacto", "gdp_current_usd"]) | (ev.period_start >= "2019-01-01")]
    data = dict(
        built=date.today().isoformat(),
        forecast=fc, curve=headline_curve(fc) if fc else None,
        tournament=json.loads(summ.to_json(orient="records")), comparisons=comp, pit=pit,
        measurement=_load("measurement.json"), regimes=_load("regimes.json"),
        scenarios=_load("scenarios.json"), sensitivity=_load("sensitivity.json"),
        evidence=json.loads(ev.to_json(orient="records")),
        ledger=[dict(id=r["forecast_id"], date=r["reference_date"], hash=r["record_hash"][:12],
                     parent=r.get("parent_id")) for r in ledger.read()],
        ledger_ok=not ledger.verify(),
    )
    return data


TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Alphalytica research terminal</title>
<style>
.viz-root{color-scheme:light;--surface-1:#ffffff;--surface-2:#f6f6f4;--border:#e2e2de;--text-primary:#191919;
 --text-secondary:#666666;--grid:#ececec;--series-1:#257de0;--series-2:#f47230;--series-3:#00b894;--band:rgba(37,125,224,.16);
 --warn-bg:#fff6e0;--warn-ink:#7a4d00}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])) .viz-root{color-scheme:dark;--surface-1:#191919;
 --surface-2:#222222;--border:#333333;--text-primary:#efefef;--text-secondary:#9c9c9c;--grid:#2c2c2c;--series-1:#338ced;
 --series-2:#e76624;--series-3:#00a888;--band:rgba(51,140,237,.22);--warn-bg:#3a2e12;--warn-ink:#f2cf7a}}
:root[data-theme="dark"] .viz-root{color-scheme:dark;--surface-1:#191919;--surface-2:#222222;--border:#333333;
 --text-primary:#efefef;--text-secondary:#9c9c9c;--grid:#2c2c2c;--series-1:#338ced;--series-2:#e76624;--series-3:#00a888;
 --band:rgba(51,140,237,.22);--warn-bg:#3a2e12;--warn-ink:#f2cf7a}
body{margin:0}
.viz-root{background:var(--surface-2);color:var(--text-primary);font:14px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;min-height:100vh}
header{position:sticky;top:0;z-index:5;background:var(--surface-1);border-bottom:1px solid var(--border);padding:10px 20px;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
header h1{font-size:16px;margin:0;font-weight:650}
.modes button,.theme{border:1px solid var(--border);background:var(--surface-1);color:var(--text-primary);padding:5px 12px;border-radius:6px;cursor:pointer;font:inherit}
.modes button[aria-pressed=true]{background:var(--text-primary);color:var(--surface-1)}
main{max-width:1180px;margin:0 auto;padding:18px 20px 60px;display:grid;grid-template-columns:repeat(auto-fit,minmax(520px,1fr));gap:16px}
section{background:var(--surface-1);border:1px solid var(--border);border-radius:10px;padding:16px 18px}
section.wide{grid-column:1/-1}
h2{font-size:15px;margin:0 0 4px}
.sub{color:var(--text-secondary);font-size:12.5px;margin:0 0 10px}
.meta{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
.chip{font-size:11.5px;border:1px solid var(--border);border-radius:99px;padding:2px 9px;color:var(--text-secondary)}
.chip b{color:var(--text-primary);font-weight:600}
.hero{display:flex;gap:28px;flex-wrap:wrap;margin:6px 0 4px}
.hero div{min-width:120px}.hero .n{font-size:30px;font-weight:650;letter-spacing:-.5px}.hero .l{font-size:12px;color:var(--text-secondary)}
.warn{background:var(--warn-bg);color:var(--warn-ink);border-radius:8px;padding:8px 12px;font-size:13px;margin:8px 0}
table{border-collapse:collapse;width:100%;font-size:12.5px}th,td{text-align:left;padding:4px 8px;border-bottom:1px solid var(--border);vertical-align:top}
th{color:var(--text-secondary);font-weight:600}td.num{text-align:right;font-variant-numeric:tabular-nums}
details{margin-top:8px}summary{cursor:pointer;color:var(--text-secondary);font-size:12.5px}
.scroll{max-height:340px;overflow:auto}
svg text{fill:var(--text-secondary);font-size:11px}svg .lbl{fill:var(--text-primary)}
.tip{position:fixed;pointer-events:none;background:var(--surface-1);color:var(--text-primary);border:1px solid var(--border);border-radius:6px;padding:6px 9px;font-size:12px;box-shadow:0 4px 14px rgba(0,0,0,.12);display:none;z-index:9;max-width:320px}
.legend{display:flex;gap:14px;font-size:12px;color:var(--text-secondary);margin:4px 0}.legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;vertical-align:-1px}
[data-mode]{display:none}
body.m-scientific [data-mode~=scientific],body.m-analyst [data-mode~=analyst],body.m-public [data-mode~=public]{display:block}
code,.mono{font-family:ui-monospace,Menlo,monospace;font-size:12px}
p{margin:6px 0}
</style></head>
<body class="m-analyst"><div class="viz-root">
<header><h1>Alphalytica &middot; conflict-duration research terminal</h1>
<div class="modes" role="group" aria-label="Presentation mode">
<button data-set="scientific">Scientific</button><button data-set="analyst" aria-pressed="true">Analyst</button><button data-set="public">Public</button></div>
<button class="theme" id="theme">Toggle theme</button>
<span class="sub" style="margin:0" id="built"></span></header>
<main id="main"></main><div class="tip" id="tip"></div></div>
<script>
const D = __DATA__;
const $ = (s, r=document) => r.querySelector(s);
const fmtP = p => (p*100).toFixed(p < 0.1 ? 1 : 0) + '%';
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const tip = $('#tip');
function showTip(e, html){tip.innerHTML = html; tip.style.display='block'; const x=Math.min(e.clientX+14, innerWidth-330); tip.style.left=x+'px'; tip.style.top=(e.clientY+14)+'px'}
function hideTip(){tip.style.display='none'}
document.querySelectorAll('.modes button').forEach(b => b.onclick = () => {
  document.body.className = 'm-' + b.dataset.set;
  document.querySelectorAll('.modes button').forEach(x => x.setAttribute('aria-pressed', x === b));
});
$('#theme').onclick = () => { const r = document.documentElement; r.dataset.theme = (r.dataset.theme === 'dark' || (!r.dataset.theme && matchMedia('(prefers-color-scheme: dark)').matches)) ? 'light' : 'dark'; };
$('#built').textContent = 'Built ' + D.built;

// ---------- tiny SVG chart kit: one y-axis, recessive grid, 2px lines, hover layer ----------
function axes(W, H, m, xs, ys, xt, yt, xfmt, yfmt){
  let g = '';
  yt.forEach(v => { const y = ys(v); g += `<line x1="${m.l}" x2="${W-m.r}" y1="${y}" y2="${y}" stroke="var(--grid)"/><text x="${m.l-6}" y="${y+4}" text-anchor="end">${yfmt(v)}</text>`; });
  xt.forEach(v => { const x = xs(v); g += `<text x="${x}" y="${H-m.b+16}" text-anchor="middle">${xfmt(v)}</text>`; });
  g += `<line x1="${m.l}" x2="${W-m.r}" y1="${H-m.b}" y2="${H-m.b}" stroke="var(--text-secondary)" stroke-opacity=".5"/>`;
  return g;
}
function lineChart(el, o){
  const W = el.clientWidth || 520, H = o.h || 260, m = {l:46, r:o.rightPad||90, t:12, b:30};
  const xs = v => m.l + (v - o.x0) / (o.x1 - o.x0) * (W - m.l - m.r);
  const ys = v => H - m.b - (v - o.y0) / (o.y1 - o.y0) * (H - m.t - m.b);
  let s = `<svg width="${W}" height="${H}" role="img" aria-label="${esc(o.label)}">` + axes(W, H, m, xs, ys, o.xt, o.yt, o.xfmt, o.yfmt);
  (o.bands||[]).forEach(b => { const pts = b.x.map((x,i)=>`${xs(x)},${ys(b.hi[i])}`).concat(b.x.map((x,i)=>`${xs(x)},${ys(b.lo[i])}`).reverse()); s += `<polygon points="${pts.join(' ')}" fill="${b.fill}" stroke="none"/>`; });
  o.series.forEach(se => {
    s += `<polyline fill="none" stroke="${se.color}" stroke-width="2" stroke-linejoin="round" ${se.dash?'stroke-dasharray="5 4"':''} points="${se.x.map((x,i)=>`${xs(x)},${ys(se.y[i])}`).join(' ')}"/>`;
    if (se.label){ const i = se.x.length-1; s += `<text class="lbl" x="${xs(se.x[i])+6}" y="${ys(se.y[i])+4}">${esc(se.label)}</text>`; }
  });
  (o.points||[]).forEach(p => { s += `<circle cx="${xs(p.x)}" cy="${ys(p.y)}" r="4.5" fill="${p.color}" stroke="var(--surface-1)" stroke-width="2" data-tip="${esc(p.tip)}"/>`; });
  s += `<line id="xh" x1="0" x2="0" y1="${m.t}" y2="${H-m.b}" stroke="var(--text-secondary)" stroke-opacity=".5" visibility="hidden"/>`;
  s += `<rect x="${m.l}" y="${m.t}" width="${W-m.l-m.r}" height="${H-m.t-m.b}" fill="transparent" class="hit"/></svg>`;
  el.innerHTML = s;
  const svg = el.querySelector('svg'), xh = svg.querySelector('#xh');
  svg.querySelector('.hit').addEventListener('mousemove', e => {
    const r = svg.getBoundingClientRect(), px = e.clientX - r.left, xv = o.x0 + (px - m.l) / (W - m.l - m.r) * (o.x1 - o.x0);
    const base = o.series[0]; let k = 0, best = 1e9; base.x.forEach((x,i)=>{ const d=Math.abs(x-xv); if(d<best){best=d;k=i} });
    xh.setAttribute('x1', xs(base.x[k])); xh.setAttribute('x2', xs(base.x[k])); xh.setAttribute('visibility','visible');
    showTip(e, o.tip(k));
  });
  svg.querySelector('.hit').addEventListener('mouseleave', () => { xh.setAttribute('visibility','hidden'); hideTip(); });
  svg.querySelectorAll('circle[data-tip]').forEach(c => { c.addEventListener('mousemove', e => showTip(e, c.dataset.tip)); c.addEventListener('mouseleave', hideTip); });
}
function hbar(el, rows, o){
  // rows: {label, value, lo?, hi?, color, tip, note?}; values may be negative; one axis.
  const W = el.clientWidth || 520, bh = 18, gap = 6, m = {l:o.labelW||190, r:60, t:6, b:26}, H = m.t + m.b + rows.length*(bh+gap);
  const vmin = Math.min(o.min ?? 0, ...rows.map(r=>r.lo ?? r.value)), vmax = Math.max(o.max ?? 0, ...rows.map(r=>r.hi ?? r.value));
  const xs = v => m.l + (v - vmin) / ((vmax - vmin) || 1) * (W - m.l - m.r);
  let s = `<svg width="${W}" height="${H}" role="img" aria-label="${esc(o.label)}">`;
  (o.ticks||[]).forEach(t => { s += `<line x1="${xs(t)}" x2="${xs(t)}" y1="${m.t}" y2="${H-m.b}" stroke="var(--grid)"/><text x="${xs(t)}" y="${H-m.b+15}" text-anchor="middle">${o.fmt(t)}</text>`; });
  rows.forEach((r, i) => {
    const y = m.t + i*(bh+gap), x0 = xs(Math.max(0, vmin)), x1 = xs(r.value);
    s += `<text class="lbl" x="${m.l-8}" y="${y+bh/2+4}" text-anchor="end">${esc(r.label)}</text>`;
    if (o.dots){ if (r.lo!=null) s += `<line x1="${xs(r.lo)}" x2="${xs(r.hi)}" y1="${y+bh/2}" y2="${y+bh/2}" stroke="${r.color}" stroke-width="2"/>`;
      s += `<circle cx="${x1}" cy="${y+bh/2}" r="5" fill="${r.color}" stroke="var(--surface-1)" stroke-width="2"/>`; }
    else { const a = Math.min(x0,x1), w = Math.max(Math.abs(x1-x0), 1); s += `<rect x="${a}" y="${y}" width="${w}" height="${bh}" rx="4" fill="${r.color}" ${r.hatch?'fill-opacity=".45"':''}/>`;
      if (r.lo!=null) s += `<line x1="${xs(r.lo)}" x2="${xs(r.hi)}" y1="${y+bh/2}" y2="${y+bh/2}" stroke="var(--text-primary)" stroke-opacity=".6" stroke-width="1.5"/>`; }
    s += `<text x="${Math.max(x1, xs(r.hi ?? r.value))+6}" y="${y+bh/2+4}">${o.fmt(r.value)}${r.note?' '+esc(r.note):''}</text>`;
    s += `<rect x="0" y="${y-gap/2}" width="${W}" height="${bh+gap}" fill="transparent" data-tip="${esc(r.tip)}"/>`;
  });
  if (o.zero) s += `<line x1="${xs(0)}" x2="${xs(0)}" y1="${m.t}" y2="${H-m.b}" stroke="var(--text-secondary)"/>`;
  el.innerHTML = s + '</svg>';
  el.querySelectorAll('rect[data-tip]').forEach(c => { c.addEventListener('mousemove', e => showTip(e, c.dataset.tip)); c.addEventListener('mouseleave', hideTip); });
}
function table(cols, rows){ return `<table><thead><tr>${cols.map(c=>`<th>${esc(c[0])}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr>${cols.map(c=>`<td class="${c[2]||''}">${c[1](r)}</td>`).join('')}</tr>`).join('')}</tbody></table>`; }
function section(html, cls=''){ const s = document.createElement('section'); s.className = cls; s.innerHTML = html; $('#main').appendChild(s); return s; }
const C1 = 'var(--series-1)', C2 = 'var(--series-2)', C3 = 'var(--series-3)';

const F = D.forecast, H = F.forecasts[F.headline_model];
const meta = `<div class="meta"><span class="chip">Reference date <b>${F.reference_date}</b></span><span class="chip">War last verified ongoing <b>${F.last_verified_ongoing}</b></span><span class="chip">Age <b>${F.age_years.toFixed(2)} years</b></span><span class="chip">Model <b>${F.headline_model}</b> (chosen by tournament)</span><span class="chip">Validation <b>family validated; this case unresolved</b></span></div>`;

// ---------- 1. headline forecast ----------
{
  const p = H.p_end_within, q = H.end_date_quantiles;
  const s = section(`<h2>Russia&ndash;Ukraine: probability the war ends within a given time</h2>
  <p class="sub">Conditional on the war still running on ${F.last_verified_ongoing}. &ldquo;Ends&rdquo; = UCDP episode termination: a calendar year with fewer than 25 battle deaths, not necessarily a peace treaty.</p>${meta}
  <div class="hero"><div><div class="n">${fmtP(p['1'])}</div><div class="l">ends within 1 year</div></div><div><div class="n">${fmtP(p['2'])}</div><div class="l">within 2 years</div></div><div><div class="n">${fmtP(p['5'])}</div><div class="l">within 5 years</div></div><div><div class="n">${q['0.5']}</div><div class="l">median end date</div></div></div>
  <div id="c-surv"></div>
  <div class="warn"><b>Likely too early.</b> In historical testing this model under-predicted how long already-running wars lasted (mean PIT 0.62 against 0.50 if calibrated), and its 2022 forecasts for this war were far too optimistic. Better-calibrated models give 33&ndash;39% for the 2-year horizon; a reasonable range is about 35&ndash;50%.</div>
  <div data-mode="public"><p>Think of this as: among wars in the historical record that looked like this one (started between states and already ${F.age_years.toFixed(1)} years old), how quickly did they end? The record says long wars tend to keep going: each extra year a war lasts makes the next year&rsquo;s end a little less likely. This model knows <b>nothing</b> about negotiations, front lines or politics, and it does not try to. It is a base rate, not a prediction about specific events.</p></div>
  <div data-mode="analyst"><p>Shaded band: 80% interval over parameter uncertainty. Assumptions: the war belongs to the reference class of interstate wars 1816&ndash;2024 (COW + UCDP); termination hazard depends only on age; no Ukraine-specific covariates (the tournament found pre-war covariates hurt out-of-sample accuracy). Median end-date interval (10&ndash;90%): <b>${q['0.1']}</b> to <b>${q['0.9']}</b>.</p></div>
  <div data-mode="scientific"><p class="mono">S(t | T &gt; a) = exp{-[(t/&sigma;)^k - (a/&sigma;)^k]}, &sigma; = exp(&beta;<sub>0</sub>), k = exp(&gamma;); MAP + Laplace, ${H.params?('&beta;0='+H.params[0].toFixed(3)+' &plusmn; '+H.param_sd[0].toFixed(3)+', log k='+H.params[1].toFixed(3)+' &plusmn; '+H.param_sd[1].toFixed(3)):''}. a = ${F.age_years.toFixed(3)} y. Curve averages 2,000 posterior draws; band = draw-wise 10th/90th percentiles of F.</p></div>
  <details><summary>Table view and all models</summary>${table([['Model',r=>esc(r[0])],['P(end ≤1y)',r=>fmtP(r[1].p_end_within['1']),'num'],['≤2y',r=>fmtP(r[1].p_end_within['2']),'num'],['≤5y',r=>fmtP(r[1].p_end_within['5']),'num'],['Median end',r=>esc((r[1].end_date_quantiles||{})['0.5']||'—')],['Tournament cond. log score',r=>r[1].tournament_conditional_log_score!=null?r[1].tournament_conditional_log_score.toFixed(3):'—','num']], Object.entries(F.forecasts))}</details>`, 'wide');
  const cv = D.curve;
  lineChart(s.querySelector('#c-surv'), {label:'Cumulative probability of termination', x0:0, x1:10, y0:0, y1:1, xt:[0,1,2,3,4,5,6,7,8,9,10], yt:[0,.25,.5,.75,1],
    xfmt:v=>'+'+v+'y', yfmt:v=>(v*100)+'%', bands:[{x:cv.h, lo:cv.lo, hi:cv.hi, fill:'var(--band)'}],
    series:[{x:cv.h, y:cv.mean, color:C1, label:'P(ended)'}],
    tip:k=>`<b>+${cv.h[k].toFixed(2)} years</b><br>P(ended): ${fmtP(cv.mean[k])}<br>80% band: ${fmtP(cv.lo[k])} – ${fmtP(cv.hi[k])}`});
}

// ---------- 2. revisions ----------
{
  const tr = D.forecast.sequential_replay.trajectory;
  const s = section(`<h2>How the forecast has been revised</h2><p class="sub">Sequential Bayesian replay: the model trained only on wars before 2022, updated each quarter with one fact, &ldquo;still running&rdquo;. Every point is an immutable ledger record (hash chain ${D.ledger_ok?'verified':'<b>FAILED</b>'}).</p>
  <div class="legend"><span><i style="background:${C1}"></i>P(end within 1 year)</span><span><i style="background:${C2}"></i>P(end within 2 years)</span></div><div id="c-rev"></div>
  <div data-mode="public"><p>Early in 2022 the historical record said most interstate wars end within a year or two. Each quarter the war continued, the model learned it is in the long-war part of the distribution, and the chance of ending soon went down.</p></div>
  <div data-mode="analyst scientific"><p>Resolved replay forecasts (horizons already passed, all resolved &ldquo;not ended&rdquo;): mean Brier <b>${(D.forecast.sequential_replay.resolved_mean_brier??0).toFixed(3)}</b> over ${D.forecast.sequential_replay.resolved_scores.length} probability statements. By horizon: ${(()=>{const g={}; D.forecast.sequential_replay.resolved_scores.forEach(r=>{(g[r.horizon]=g[r.horizon]||[]).push(r.brier)}); return Object.entries(g).sort((a,b)=>a[0]-b[0]).map(([h,v])=>`${h}y <b>${(v.reduce((x,y)=>x+y,0)/v.length).toFixed(2)}</b> (n=${v.length})`).join(' · ');})()}. A flat 50% forecast scores 0.25: at 2 and 3 years the model did worse. It badly over-predicted early termination of this war. These are overlapping forecasts of one war, so they cannot validate or reject the method, but they are a warning that this war sits in the tail of the reference class.</p></div>
  <div data-mode="public"><p>In March 2022 this method said there was an 80% chance the war would be over by March 2024. It was wrong. The forecast has been coming down ever since.</p></div>
  <details><summary>Table view and ledger</summary>${table([['Date',r=>r.date],['Age (y)',r=>r.age.toFixed(2),'num'],['P(≤1y)',r=>fmtP(r.p_end_1y),'num'],['P(≤2y)',r=>fmtP(r.p_end_2y),'num'],['Median end date',r=>r.median_end_date]], tr)}<p class="mono">${D.ledger.length} ledger records; latest ${esc(D.ledger.at(-1)?.id)} #${esc(D.ledger.at(-1)?.hash)}</p></details>`);
  const x = tr.map(r => r.age);
  lineChart(s.querySelector('#c-rev'), {label:'Forecast revisions', x0:0, x1:Math.ceil(Math.max(...x)), y0:0, y1:1, xt:[0,1,2,3,4,5], yt:[0,.25,.5,.75,1], xfmt:v=>2022+v+'', yfmt:v=>(v*100)+'%',
    series:[{x, y:tr.map(r=>r.p_end_1y), color:C1, label:'≤1 year'}, {x, y:tr.map(r=>r.p_end_2y), color:C2, label:'≤2 years'}],
    tip:k=>`<b>${tr[k].date}</b><br>P(≤1y) ${fmtP(tr[k].p_end_1y)} · P(≤2y) ${fmtP(tr[k].p_end_2y)}<br>median end ${tr[k].median_end_date}`});
}

// ---------- 3. tournament ----------
{
  const T = D.tournament.filter(r => r.dataset === 'pooled_cow_ucdp' && r.kind === 'conditional' && r.mean_log_score != null && r.mean_log_score > -3);
  T.sort((a,b) => b.mean_log_score - a.mean_log_score);
  const cmp = Object.fromEntries((D.comparisons||[]).filter(c => c.dataset==='pooled_cow_ucdp' && c.kind==='conditional' && c.ci95).map(c => [c.a, c]));
  const s = section(`<h2>Forecasting tournament: does complexity help?</h2><p class="sub">Out-of-sample log score on conditional forecasts (wars already running), rolling origins 1880&ndash;2004, pooled COW + UCDP. Higher is better. Whiskers: 95% war-clustered bootstrap CI of the difference from Weibull, placed on the model&rsquo;s score.</p><div id="c-tour"></div>
  <div data-mode="public"><p>We tested a dozen ways of forecasting how long wars last, each using only information available at the time. The simplest serious one won. Adding facts about the warring states (military strength, great-power involvement) made forecasts <b>worse</b>.</p></div>
  <div data-mode="analyst scientific"><p>Models scoring below &minus;3 (reference class, Cox) are omitted from the chart; they put near-zero mass on observed outcomes beyond the training range (see table). Covariate models have onset C-index &lt; 0.5. The Bayesian competing-risk model is not better than covariate-free Weibull: difference ${cmp['bayes_cr_weibull+X']?cmp['bayes_cr_weibull+X'].mean_diff.toFixed(3)+' ['+cmp['bayes_cr_weibull+X'].ci95.map(v=>v.toFixed(3)).join(', ')+']':'n/a'}.</p></div>
  <details><summary>Table view (all models, both datasets)</summary><div class="scroll">${table([['Dataset',r=>r.dataset],['Kind',r=>r.kind],['Model',r=>r.model],['n',r=>r.n,'num'],['Log score',r=>r.mean_log_score!=null?r.mean_log_score.toFixed(3):'—','num'],['IBS',r=>r.ibs.toFixed(3),'num'],['80% cov.',r=>r.cov80!=null?r.cov80.toFixed(2):'—','num'],['50% cov.',r=>r.cov50!=null?r.cov50.toFixed(2):'—','num'],['C-index',r=>r.c_index!=null?r.c_index.toFixed(2):'—','num']], D.tournament)}</div></details>`);
  hbar(s.querySelector('#c-tour'), T.map(r => { const c = cmp[r.model]; return {label:r.model, value:r.mean_log_score,
    lo: c ? r.mean_log_score - (c.mean_diff - c.ci95[0]) : null, hi: c ? r.mean_log_score + (c.ci95[1] - c.mean_diff) : null,
    color: r.model.includes('+X') ? C2 : C1, tip:`<b>${r.model}</b><br>log score ${r.mean_log_score.toFixed(3)} (n=${r.n}, ${r.n_wars} wars)<br>80% coverage ${r.cov80.toFixed(2)}${c?'<br>vs Weibull: '+c.mean_diff.toFixed(3)+' ['+c.ci95.map(v=>v.toFixed(3)).join(', ')+']':''}`}; }),
    {label:'Tournament', dots:true, min:Math.min(...T.map(r=>r.mean_log_score))-0.2, max:-1.2, ticks:[-2.2,-2,-1.8,-1.6,-1.4,-1.2], fmt:v=>v.toFixed(2)});
  s.querySelector('#c-tour').insertAdjacentHTML('beforebegin', `<div class="legend"><span><i style="background:${C1}"></i>no covariates</span><span><i style="background:${C2}"></i>with pre-war covariates</span></div>`);
}

// ---------- 4. calibration ----------
{
  const s = section(`<h2>Calibration: PIT histogram</h2><p class="sub">Conditional forecasts, pooled tournament. A calibrated model gives a flat histogram (dashed line). Mass piled at the edges = overconfidence. Mass on the right = wars lasted longer than forecast: the Weibull&rsquo;s mean PIT on running wars is 0.62, so the headline leans toward too-early endings.</p><div class="legend"><span><i style="background:${C1}"></i>weibull</span><span><i style="background:${C2}"></i>lognormal</span><span><i style="background:${C3}"></i>weibull+X</span></div><div id="c-pit"></div>
  <div data-mode="public"><p>This checks whether &ldquo;80% sure&rdquo; really means right 80% of the time. The answer: for wars that are already running, no. They tended to last longer than the forecast said, so treat the headline as leaning toward too-early endings.</p></div>`);
  const bins = [...Array(10).keys()].map(i => i/10 + 0.05);
  const norm = a => { const t = a.reduce((x,y)=>x+y,0); return a.map(v => v / t * 10); };
  const P = D.pit;
  const pmax = Math.ceil(2 * Math.max(...['weibull','lognormal','weibull+X'].flatMap(k => norm(P[k])))) / 2;
  lineChart(s.querySelector('#c-pit'), {label:'PIT histogram', x0:0, x1:1, y0:0, y1:pmax, xt:[0,.2,.4,.6,.8,1], yt:[...Array(Math.round(pmax*2)+1).keys()].map(i=>i/2), xfmt:v=>v.toFixed(1), yfmt:v=>v.toFixed(1), rightPad:80,
    series:[{x:bins, y:norm(P.weibull), color:C1, label:'weibull'}, {x:bins, y:norm(P.lognormal), color:C2, label:'lognormal'}, {x:bins, y:norm(P['weibull+X']), color:C3, label:'weibull+X'}, {x:[0,1], y:[1,1], color:'var(--text-secondary)', dash:true}],
    tip:k=>`PIT bin ${(k/10).toFixed(1)}–${(k/10+.1).toFixed(1)}<br>weibull ${norm(P.weibull)[k].toFixed(2)} · lognormal ${norm(P.lognormal)[k].toFixed(2)} · weibull+X ${norm(P['weibull+X'])[k].toFixed(2)}`});
}

// ---------- 5. reference class ----------
{
  const rc = F.reference_class_at_current_age;
  section(`<h2>The reference class is thin</h2><p class="sub">How many wars in the database reached this war&rsquo;s current age?</p>
  <div class="hero"><div><div class="n">${rc.n_wars_lasting_at_least_age_certain}</div><div class="l">certainly lasted &ge; ${F.age_years.toFixed(1)} y</div></div><div><div class="n">${rc.n_wars_possibly_lasting_age}</div><div class="l">possibly (interval-censored)</div></div><div><div class="n">${rc.n_wars_in_database}</div><div class="l">wars in database</div></div></div>
  <div class="warn">The conditional forecast extrapolates the shape of the hazard into a region with very few observed wars. Most of its content comes from the fitted shape parameter, not from wars like this one.</div>
  <details><summary>The wars</summary>${table([['War',r=>esc(r.war_id)],['Start',r=>r.start_year],['End',r=>r.end_year],['Duration (y)',r=>r.dur_lower.toFixed(1)+'–'+(r.dur_upper==null||r.dur_upper>1e6?'∞':r.dur_upper.toFixed(1)),'num'],['Outcome',r=>esc(r.cause??'—')]], rc.wars)}</details>`);
}

// ---------- 6. scenarios ----------
if (D.scenarios){
  const S = D.scenarios;
  const s = section(`<h2>Conditional scenario laboratory</h2><p class="sub">P(war ends within 2 years) <b>if</b> each scenario held. No scenario has a probability of occurring: we have no defensible method to assign one. Faded bars rely on an <b>assumed, unestimated</b> link from national conditions to termination.</p><div id="c-scen"></div>
  <div class="warn">Scenarios without an assumed link give the baseline number by construction: in the empirically supported model, aid, damage, displacement and output do not move the termination hazard. Any difference you see comes from a stated assumption, listed in the table.</div>
  <div data-mode="public"><p>&ldquo;What if&rdquo; experiments. They show how much the answer would change <i>if</i> you believe a given mechanism, not how likely that mechanism is.</p></div>
  <details open><summary>Assumptions, links and evidence</summary><div class="scroll">${table([['Scenario',r=>'<b>'+esc(r.title)+'</b>'],['P(≤2y)',r=>fmtP(r.p_end_2y)+' ±'+(r.p_end_2y_mcse*100).toFixed(1),'num'],['Assumed link',r=>r.link_assumed?'<span class="mono">'+esc(JSON.stringify(r.termination_link))+'</span>':'none'],['GCT pop. 3y (M)',r=>r.pop_gct_3y['q0.5'].toFixed(1)+' ['+r.pop_gct_3y['q0.05'].toFixed(1)+', '+r.pop_gct_3y['q0.95'].toFixed(1)+']','num'],['Assumptions',r=>esc(r.assumptions)],['Evidence',r=>esc(r.evidence)]], S)}</div></details>`, 'wide');
  hbar(s.querySelector('#c-scen'), S.map(r => ({label:r.title, value:r.p_end_2y, lo:r.p_end_2y-2*r.p_end_2y_mcse, hi:r.p_end_2y+2*r.p_end_2y_mcse, color:r.link_assumed?C2:C1, hatch:r.link_assumed,
    note:r.link_assumed?'(assumed link)':'', tip:`<b>${esc(r.title)}</b><br>P(end ≤2y) ${fmtP(r.p_end_2y)} ± ${(2*r.p_end_2y_mcse*100).toFixed(1)} pts (MC)<br>Δ vs baseline ${(r.delta_p_end_2y_vs_baseline*100).toFixed(1)} pts`})),
    {label:'Scenarios', labelW:400, min:0, max:Math.max(...S.map(r=>r.p_end_2y))*1.15, ticks:[0,.1,.2,.3,.4,.5].filter(t=>t<=Math.max(...S.map(r=>r.p_end_2y))*1.15), fmt:v=>(v*100).toFixed(0)+'%'});
}

// ---------- 7. sensitivity ----------
if (D.sensitivity){
  const idx = D.sensitivity.sobol.indices.p_end_2y || [];
  idx.sort((a,b) => b.ST - a.ST);
  const s = section(`<h2>What drives forecast uncertainty?</h2><p class="sub">Sobol total-effect indices for P(end within 2 years) over the simulator&rsquo;s parameters (${D.sensitivity.sobol.n_runs} runs). Whiskers: bootstrap 95% CI.</p><div id="c-sob"></div>
  <div data-mode="public"><p>Which unknowns matter most for the answer. Long bars are where better information would change the forecast most.</p></div>
  <div data-mode="scientific"><p>Ranges: ${D.sensitivity.problem.names.map((n,i)=>`<span class="mono">${n}</span> ∈ [${D.sensitivity.problem.bounds[i].join(', ')}]`).join('; ')}. Survival shifts are in posterior SDs of the headline model. &gamma; links are assumptions spanning &ldquo;no effect&rdquo; to strong effects.</p></div>
  <div data-mode="analyst scientific" class="warn">Read with care: the support level <span class="mono">mu_S</span> can only move termination through the assumed link <span class="mono">gamma_S</span>. Its large index means the <i>assumed</i> support-termination link, if you believe in one, matters as much as all historical-model uncertainty. With links at zero (the headline), only the two survival parameters move the forecast (tornado table).</div>
  <details><summary>Table view, Morris screening and tornado</summary>${table([['Parameter',r=>r.param],['S1',r=>r.S1.toFixed(3),'num'],['ST',r=>r.ST.toFixed(3),'num'],['ST 95% CI ±',r=>r.ST_conf.toFixed(3),'num']], idx)}
  ${table([['Morris parameter',r=>r.param],['μ*',r=>r.mu_star.toFixed(4),'num'],['σ',r=>r.sigma.toFixed(4),'num']], (D.sensitivity.morris.indices.p_end_2y||[]).slice().sort((a,b)=>b.mu_star-a.mu_star))}
  ${table([['Tornado parameter',r=>r.param],['at low',r=>fmtP(r.output_at_low),'num'],['at high',r=>fmtP(r.output_at_high),'num'],['swing (pts)',r=>(r.swing*100).toFixed(1),'num']], D.sensitivity.tornado.rows)}</details>`, 'wide');
  hbar(s.querySelector('#c-sob'), idx.map(r => ({label:r.param, value:Math.max(r.ST,0), lo:Math.max(r.ST-r.ST_conf,0), hi:r.ST+r.ST_conf, color: r.param.startsWith('surv')?C1:(r.param.startsWith('gamma')?C2:C3),
    tip:`<b>${r.param}</b><br>total effect ${r.ST.toFixed(3)} ± ${r.ST_conf.toFixed(3)}<br>first order ${r.S1.toFixed(3)}`})), {label:'Sobol', min:0, max:1, ticks:[0,.25,.5,.75,1], fmt:v=>v.toFixed(2)});
  s.querySelector('#c-sob').insertAdjacentHTML('beforebegin', `<div class="legend"><span><i style="background:${C1}"></i>empirical survival parameters</span><span><i style="background:${C2}"></i>assumed termination links</span><span><i style="background:${C3}"></i>structural parameters</span></div>`);
}

// ---------- 8. measurement ----------
if (D.measurement){
  const M = D.measurement, L = M.latent;
  const qx = L.map((r,i) => 2021.5 + i*0.25);
  const obs = D.evidence.filter(e => e.variable === 'population_gct_resident' && e.value != null);
  const toX = d => { const t = new Date(d); return t.getFullYear() + t.getMonth()/12; };
  const mid = e => (toX(e.period_start) + toX(e.period_end)) / 2;
  const s = section(`<h2>Latent population: government-controlled territory</h2><p class="sub">Bayesian measurement model (Student-t errors, instrument biases, population conservation). Band: 90% posterior interval. Dots: reported estimates (${obs.length}).</p><div class="legend"><span><i style="background:${C1}"></i>resident, government-controlled (posterior)</span><span><i style="background:${C2}"></i>refugees abroad (posterior)</span></div><div id="c-pop"></div>
  <div class="meta"><span class="chip">divergences <b>${M.divergences}</b></span><span class="chip">max R&#770; <b>${M.max_rhat.toFixed(3)}</b></span><span class="chip">min ESS <b>${Math.round(M.min_ess_bulk)}</b></span><span class="chip">reports used <b>${M.n_independent_used}</b> of ${M.n_reports_total}</span></div>
  <div class="warn">Weakly identified: prewar occupied share (posterior/prior variance ratio ${(1-M.identifiability.share_occupied0.contraction).toFixed(2)}) and the population drift. Values before 2025 are inferred almost entirely from the prior and the conservation constraint: no government-controlled-territory estimate before Nov 2025 is in the evidence base.</div>
  <div data-mode="public"><p>Nobody counts Ukraine&rsquo;s population in wartime. Estimates disagree by millions because they measure different things and use different methods. The model treats each source as a noisy, possibly biased reading and works out the most plausible range.</p></div>
  <details><summary>Source biases, leave-one-instrument-out, information value</summary>${table([['Instrument',r=>esc(r.instrument)],['Bias (×)',r=>r.multiplicative_median.toFixed(3),'num'],['90% interval (log)',r=>r.q05.toFixed(2)+' to '+r.q95.toFixed(2),'num']], M.biases)}
  ${table([['Excluded instrument',r=>esc(r.excluded)],['GCT pop. Q4 2026 (M)',r=>r.R_gct_median.toFixed(2)+' ['+r.R_gct_q05.toFixed(1)+', '+r.R_gct_q95.toFixed(1)+']','num'],['Abroad (M)',r=>r.A_abroad_median.toFixed(2),'num']], M.leave_one_instrument_out)}
  ${table([['Next report from',r=>esc(r.instrument)],['SD reduction (GCT)',r=>r.sd_reduction_pct.toFixed(1)+'%','num']], M.evi_gct)}</details>`, 'wide');
  lineChart(s.querySelector('#c-pop'), {label:'Population', x0:2021.5, x1:2027, y0:0, y1:42, xt:[2022,2023,2024,2025,2026,2027], yt:[0,10,20,30,40], xfmt:v=>v, yfmt:v=>v+'M', rightPad:150,
    bands:[{x:qx, lo:L.map(r=>r.R_gct_q05), hi:L.map(r=>r.R_gct_q95), fill:'var(--band)'}],
    series:[{x:qx, y:L.map(r=>r.R_gct_median), color:C1, label:'GCT residents'}, {x:qx, y:L.map(r=>r.A_abroad_median), color:C2, label:'refugees abroad'}],
    points: obs.map(e => ({x:mid(e), y:e.value/1e6, color:C3, tip:`<b>${esc(e.source)}</b><br>${(e.value/1e6).toFixed(1)}M · ${esc(e.reliability)}<br>${esc(e.url)}`})),
    tip:k=>`<b>${L[k].quarter}</b><br>GCT residents ${L[k].R_gct_median.toFixed(1)}M [${L[k].R_gct_q05.toFixed(1)}, ${L[k].R_gct_q95.toFixed(1)}]<br>abroad ${L[k].A_abroad_median.toFixed(2)}M · IDPs ${L[k].IDP_median.toFixed(2)}M`});
}

// ---------- 9. regimes ----------
if (D.regimes){
  const R = D.regimes, w = R.war_exit_profile;
  const s = section(`<h2>Regimes: wars get stickier with age</h2><p class="sub">Duration-dependent Markov model on UCDP conflict-years 1946&ndash;2024 (all conflict types). Probability that a war-intensity year is followed by another.</p><div id="c-reg"></div>
  <div data-mode="analyst scientific">${table([['Model',r=>r[0]],['Params',r=>r[1].n_params,'num'],['Held-out log-lik (2005–24)',r=>r[1].test_logp.toFixed(1),'num']], Object.entries(R.models))}<p>The duration-dependent chain beats every HMM on held-out years. Latent &ldquo;regimes&rdquo; such as institutional stress or economic deterioration are not identifiable from the accessible data and are not estimated.</p></div>
  <div data-mode="public"><p>Across hundreds of conflicts since 1946: a war in its first year has about even odds of continuing at full intensity the next year; a war in its eighth year has roughly 4 in 5.</p></div>`, 'wide');
  lineChart(s.querySelector('#c-reg'), {label:'Persistence', x0:1, x1:12, y0:0, y1:1, xt:[1,2,4,6,8,10,12], yt:[0,.25,.5,.75,1], xfmt:v=>v+'y', yfmt:v=>(v*100)+'%',
    series:[{x:w.map(r=>r.years_at_war), y:w.map(r=>r.p_stay_war), color:C1, label:'stays at war'}, {x:w.map(r=>r.years_at_war), y:w.map(r=>r.p_to_minor), color:C2, label:'to minor'}, {x:w.map(r=>r.years_at_war), y:w.map(r=>r.p_to_dormant), color:C3, label:'to dormant'}],
    tip:k=>`<b>${w[k].years_at_war} years at war</b><br>stay ${fmtP(w[k].p_stay_war)} · minor ${fmtP(w[k].p_to_minor)} · dormant ${fmtP(w[k].p_to_dormant)}`});
}

// ---------- 10. evidence & provenance ----------
{
  const E = D.evidence.filter(e => e.variable !== 'population_total_defacto' && e.variable !== 'gdp_current_usd');
  section(`<h2>Evidence and provenance</h2><p class="sub">Every contemporary observation with its source, root measurement, acquisition route and reliability class. Missing values are shown as missing.</p>
  <div class="warn">Data-quality warnings: (1) all contemporary values were <b>web-transcribed</b> from search results because primary APIs were blocked by the build environment&rsquo;s network policy; (2) Kiel aid total is a recorded gap; (3) World Bank/WPP 2025 population (39.0M) rises against every other source; (4) UCDP coverage ends 2024, so the war&rsquo;s 2025&ndash;26 status rests on news reports.</div>
  <div class="scroll">${table([['Variable',r=>esc(r.variable)],['Value',r=>r.value==null?'<i>missing</i>':Number(r.value).toLocaleString(),'num'],['Period',r=>esc(r.period_start)+' – '+esc(r.period_end)],['Source',r=>`<a href="${esc(r.url)}" style="color:inherit">${esc(r.source)}</a>`],['Root',r=>esc(r.root_source)],['Reliability',r=>esc(r.reliability)],['Acquired',r=>esc(r.acquisition)]], E)}</div>`, 'wide');
}
</script></body></html>"""


def build() -> str:
    data = gather()
    html = TEMPLATE.replace("__DATA__", json.dumps(data, default=float).replace("</", "<\\/"))
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(html)
    return str(OUT)


if __name__ == "__main__":
    print(build())
