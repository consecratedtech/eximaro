# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (C) 2026 Consecrated Tech
"""How hard this device is working, kept for a month so a slow change shows up.

Every five minutes it writes down CPU use, memory, how much of that the TV's browser
holds, temperature, the Pi's own power and heat warnings, and storage. Signs run for
weeks with nobody looking at them, so a browser that grows a little every day, a Pi
that runs hot in summer or a weak power adapter only shows over time. The Health page
draws it and says in plain words what it means.

It only reads numbers Linux already keeps. It never restarts, reboots or changes
anything, and nothing it records leaves the device. A reading that can't be taken is
left out, and nothing in here can take the app or the screen down with it.
"""

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import config

DIR = config.DATA / "vitals"
INTERVAL = 300            # a reading every five minutes
FLUSH_EVERY = 3           # written three at a time: a few short lines every 15 minutes, easy on an SD card
KEEP_DAYS = 31            # a month, plus the day in progress
SANE_CLOCK = 1735689600   # 2025-01-01. A clock before this hasn't been set yet, so nothing is recorded.

PROC = Path("/proc")
SYS = Path("/sys")

# The Pi firmware's warning flags (vcgencmd get_throttled). The low bits mean "right now",
# the high bits "at some point since it started".
POWER_FLAGS = 0x1 | 0x10000                                  # the power supply dipped too low
HEAT_FLAGS = 0x2 | 0x4 | 0x8 | 0x20000 | 0x40000 | 0x80000   # it slowed itself down

LEVELS = {"good": 0, "watch": 1, "check": 2}

NBSP = "\u00a0"            # keeps a number and its unit together when a line wraps


# --- reading the numbers ----------------------------------------------------------

def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _safe(fn, *args):
    """A reader that fails for any reason gives nothing, never an error."""
    try:
        return fn(*args)
    except Exception:          # noqa: BLE001 - a reading must never break the app
        return None


def cpu_times():
    """(busy, total) CPU time since boot, in the kernel's ticks."""
    parts = _read(PROC / "stat").split("\n", 1)[0].split()
    if not parts or parts[0] != "cpu":
        return None
    nums = [int(x) for x in parts[1:9]]   # user nice system idle iowait irq softirq steal
    total = sum(nums)
    return total - nums[3] - nums[4], total


def cpu_percent(before, after):
    """How busy the CPU was between two cpu_times() readings, 0-100."""
    if not before or not after:
        return None
    busy, total = after[0] - before[0], after[1] - before[1]
    if total <= 0:
        return None
    return round(max(0.0, min(100.0, 100.0 * busy / total)), 1)


def boot_id():
    """A name for this start-up that changes only when the device restarts. (Not the
    start time: a Pi has no clock battery, so that moves when the clock is set.)"""
    return _read(PROC / "sys" / "kernel" / "random" / "boot_id").strip()[:8] or None


def uptime():
    return int(float(_read(PROC / "uptime").split()[0]))


def memory():
    """(MB in use, MB in all, MB of swap in use). "In use" is what can't be handed
    back: the file cache Linux keeps in spare memory doesn't count."""
    info = {}
    for line in _read(PROC / "meminfo").splitlines():
        key, _, rest = line.partition(":")
        val = rest.split()
        if val:
            info[key] = int(val[0])          # kB
    total = info["MemTotal"]
    avail = info.get("MemAvailable")
    if avail is None:                        # very old kernels
        avail = info.get("MemFree", 0) + info.get("Buffers", 0) + info.get("Cached", 0)
    swap = max(0, info.get("SwapTotal", 0) - info.get("SwapFree", 0))
    return round((total - avail) / 1024), round(total / 1024), round(swap / 1024)


# The zone that reads the CPU itself, by the names Pis and PCs give it.
_CPU_ZONES = ("cpu-thermal", "cpu_thermal", "x86_pkg_temp", "coretemp", "soc-thermal", "soc_thermal")


def temperature():
    """The CPU's temperature in °C, or None where there's no sensor (most VMs)."""
    readings = []
    for zone in sorted((SYS / "class" / "thermal").glob("thermal_zone*")):
        try:
            kind = _read(zone / "type").strip()
            c = int(_read(zone / "temp").strip()) / 1000.0
        except (OSError, ValueError):
            continue
        if 0 < c < 125:
            readings.append((kind, c))
    for kind, c in readings:
        if kind in _CPU_ZONES:
            return round(c, 1)
    return round(readings[0][1], 1) if readings else None


def throttled():
    """The Pi firmware's power and heat flags, or None on anything that isn't a Pi."""
    exe = shutil.which("vcgencmd")
    if not exe:
        return None
    out = subprocess.run([exe, "get_throttled"], capture_output=True, text=True, timeout=5).stdout
    if "=" not in out:
        return None
    return int(out.strip().split("=", 1)[1], 16)


# What the kiosk's Chromium is called in /proc (the kernel cuts names at 15 letters).
_BROWSERS = ("chromium", "chrome", "chromium-browse")


def _kiosk_pids():
    """The TV's browser: the Chromium this app's user runs with --kiosk, and every
    process it started (its renderers, graphics and helpers).

    Found by its processes, not by its systemd unit. The kiosk's login session moves
    them out of the unit, and a Pi's kernel keeps no per-unit memory count anyway
    (it starts with cgroup_disable=memory). Both found on a real Pi 4."""
    me = os.getuid() if hasattr(os, "getuid") else None
    children, mains = {}, []
    for d in PROC.iterdir():
        if not d.name.isdigit():
            continue
        try:
            if me is not None and d.stat().st_uid != me:
                continue
            stat = _read(d / "stat")
            name = stat[stat.index("(") + 1:stat.rindex(")")]
            ppid = int(stat[stat.rindex(")") + 2:].split()[1])
            children.setdefault(ppid, []).append(int(d.name))
            if name in _BROWSERS:
                # Chromium rewrites its own command line as one string with spaces.
                args = (d / "cmdline").read_bytes().replace(b"\0", b" ").split()
                if b"--kiosk" in args and not any(a.startswith(b"--type=") for a in args):
                    mains.append(int(d.name))
        except (OSError, ValueError, IndexError):
            continue        # gone since the list was made
    found, todo = [], list(mains)
    while todo:
        pid = todo.pop()
        if pid not in found:
            found.append(pid)
            todo.extend(children.get(pid, ()))
    return found


def browser_memory():
    """MB the TV's browser holds that can't simply be dropped: its own memory plus the
    shared buffers it draws the screen with, each process counted for its fair share
    of what it shares. Program files and file cache don't count."""
    kb, seen = 0, False
    for pid in _kiosk_pids():
        try:
            text = _read(PROC / str(pid) / "smaps_rollup")
        except OSError:
            continue        # a renderer that closed just now
        for line in text.splitlines():
            if line.startswith(("Pss_Anon:", "Pss_Shmem:")):
                kb += int(line.split()[1])
                seen = True
    return round(kb / 1024) if seen else None


def app_memory():
    """MB this app itself holds."""
    for line in _read(PROC / "self" / "status").splitlines():
        if line.startswith("VmRSS:"):
            return round(int(line.split()[1]) / 1024)
    return None


def storage():
    """(% used, GB free) where the app keeps its content, counted the way df does."""
    u = shutil.disk_usage(config.DATA)
    return round(100.0 * u.used / (u.used + u.free), 1), round(u.free / 1e9, 1)


_pi = None


def is_pi() -> bool:
    global _pi
    if _pi is None:
        _pi = "Raspberry Pi" in (_safe(_read, PROC / "device-tree" / "model") or "")
    return _pi


def reading(prev_cpu=None, now=None):
    """One set of readings and the CPU counters it was taken against. Anything that
    can't be read is simply left out."""
    now = time.time() if now is None else now
    cpu_now = _safe(cpu_times)
    used, total, swap = _safe(memory) or (None, None, None)
    disk = (_safe(storage) or (None, None))[0]
    r = {"t": int(now), "b": _safe(boot_id), "cpu": cpu_percent(prev_cpu, cpu_now),
         "mu": used, "mt": total, "sw": swap, "tv": _safe(browser_memory),
         "ap": _safe(app_memory), "c": _safe(temperature), "th": _safe(throttled), "d": disk}
    return {k: v for k, v in r.items() if v is not None}, cpu_now


# --- recording ---------------------------------------------------------------------

class _Recorder:
    def __init__(self):
        self.lock = threading.Lock()
        self.pending = []        # readings not written out yet
        self.last_cpu = None     # CPU counters at the last reading
        self.thread = None
        self.stopping = threading.Event()


_rec = _Recorder()


def _day(t: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(t))


def record_once(now=None):
    """Take a reading and keep it. They're written out FLUSH_EVERY at a time."""
    now = time.time() if now is None else now
    if now < SANE_CLOCK:
        return None
    with _rec.lock:
        prev = _rec.last_cpu
    r, cpu_now = reading(prev, now)
    with _rec.lock:
        _rec.last_cpu = cpu_now
        _rec.pending.append(r)
        due = len(_rec.pending) >= FLUSH_EVERY
    if due:
        flush(now)
    return r


def flush(now=None) -> None:
    """Write out what's waiting: one short line per reading, one file per day."""
    with _rec.lock:
        batch, _rec.pending = _rec.pending, []
    if not batch:
        return
    try:
        DIR.mkdir(parents=True, exist_ok=True)
        days = {}
        for r in batch:
            days.setdefault(_day(r["t"]), []).append(r)
        for day, rows in days.items():
            with open(DIR / f"{day}.jsonl", "a", encoding="utf-8") as f:
                f.write("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows))
        _prune(time.time() if now is None else now)
    except OSError:
        pass   # a full or read-only disk: these readings are lost, nothing else is affected


def _prune(now: float) -> None:
    oldest = _day(now - KEEP_DAYS * 86400)
    for p in DIR.glob("????-??-??.jsonl"):
        if p.stem < oldest:
            try:
                p.unlink()
            except OSError:
                pass


def _run(stopping) -> None:
    with _rec.lock:
        _rec.last_cpu = _safe(cpu_times)
    while not stopping.wait(INTERVAL):
        _safe(record_once)


def start() -> None:
    """Start taking readings in the background (the app calls this as it starts)."""
    with _rec.lock:
        if _rec.thread and _rec.thread.is_alive() and not _rec.stopping.is_set():
            return
        _rec.stopping = threading.Event()
        _rec.thread = threading.Thread(target=_run, args=(_rec.stopping,), name="vitals", daemon=True)
        _rec.thread.start()


def stop() -> None:
    """Stop and write out what's waiting (the app calls this as it shuts down)."""
    _rec.stopping.set()
    flush()


def history(days: float = KEEP_DAYS, now=None) -> list:
    """Readings from the last `days` days, oldest first, including any not written yet."""
    now = time.time() if now is None else now
    since = now - days * 86400
    first = _day(since)
    out = []
    for p in sorted(DIR.glob("????-??-??.jsonl")):
        if p.stem < first:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue    # a line cut short by a power cut
            if isinstance(r, dict) and isinstance(r.get("t"), (int, float)) and since <= r["t"] <= now:
                out.append(r)
    with _rec.lock:
        out.extend(r for r in _rec.pending if since <= r["t"] <= now)
    out.sort(key=lambda r: r["t"])
    return out


def live(now=None) -> dict:
    """Right now, read on the spot for the Health page. CPU is since the last reading."""
    with _rec.lock:
        prev = _rec.last_cpu
    r, _ = reading(prev, now)
    free = (_safe(storage) or (None, None))[1]
    if free is not None:
        r["df"] = free
    up = _safe(uptime)
    if up is not None:
        r["up"] = up
    return r


# --- what it means -----------------------------------------------------------------

def _num(r, key):
    v = r.get(key)
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def size(mb: float) -> str:
    """980 MB, 1.7 GB."""
    if mb < 1000:
        return f"{mb:.0f}{NBSP}MB"
    return f"{mb / 1024:.1f}{NBSP}GB"


def when(t: float, now=None) -> str:
    """Tue 10:15 this week, Nov 3 before that. The device's own clock and time zone,
    like the activity list below it."""
    now = time.time() if now is None else now
    lt = time.localtime(t)
    if now - t < 6 * 86400:
        return time.strftime("%a", lt) + NBSP + time.strftime("%H:%M", lt)
    return time.strftime("%b", lt) + NBSP + str(lt.tm_mday)


def span(days: float) -> str:
    if days < 2:
        return "about a day"
    if days < 14:
        return f"about {days:.0f}{NBSP}days"
    if days < 60:
        return f"about {days / 7:.0f}{NBSP}weeks"
    if days < 730:
        return f"about {days / 30:.0f}{NBSP}months"
    return "years"


def _segments(readings, key):
    """Unbroken stretches of `key`: a restart or a big drop (the browser starting over)
    begins a new one."""
    seg, prev = [], None
    for r in readings:
        v = _num(r, key)
        if v is None:
            continue
        if prev is not None and (r.get("b") != prev.get("b") or r["t"] - prev["t"] > 3 * 3600
                                 or v < 0.7 * prev[key]):
            yield seg
            seg = []
        seg.append(r)
        prev = r
    if seg:
        yield seg


def growth(readings, key, min_hours: float = 24):
    """(MB a day, since when) for `key` over its latest unbroken stretch, or None while
    that stretch is shorter than `min_hours`. The first hour is left out, since
    everything grows while it starts up."""
    segs = list(_segments(readings, key))
    if not segs:
        return None
    seg = segs[-1]
    pts = [(r["t"], r[key]) for r in seg if r["t"] >= seg[0]["t"] + 3600]
    if len(pts) < 12 or pts[-1][0] - pts[0][0] < min_hours * 3600:
        return None
    n = len(pts)
    mt = sum(t for t, _ in pts) / n
    mv = sum(v for _, v in pts) / n
    var = sum((t - mt) ** 2 for t, _ in pts)
    if var <= 0:
        return None
    slope = sum((t - mt) * (v - mv) for t, v in pts) / var
    return slope * 86400, seg[0]["t"]


def warnings_seen(readings):
    """[(when, "power" | "heat")]: the first time in each start-up the Pi said its power
    dipped, or that it slowed itself down to cool off. Its flags only say "since it
    started", so one of each per start-up is all that can be told apart."""
    first = {}
    for r in readings:
        th = _num(r, "th")
        if th is None:
            continue
        th = int(th)
        boot = r.get("b")
        if th & POWER_FLAGS:
            first.setdefault((boot, "power"), r["t"])
        elif th & HEAT_FLAGS:
            first.setdefault((boot, "heat"), r["t"])
    return sorted((t, kind) for (_, kind), t in first.items())


def verdicts(now_r: dict, readings: list, now=None, pi=None) -> list:
    """One plain-words line per thing worth knowing, each Good / Watch / Check."""
    now = time.time() if now is None else now
    pi = is_pi() if pi is None else pi
    day = [r for r in readings if r["t"] >= now - 86400]
    week = [r for r in readings if r["t"] >= now - 7 * 86400]
    out = []

    def add(what, level, text):
        out.append({"what": what, "level": level, "text": text})

    # CPU
    cpus = [_num(r, "cpu") for r in day if _num(r, "cpu") is not None]
    if cpus:
        avg = sum(cpus) / len(cpus)
        text = f"{avg:.0f}% on average over the last day, {max(cpus):.0f}% at its busiest."
        level = "check" if avg >= 80 else "watch" if avg >= 50 else "good"
        if level != "good":
            text += " It's busy most of the time, which can make the screen stutter."
        add("CPU", level, text)
    elif _num(now_r, "cpu") is not None:
        add("CPU", "good", f"{now_r['cpu']:.0f}% right now.")

    # Memory
    used, total = _num(now_r, "mu"), _num(now_r, "mt")
    if used is not None and total:
        avail = total - used
        text = f"{size(used)} of {size(total)} in use"
        tv = _num(now_r, "tv")
        if tv:
            text += f"; the TV's browser holds {size(tv)} of that"
        level = "good"
        g = growth(readings, "mu")
        if avail < max(200, 0.1 * total):
            level, text = "check", text + ". It's nearly full."
        elif g is None:
            text += ". Whether it's growing shows after a day of readings since it last started."
        elif g[0] < 30:
            text += f". Steady since {when(g[1], now)}."
        else:
            per_day, since = g
            room = (avail - 0.1 * total) / per_day
            text += f". Growing about {size(per_day)} a day since {when(since, now)}"
            gt = growth(readings, "tv")
            if gt and gt[0] >= 0.6 * per_day:
                text += ", mostly the TV's browser"
            text += f". At that rate it has room for {span(room)}."
            level = "check" if room < 7 else "watch" if room < 60 else "good"
        swap = _num(now_r, "sw") or 0
        if swap >= 256:
            text += f" It has started using swap ({size(swap)}), a sign memory is getting tight."
            level = max(level, "watch", key=LEVELS.get)
        add("Memory", level, text)

    # Temperature
    temps = [_num(r, "c") for r in week if _num(r, "c") is not None]
    c = _num(now_r, "c")
    if c is not None or temps:
        peak = max(temps + ([c] if c is not None else []))
        limit = 80 if pi else 90
        parts = ([f"{c:.0f}{NBSP}°C now"] if c is not None else []) + \
                ([f"{peak:.0f}{NBSP}°C at its hottest this week"] if temps else [])
        text = ", ".join(parts) + "."
        if pi:
            text += f" A Pi slows itself down at 80{NBSP}°C."
        level = "check" if peak >= limit else "watch" if peak >= limit - 10 else "good"
        if level == "check":
            text += " Give it more air, or a case with a fan."
        add("Temperature", level, text)

    # The Pi's own power and heat warnings
    flagged = [r for r in readings if _num(r, "th") is not None]
    if _num(now_r, "th") is not None:
        flagged.append(now_r)
    if flagged:
        events = [(t, k) for t, k in warnings_seen(flagged) if t >= now - 30 * 86400]
        power = [t for t, k in events if k == "power"]
        heat = [t for t, k in events if k == "heat"]
        if power:
            text = f"The power supply dipped too low ({_times(power, now)})."
            text += " Use the official power supply and a short cable."
            add("Power", "check", text)
        elif heat:
            add("Power", "watch", f"Power is fine, but it slowed itself down to cool off ({_times(heat, now)}).")
        else:
            up = _num(now_r, "up")
            since = min([r["t"] for r in flagged] + ([now - up] if up is not None else []))
            add("Power", "good", f"No power dips or heat slowdowns since {when(since, now)}.")

    # Storage
    disk = _num(now_r, "d")
    if disk is not None:
        free = _num(now_r, "df")
        text = f"{disk:.0f}% used" + (f", {free:.0f}{NBSP}GB free." if free is not None else ".")
        level = "check" if disk >= 90 else "watch" if disk >= 80 else "good"
        if level != "good":
            text += " Removing old videos and pictures frees it up."
        add("Storage", level, text)

    # Restarts
    up = _num(now_r, "up")
    if up is not None:
        text = f"Up {_for(up)} since it last started ({when(now - up, now)})."
        boots = {r.get("b") for r in week if r.get("b")} | ({now_r["b"]} if now_r.get("b") else set())
        restarts = len(boots) - 1
        level = "good"
        if restarts >= 1:
            times = "once" if restarts == 1 else "twice" if restarts == 2 else f"{restarts} times"
            text += (f" It restarted {times} in the last 7{NBSP}days"
                     " (a power cut, a full update, or someone restarting it).")
            if restarts >= 4:
                level = "watch"
        add("Running", level, text)
    return out


def _for(seconds: float) -> str:
    """6 days, 3 weeks, 5 hours: how long, without the "about"."""
    days = seconds / 86400
    if days >= 2:
        return span(days).replace("about ", "")
    return _hours(seconds)


def _hours(seconds: float) -> str:
    h = int(seconds // 3600)
    if h >= 1:
        return f"{h}{NBSP}hour{'s' if h > 1 else ''}"
    m = max(1, int(seconds // 60))
    return f"{m}{NBSP}minute{'s' if m > 1 else ''}"


def _times(ts, now) -> str:
    ts = sorted(ts)
    if len(ts) == 1:
        return when(ts[0], now)
    return f"{len(ts)} times, last on {when(ts[-1], now)}"
