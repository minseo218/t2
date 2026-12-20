"""지표 — 호스트마다 지금 값과 지난 흐름."""

from __future__ import annotations

import json
from html import escape

from ..gauges import GAUGES, Gauge
from . import kit
from .context import Ctx

SPANS = (("1h", "1시간", 60), ("6h", "6시간", 360), ("24h", "24시간", 1440), ("7d", "7일", 10080))
POINTS = 120
MANY = 4
"""대상이 이보다 많으면 선을 따로 안 긋고 평균과 범위로 접습니다."""

W, H, PAD_L, PAD_R, PAD_T, PAD_B = 600, 200, 44, 12, 12, 24


def render(ctx: Ctx, *, span: str = "6h", host: str | None = None,
           auto: int | None = None, here: str = "metrics") -> str:
    key, label, minutes = next((s for s in SPANS if s[0] == span), SPANS[1])
    now_min = int(ctx.now.timestamp() // 60)
    since = now_min - minutes + 1
    rows = ctx.hub.store.readings(since)
    hosts = sorted({r["host"] for r in rows})
    tools = kit.chips("범위", [(lbl, kit.link("metrics", span=k, host=host), k == key, None)
                              for k, lbl, _ in SPANS])
    if len(hosts) > 1:
        tools += kit.chips("호스트", [("전체", kit.link("metrics", span=key), not host, None)] + [
            (h, kit.link("metrics", span=key, host=h), h == host, None) for h in hosts])
    body = [f'<div class="filters">{tools}</div>']
    if not rows or (host and host not in hosts):
        body.append(kit.nothing("받은 지표 값 없음",
                                f"최근 {label} 동안 그릴 값이 없습니다. 수집 대상이 붙어 있으면 1~2분 뒤부터 쌓입니다."))
    for h in hosts:
        if host and h != host:
            continue
        mine = [r for r in rows if r["host"] == h]
        charts = [_chart(g, [r for r in mine if r["gauge"] == g.key], since, minutes, ctx)
                  for g in GAUGES.values() if any(r["gauge"] == g.key for r in mine)]
        body.append(kit.section(h, body=f'<div class="g-grid">{"".join(charts)}</div>'))
    body.append(f"<style>{CSS}</style><script>{JS}</script>")
    return kit.shell(active="metrics", title="지표", lede="", body="\n".join(body),
                     now=ctx.now, nav=ctx.nav, auto=auto, here=here)


def fmt(value: float | None, unit: str) -> str:
    if value is None:
        return "–"
    if unit == "B/s":
        for step in ("B/s", "KB/s", "MB/s", "GB/s"):
            if abs(value) < 1024 or step == "GB/s":
                return f"{value:,.1f} {step}" if step != "B/s" else f"{value:,.0f} B/s"
            value /= 1024
    if unit == "건":
        return f"{value:,.0f}건"
    text = f"{value:,.1f}" if abs(value) < 1000 else f"{value:,.0f}"
    return f"{text}{unit}" if unit in {"%", "℃"} else f"{text} {unit}".strip()


def _buckets(rows, since: int, minutes: int) -> tuple[int, dict[str, list[float | None]]]:
    step = max(1, -(-minutes // POINTS))
    count = -(-minutes // step)
    sums: dict[str, list[list[float]]] = {}
    for r in rows:
        i = (r["minute"] - since) // step
        if 0 <= i < count:
            sums.setdefault(r["target"], [[] for _ in range(count)])[i].append(r["value"])
    return step, {t: [sum(v) / len(v) if v else None for v in b] for t, b in sums.items()}


def _chart(g: Gauge, rows, since: int, minutes: int, ctx: Ctx) -> str:
    step, series = _buckets(rows, since, minutes)
    names = sorted(series, key=_natural)
    count = len(next(iter(series.values())))
    latest = {t: next((v for v in reversed(series[t]) if v is not None), None) for t in names}
    many = len(names) > MANY
    if many:
        cols = list(zip(*(series[t] for t in names)))
        avg = [sum(x for x in c if x is not None) / n if (n := sum(x is not None for x in c)) else None
               for c in cols]
        low = [min((x for x in c if x is not None), default=None) for c in cols]
        top = [max((x for x in c if x is not None), default=None) for c in cols]
        lines = [("평균", avg)]
        band = (low, top)
    else:
        lines = [(t or g.title, series[t]) for t in names]
        band = None

    values = [v for _, s in lines for v in s if v is not None]
    if band:
        values += [v for v in band[0] + band[1] if v is not None]
    lo = g.lo if g.lo is not None else min(values, default=0)
    hi = max(values, default=1)
    if g.hi is not None and hi <= g.hi:
        hi = g.hi
    if hi <= lo:
        hi = lo + 1
    pad = 0 if g.hi is not None and hi == g.hi else (hi - lo) * 0.08
    hi += pad
    if g.lo is None:
        lo -= pad

    def x(i: int) -> float:
        return PAD_L + (W - PAD_L - PAD_R) * (i / max(1, count - 1))

    def y(v: float) -> float:
        return PAD_T + (H - PAD_T - PAD_B) * (1 - (v - lo) / (hi - lo))

    def path(vals) -> str:
        out, pen = [], "M"
        for i, v in enumerate(vals):
            if v is None:
                pen = "M"
                continue
            out.append(f"{pen}{x(i):.1f},{y(v):.1f}")
            pen = "L"
        return "".join(out)

    svg = []
    for frac in (0, 0.5, 1):
        v = lo + (hi - lo) * frac
        yy = y(v)
        svg.append(f'<line class="grid" x1="{PAD_L}" x2="{W - PAD_R}" y1="{yy:.1f}" y2="{yy:.1f}"/>'
                   f'<text class="ax" x="{PAD_L - 6}" y="{yy + 4:.1f}" text-anchor="end">{escape(_short(v, g.unit))}</text>')
    start = since
    for frac, anchor in ((0, "start"), (0.5, "middle"), (1, "end")):
        minute = start + int((count - 1) * step * frac)
        svg.append(f'<text class="ax" x="{x(int((count - 1) * frac)):.1f}" y="{H - 6}" text-anchor="{anchor}">'
                   f'{escape(_clock(minute, ctx, step))}</text>')
    if band:
        lo_b, hi_b = band
        pts = [(i, a, b) for i, (a, b) in enumerate(zip(lo_b, hi_b)) if a is not None and b is not None]
        if pts:
            poly = " ".join(f"{x(i):.1f},{y(b):.1f}" for i, _, b in pts) + " " + " ".join(
                f"{x(i):.1f},{y(a):.1f}" for i, a, _ in reversed(pts))
            svg.append(f'<polygon class="band" points="{poly}"/>')
    for k, (_name, vals) in enumerate(lines):
        svg.append(f'<path class="ln s{k + 1}" d="{path(vals)}"/>')
        # 앞뒤가 비어 있는 한 점은 선이 안 생깁니다. 점으로 찍습니다.
        for i, v in enumerate(vals):
            if v is not None and (i == 0 or vals[i - 1] is None) and (i == len(vals) - 1 or vals[i + 1] is None):
                svg.append(f'<circle class="dot s{k + 1}" cx="{x(i):.1f}" cy="{y(v):.1f}" r="4"/>')
    svg.append(f'<line class="cross" x1="0" x2="0" y1="{PAD_T}" y2="{H - PAD_B}" hidden/>')

    data = {
        "x0": PAD_L, "x1": W - PAD_R, "n": count,
        "t": [_clock(start + i * step, ctx, step, full=True) for i in range(count)],
        "s": [[name, [None if v is None else fmt(v, g.unit) for v in vals]] for name, vals in lines],
    }
    if band:
        data["s"].append(["최소–최대", [f"{fmt(a, g.unit)} ~ {fmt(b, g.unit)}" if a is not None else None
                                       for a, b in zip(*band)]])

    if many:
        now_avg = next((v for v in reversed(lines[0][1]) if v is not None), None)
        worst = max(((t, v) for t, v in latest.items() if v is not None), key=lambda p: p[1], default=None)
        if g.unit == "건":  # 누적 건수는 평균이 아니라 합으로 읽습니다
            hero = fmt(sum(v for v in latest.values() if v is not None), g.unit)
            sub = f"{len(names)}개 합계 · 가장 많음 {escape(worst[0])} {escape(fmt(worst[1], g.unit))}" if worst else ""
        else:
            hero = fmt(now_avg, g.unit)
            sub = f"{len(names)}개 평균 · 가장 높음 {escape(worst[0])} {escape(fmt(worst[1], g.unit))}" if worst else ""
        legend = ('<span class="lg"><i class="s1"></i>평균</span>'
                  '<span class="lg"><i class="band-key"></i>최소–최대</span>')
    elif len(names) == 1:
        hero, sub, legend = fmt(latest[names[0]], g.unit), "지금", ""
    else:
        hero, sub = "", ""
        legend = "".join(f'<span class="lg"><i class="s{k + 1}"></i>{escape(t)} '
                         f'<b>{escape(fmt(latest[t], g.unit))}</b></span>' for k, t in enumerate(names))

    table = kit.as_table(
        ["대상", "지금", "최소", "평균", "최대"],
        [[escape(t or "-"), escape(fmt(latest[t], g.unit)), *[escape(fmt(f(vs), g.unit)) for f in (
            lambda s: min(s, default=None), lambda s: sum(s) / len(s) if s else None,
            lambda s: max(s, default=None))]]
         for t in names for vs in [[v for v in series[t] if v is not None]]],
        summary="값 표로 보기",
    )
    head = (f'<div class="g-head"><h3>{escape(g.title)}</h3>'
            f'<div class="g-now">{escape(hero)}<span>{sub if many else escape(sub)}</span></div></div>')
    return (f'<div class="panel g-card">{head}'
            f'<div class="g-plot"><svg viewBox="0 0 {W} {H}" role="img" aria-label="{escape(g.title)}"'
            f" data-g='{escape(json.dumps(data, ensure_ascii=False))}'>{''.join(svg)}</svg>"
            f'<div class="g-tip" hidden></div></div>'
            f'<div class="g-legend">{legend}</div>{table}</div>')


def _natural(name: str):
    import re
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", name)]


def _short(v: float, unit: str) -> str:
    if unit == "B/s":
        for step in ("", "K", "M", "G"):
            if abs(v) < 1024 or step == "G":
                return f"{v:.0f}{step}"
            v /= 1024
    return f"{v:.0f}" if abs(v) >= 10 or v == 0 else f"{v:.1f}"


def _clock(minute: int, ctx: Ctx, step: int, full: bool = False) -> str:
    from datetime import datetime
    when = datetime.fromtimestamp(minute * 60, tz=ctx.now.tzinfo)
    if full or step >= 60:
        return when.strftime("%m-%d %H:%M")
    return when.strftime("%H:%M")


CSS = """
.g-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 420px), 1fr)); gap: 1rem; }
.g-card { padding: 1rem 1.1rem; }
.g-head { display: flex; justify-content: space-between; align-items: baseline; gap: .75rem; }
.g-head h3 { margin: 0; font-size: .95rem; font-weight: 600; }
.g-now { font-size: 1.35rem; font-weight: 650; font-variant-numeric: tabular-nums; text-align: right; }
.g-now span { display: block; font-size: .75rem; font-weight: 400; color: var(--muted); }
.g-plot { position: relative; margin-top: .5rem; }
.g-plot svg { width: 100%; height: auto; display: block; overflow: visible; }
.g-plot .grid { stroke: var(--hairline); stroke-width: 1; }
.g-plot .ax { fill: var(--faint); font-size: 11px; font-variant-numeric: tabular-nums; }
.g-plot .ln { fill: none; stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
.g-plot .band { fill: var(--s1); opacity: .18; }
.g-plot .cross { stroke: var(--axis); stroke-width: 1; }
.g-tip { position: absolute; top: 0; pointer-events: none; background: var(--surface); color: var(--text);
  border: 1px solid var(--hairline); border-radius: 8px; padding: .35rem .5rem; font-size: .75rem;
  box-shadow: var(--shadow); white-space: nowrap; font-variant-numeric: tabular-nums; }
.g-tip b { font-weight: 600; } .g-tip .k { color: var(--muted); }
.g-legend { display: flex; flex-wrap: wrap; gap: .25rem 1rem; margin: .4rem 0 .2rem; font-size: .8rem; color: var(--muted); }
.g-legend b { color: var(--text); font-weight: 600; }
.g-legend i { display: inline-block; width: 12px; height: 3px; border-radius: 2px; vertical-align: middle; margin-right: .35rem; }
.g-legend i.s1 { background: var(--s1); } .g-legend i.s2 { background: var(--s2); }
.g-legend i.s3 { background: var(--s3); } .g-legend i.s4 { background: var(--s4); }
.g-legend i.band-key { background: var(--s1); opacity: .25; height: 10px; }
.dot.s1 { fill: var(--s1); } .dot.s2 { fill: var(--s2); } .dot.s3 { fill: var(--s3); } .dot.s4 { fill: var(--s4); }
.ln.s1 { stroke: var(--s1); } .ln.s2 { stroke: var(--s2); } .ln.s3 { stroke: var(--s3); } .ln.s4 { stroke: var(--s4); }
:root { --s1: #257de0; --s2: #f47230; --s3: #00b894; --s4: #f2a600; }
@media (prefers-color-scheme: dark) { :root { --s1: #338ced; --s2: #e76624; --s3: #00a888; --s4: #d28e05; } }
"""

JS = """
if (!window.__t2g) { window.__t2g = 1;
  const hide = (svg) => { const tip = svg.parentNode.querySelector('.g-tip'); const c = svg.querySelector('.cross');
    if (tip) tip.hidden = true; if (c) c.setAttribute('hidden', ''); };
  document.addEventListener('pointermove', (ev) => {
    document.querySelectorAll('.g-plot svg[data-shown]').forEach((s) => { if (!s.contains(ev.target)) { s.removeAttribute('data-shown'); hide(s); } });
    const svg = ev.target.closest && ev.target.closest('.g-plot svg'); if (!svg) return;
    const d = JSON.parse(svg.dataset.g); const box = svg.getBoundingClientRect();
    const vx = (ev.clientX - box.left) / box.width * svg.viewBox.baseVal.width;
    const i = Math.max(0, Math.min(d.n - 1, Math.round((vx - d.x0) / (d.x1 - d.x0) * (d.n - 1))));
    const cx = d.x0 + (d.x1 - d.x0) * (i / Math.max(1, d.n - 1));
    const c = svg.querySelector('.cross'); c.setAttribute('x1', cx); c.setAttribute('x2', cx); c.removeAttribute('hidden');
    const tip = svg.parentNode.querySelector('.g-tip');
    const esc = (t) => String(t).replace(/[&<>"]/g, (m) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[m]));
    tip.innerHTML = '<div class="k">' + esc(d.t[i]) + '</div>' + d.s.map(([n, v]) => '<div>' + esc(n) + ' <b>' + esc(v[i] ?? '–') + '</b></div>').join('');
    tip.hidden = false; svg.setAttribute('data-shown', '');
    const px = cx / svg.viewBox.baseVal.width * box.width;
    tip.style.left = Math.min(Math.max(0, px + 12), box.width - tip.offsetWidth) + 'px';
  });
}
"""
