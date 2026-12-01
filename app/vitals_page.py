# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (C) 2026 Consecrated Tech
"""The Health page's "Resource use" part: a plain-words line for each reading, and
small charts of the last day, week or month (vitals.py takes the readings).

Everything is drawn here on the device, with no chart library and nothing fetched
from outside. Hovering or tapping a chart shows the value at that moment; the same
numbers are in the day-by-day table under the charts.
"""

import html
import json
import time

from . import vitals

# name: (how far back, one point per, labels along the bottom as (where, text))
VIEWS = {
    "day": (86400, 300, ((0, "24 h ago"), (0.5, "12 h ago"), (1, "Now"))),
    "week": (7 * 86400, 3600, ((0, "7 days ago"), (4 / 7, "3 days ago"), (1, "Now"))),
    "month": (30 * 86400, 4 * 3600, ((0, "30 days ago"), (0.5, "15 days ago"), (1, "Now"))),
}
_HEADINGS = {"day": "Over the last day", "week": "Over the last week", "month": "Over the last month"}
_CAPTIONS = {
    "day": "Every reading from the last 24 hours.",
    "week": "Each point is an hour: the average, or the hottest for temperature.",
    "month": "Each point is 4 hours: the average, or the hottest for temperature.",
}
_LABELS = {"good": "Good", "watch": "Watch", "check": "Check"}


def _e(text) -> str:
    return html.escape(str(text))


def _series(readings, key, start, step, highest=False):
    """[(when, value)], one point per `step` seconds: the average, or the highest."""
    buckets = {}
    for r in readings:
        v = vitals._num(r, key)
        if v is None or r["t"] < start:
            continue
        buckets.setdefault(int((r["t"] - start) // step), []).append((r["t"], v))
    pts = []
    for i in sorted(buckets):
        rows = buckets[i]
        vals = [v for _, v in rows]
        pts.append((sum(t for t, _ in rows) / len(rows),
                    max(vals) if highest else sum(vals) / len(vals)))
    return pts


def _nice(x: float) -> float:
    """The next round number at or above x, so the top of a chart sits a little above
    the highest reading: 1500 for 1125."""
    if x <= 0:
        return 1.0
    p = 10 ** len(str(int(x))) / 10
    for m in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if m * p >= x:
            return m * p
    return 10 * p


def _mb_axis(top: float):
    """A chart top just above `top` MB that reads as a round number, and the middle
    line in the same unit: 400 MB and 200 MB, or 4 GB and 2 GB."""
    if top <= 800:
        hi = _nice(top)
        return hi, ((0, "0"), (hi / 2, vitals.size(hi / 2)), (hi, vitals.size(hi)))
    g = _nice(top / 1024)
    return g * 1024, ((0, "0"), (g * 512, f"{g / 2:g}{vitals.NBSP}GB"), (g * 1024, f"{g:g}{vitals.NBSP}GB"))


def _chart(title, now_text, pts, view, now, lo, hi, ticks, fmt, about, ref=None):
    length, step, xlabels = VIEWS[view]
    start = now - length
    head = (f'<div class="vhead"><span class="vtitle">{_e(title)}</span>'
            f'<span class="vnow">{_e(now_text)}</span></div>')
    if not pts:
        return (f'<div class="vchart">{head}<p class="vempty">No readings in this stretch yet.</p></div>')

    def X(t):
        return max(0.0, min(1000.0, (t - start) / length * 1000))

    def Y(v):
        return max(0.0, min(100.0, 100 - (v - lo) / (hi - lo) * 100))

    # A gap in the readings (switched off, or the app restarting) stays a gap: a line
    # is never drawn across time nobody measured.
    segs, seg, prev = [], [], None
    for t, v in pts:
        if prev is not None and t - prev > 2.5 * max(step, vitals.INTERVAL):
            segs.append(seg)
            seg = []
        seg.append((X(t), Y(v)))
        prev = t
    segs.append(seg)
    line = " ".join("M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in (s if len(s) > 1 else s * 2))
                    for s in segs)
    area = " ".join(f"M{s[0][0]:.1f},100 L" + " L".join(f"{x:.1f},{y:.1f}" for x, y in s)
                    + f" L{s[-1][0]:.1f},100 Z" for s in segs if len(s) > 1)
    grid = "".join(f'<line class="grid" x1="0" x2="1000" y1="{Y(v):.1f}" y2="{Y(v):.1f}" '
                   f'vector-effect="non-scaling-stroke"/>' for v, _ in ticks)
    if ref is not None:
        grid += (f'<line class="ref" x1="0" x2="1000" y1="{Y(ref):.1f}" y2="{Y(ref):.1f}" '
                 f'vector-effect="non-scaling-stroke"/>')
    ys = "".join(f'<span style="top:{Y(v):.1f}%">{_e(label)}</span>' for v, label in ticks)
    xs = "".join(f'<span class="{"s" if f == 0 else "e" if f == 1 else ""}" style="left:{f * 100:.1f}%">'
                 f'{_e(label)}</span>' for f, label in xlabels)
    data = {"x": [round(X(t)) for t, _ in pts], "l": [fmt(v) for _, v in pts],
            "t": [int(t) for t, _ in pts], "o": time.localtime(now).tm_gmtoff}
    lx, ly = segs[-1][-1]
    vals = [v for _, v in pts]
    label = f"{title}, {_HEADINGS[view].lower()}: highest {fmt(max(vals))}, lowest {fmt(min(vals))}."
    return (f'<div class="vchart">{head}<div class="vbody"><div class="vy" aria-hidden="true">{ys}</div>'
            f'<div class="vplot" tabindex="0" role="img" aria-label="{_e(label)}" '
            f'data-p="{_e(json.dumps(data, separators=(",", ":")))}">'
            f'<svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true">{grid}'
            f'<path class="area" d="{area}"/><path class="line" d="{line}" '
            f'vector-effect="non-scaling-stroke"/></svg>'
            f'<i class="vdot" style="left:{lx / 10:.1f}%;top:{ly:.1f}%"></i></div></div>'
            f'<div class="vx" aria-hidden="true">{xs}</div>'
            + (f'<p class="vabout">{_e(about)}</p>' if about else "") + "</div>")


def _pct(v):
    return f"{v:.0f}%"


def _deg(v):
    return f"{v:.0f}{vitals.NBSP}°C"


def _charts(readings, live, view, now, pi):
    length, step, _ = VIEWS[view]
    start = now - length
    newest = readings[-1] if readings else {}
    fresh = newest if newest and now - newest["t"] < 900 else {}
    out = []

    cpu = vitals._num(fresh, "cpu")
    cpu = vitals._num(live, "cpu") if cpu is None else cpu
    out.append(_chart("CPU use", f"{cpu:.0f}% now" if cpu is not None else "",
                      _series(readings, "cpu", start, step), view, now, 0, 100,
                      ((0, "0%"), (50, "50%"), (100, "100%")), _pct, ""))

    total = vitals._num(live, "mt") or max([vitals._num(r, "mt") or 0 for r in readings] or [0])
    if total:
        used = vitals._num(live, "mu")
        out.append(_chart("Memory in use", f"{vitals.size(used)} of {vitals.size(total)}" if used else "",
                          _series(readings, "mu", start, step), view, now, 0, total,
                          ((0, "0"), (total / 2, vitals.size(total / 2)), (total, vitals.size(total))),
                          vitals.size, "The top of the chart is all of this device's memory."))

    tv_pts = _series(readings, "tv", start, step)
    tv_now = vitals._num(live, "tv")
    if tv_pts or tv_now:
        hi, ticks = _mb_axis(max([v for _, v in tv_pts] + [tv_now or 0]) * 1.25)
        out.append(_chart("TV browser", f"{vitals.size(tv_now)} now" if tv_now else "",
                          tv_pts, view, now, 0, hi, ticks, vitals.size,
                          "Memory the browser showing your content holds. A restart starts it over."))

    temps = _series(readings, "c", start, step, highest=True)
    c = vitals._num(live, "c")
    if temps or c is not None:
        top = 90 if pi else 100
        limit = 80 if pi else 90
        out.append(_chart("Temperature", f"{_deg(c)} now" if c is not None else "", temps, view, now,
                          20, top, ((20, _deg(20)), (50, _deg(50)), (limit, _deg(limit))), _deg,
                          f"The red line is {_deg(limit)}, where it slows itself down to cool off.",
                          ref=limit))

    disk = vitals._num(live, "d")
    out.append(_chart("Storage used", f"{disk:.0f}%" if disk is not None else "",
                      _series(readings, "d", start, step), view, now, 0, 100,
                      ((0, "0%"), (50, "50%"), (100, "100%")), _pct, ""))
    return "".join(out)


def _days_table(readings, now, pi):
    """The same readings, a row per day: the table version of the charts."""
    days = {}
    for r in readings:
        days.setdefault(time.strftime("%Y-%m-%d", time.localtime(r["t"])), []).append(r)
    if not days:
        return ""
    trouble = {}
    for t, kind in vitals.warnings_seen(readings):
        trouble.setdefault(time.strftime("%Y-%m-%d", time.localtime(t)), set()).add(kind)
    flags = pi and any(vitals._num(r, "th") is not None for r in readings)

    def col(rows, key, how, fmt):
        vals = [vitals._num(r, key) for r in rows if vitals._num(r, key) is not None]
        if not vals:
            return "&ndash;"
        return _e(fmt(sum(vals) / len(vals) if how == "avg" else max(vals)))

    body = ""
    for day in sorted(days, reverse=True)[:30]:
        rows = days[day]
        lt = time.localtime(rows[0]["t"])
        label = time.strftime("%a %b", lt) + vitals.NBSP + str(lt.tm_mday)   # on a narrow phone: Mon / Nov 30
        cells = [col(rows, "cpu", "avg", _pct), col(rows, "mu", "max", vitals.size),
                 col(rows, "tv", "max", vitals.size), col(rows, "c", "max", _deg)]
        if flags:
            kinds = trouble.get(day, set())
            cells.append("Dipped" if "power" in kinds else "Slowed" if "heat" in kinds else "Fine")
        body += f"<tr><td>{_e(label)}</td>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>"
    head = ("<tr><th>Day</th><th>CPU, average</th><th>Memory, most</th><th>TV browser, most</th>"
            "<th>Hottest</th>" + ("<th>Power</th>" if flags else "") + "</tr>")
    return (f'<details class="vdays"><summary>Day by day</summary><div class="vdaywrap">'
            f"<table>{head}{body}</table></div></details>")


def cards(view: str = "day", now=None) -> str:
    """The two Resource use cards for the Health page."""
    view = view if view in VIEWS else "day"
    now = time.time() if now is None else now
    pi = vitals.is_pi()
    readings = vitals.history(now=now)
    live = vitals.live(now)
    rows = vitals.verdicts(live, readings, now, pi)

    checks = [r["what"] for r in rows if r["level"] == "check"]
    watches = [r["what"] for r in rows if r["level"] == "watch"]
    if checks:
        lead = ("check", f"Needs a look: {', '.join(checks)}."
                + (f" Keep an eye on: {', '.join(watches)}." if watches else ""))
    elif watches:
        lead = ("watch", f"Mostly good. Keep an eye on: {', '.join(watches)}.")
    else:
        lead = ("good", "All good.")
    items = "".join(
        f'<div class="hrow"><span class="hk">{_e(r["what"])}</span><span class="hv">'
        f'<span class="vst {r["level"]}"><i></i>{_LABELS[r["level"]]}</span> {_e(r["text"])}</span></div>'
        for r in rows)
    status = (f'<div class="card"><h2>Resource use</h2>'
              f'<p class="hint">How hard this device is working. It checks every 5 minutes and keeps '
              f'a month of readings. Nothing leaves this device.</p>'
              f'<p class="vlead"><span class="vst {lead[0]}"><i></i>{_e(lead[1])}</span></p>'
              f'<div class="vlist">{items}</div></div>')

    picker = "".join(f'<a href="/health?view={v}#vcharts"{" class=on" if v == view else ""}>{v.capitalize()}</a>'
                     for v in VIEWS)
    if readings:
        body = (_charts(readings, live, view, now, pi) + _days_table(readings, now, pi)
                + f"<script>{CHART_JS}</script>")
    else:
        body = ('<p class="vempty">The first reading is taken 5 minutes after the app starts, '
                'and the charts fill in from there.</p>')
    over = (f'<div class="vrange" role="group" aria-label="How far back">{picker}</div>'
            f'<div class="card" id="vcharts"><h2>{_HEADINGS[view]}</h2>'
            f'<p class="hint">{_CAPTIONS[view]}</p>{body}</div>')
    return status + over


CSS = """
  /* resource use: plain-words rows, how-far-back picker, small charts */
  :root{--chart:#2F7FE0}
  :root[data-theme="dark"]{--chart:#4A97E8}
  @media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--chart:#4A97E8}}
  .vlead{margin:0 0 6px}
  .vlist .hk{width:110px}
  .vst{display:inline-flex;align-items:center;gap:6px;font-weight:600;white-space:nowrap;margin-right:4px}
  .vst i{flex:none;width:9px;height:9px;border-radius:50%;box-sizing:border-box}
  .vst.good i{background:var(--ok)}
  .vst.watch i{border:2px solid var(--muted)}
  .vst.check i{background:var(--danger)}
  .vst.check{color:var(--danger)}
  .vlead .vst{white-space:normal;align-items:flex-start}
  .vlead .vst i{margin-top:.42em}
  .vrange{display:flex;gap:2px;background:var(--surface);border:1px solid var(--line);
    border-radius:var(--r-pill);padding:3px;margin:0 0 10px;width:max-content}
  .vrange a{font-size:.8rem;font-weight:600;color:var(--muted);padding:6px 14px;
    border-radius:var(--r-pill);text-decoration:none}
  .vrange a:hover{color:var(--ink);text-decoration:none}
  .vrange a.on{background:var(--ink);color:var(--solid-fg)}
  .vchart{margin:16px 0 0}
  .vhead{display:flex;justify-content:space-between;align-items:baseline;gap:12px;margin:0 0 8px}
  .vtitle{font-weight:600}
  .vnow{color:var(--muted);font-size:.9rem;white-space:nowrap}
  .vbody{display:flex;gap:8px}
  .vy{position:relative;flex:none;width:52px;height:88px;font-size:.72rem;color:var(--muted)}
  .vy span{position:absolute;right:0;transform:translateY(-50%);white-space:nowrap}
  .vplot{position:relative;flex:1;min-width:0;height:88px;outline:none;touch-action:pan-y}
  .vplot:focus-visible{box-shadow:0 0 0 2px var(--accent);border-radius:4px}
  .vplot svg{position:absolute;inset:0;width:100%;height:100%;overflow:visible}
  .vplot .grid{stroke:var(--line);stroke-width:1}
  .vplot .ref{stroke:var(--danger);stroke-width:1;opacity:.55}
  .vplot .line{fill:none;stroke:var(--chart);stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
  .vplot .area{fill:var(--chart);opacity:.1}
  .vdot{position:absolute;width:8px;height:8px;margin:-4px 0 0 -4px;border-radius:50%;
    background:var(--chart);box-shadow:0 0 0 2px var(--surface);pointer-events:none}
  .vcross{position:absolute;top:0;bottom:0;width:1px;background:var(--muted);pointer-events:none}
  .vtip{position:absolute;top:-8px;transform:translate(8px,-100%);background:var(--ink);color:var(--solid-fg);
    padding:5px 9px;border-radius:8px;font-size:.75rem;line-height:1.3;white-space:nowrap;
    pointer-events:none;z-index:2}
  .vtip b{display:block;font-size:.9rem}
  .vtip.flip{transform:translate(calc(-100% - 8px),-100%)}
  .vcross[hidden],.vtip[hidden]{display:none}
  .vx{position:relative;height:1.3em;margin:5px 0 0 60px;font-size:.72rem;color:var(--muted)}
  .vx span{position:absolute;top:0;transform:translateX(-50%);white-space:nowrap}
  .vx span.s{transform:none}
  .vx span.e{transform:translateX(-100%)}
  .vabout{color:var(--muted);font-size:.8rem;margin:4px 0 0 60px}
  .vempty{color:var(--muted);font-size:.9rem;margin:8px 0 0}
  .vdays{margin:18px 0 0}
  .vdays summary{cursor:pointer;color:var(--accent-text);font-weight:600;font-size:.9rem}
  .vdaywrap{overflow-x:auto}
  .vdays table{width:100%;border-collapse:collapse;font-size:.8rem;margin-top:8px}
  .vdays th,.vdays td{text-align:right;padding:6px 5px;border-top:1px solid var(--line);white-space:nowrap}
  .vdays th:first-child,.vdays td:first-child{text-align:left}
  .vdays th{color:var(--muted);font-weight:600;white-space:normal;vertical-align:bottom}
  @media (max-width:560px){
    .vlist .hrow{display:block}
    .vlist .hk{display:block;width:auto;margin:0 0 2px}
    .vdays table{font-size:.74rem}
    .vdays th,.vdays td{padding:6px 3px}
    .vdays td:first-child{white-space:normal}
  }
"""

# Hover, tap or arrow keys on a chart show the value at that moment. Names and values
# are set as text, never as markup.
CHART_JS = r"""
(function(){
  var D=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'];
  function two(n){return (n<10?'0':'')+n}
  function at(t,o){var d=new Date((t+o)*1000);
    return D[d.getUTCDay()]+' '+two(d.getUTCHours())+':'+two(d.getUTCMinutes())}
  var plots=document.querySelectorAll('.vplot[data-p]');
  for(var i=0;i<plots.length;i++)(function(el){
    var p;try{p=JSON.parse(el.getAttribute('data-p'))}catch(e){return}
    if(!p||!p.x||!p.x.length)return;
    var cross=document.createElement('div'),tip=document.createElement('div'),
        b=document.createElement('b'),s=document.createElement('span');
    cross.className='vcross';tip.className='vtip';cross.hidden=tip.hidden=true;
    tip.appendChild(b);tip.appendChild(s);el.appendChild(cross);el.appendChild(tip);
    var cur=p.x.length-1;
    function show(k){cur=k;var left=p.x[k]/10;
      cross.style.left=left+'%';tip.style.left=left+'%';
      tip.className='vtip'+(left>55?' flip':'');
      b.textContent=p.l[k];s.textContent=at(p.t[k],p.o);
      cross.hidden=tip.hidden=false}
    function hide(){cross.hidden=tip.hidden=true}
    function near(x){var r=el.getBoundingClientRect(),f=(x-r.left)/r.width*1000,best=0,bd=1e9;
      for(var k=0;k<p.x.length;k++){var d=Math.abs(p.x[k]-f);if(d<bd){bd=d;best=k}}return best}
    el.addEventListener('pointermove',function(e){show(near(e.clientX))});
    el.addEventListener('pointerdown',function(e){show(near(e.clientX))});
    el.addEventListener('pointerleave',hide);
    el.addEventListener('focus',function(){show(cur)});
    el.addEventListener('blur',hide);
    el.addEventListener('keydown',function(e){
      var k=e.keyCode,n=p.x.length-1,to=k===37?cur-1:k===39?cur+1:k===36?0:k===35?n:-2;
      if(to===-2)return;e.preventDefault();show(Math.max(0,Math.min(n,to)))});
  })(plots[i]);
})();
"""
