# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""The Health page's Resource use: a reading every five minutes, a month kept, and
plain words for what the readings mean.

Signs run for weeks with nobody looking, so the slow things - a browser that grows a
little every day, heat, a weak power adapter - only show over time. These check the
readings come out right from what Linux keeps, that keeping them stays small and
can't break anything, and that the words match the numbers.
"""

import html
import json
import re
import time

import pytest
from fastapi.testclient import TestClient

from app import config, discovery, vitals, vitals_page

pytestmark = pytest.mark.usefixtures("clean_data_dir")

NOW = 1764400000.0          # a fixed moment, for tests that keep their own clock
DAY = 86400
BOOT = "6f1c2a0e"          # this start-up's id (/proc/sys/kernel/random/boot_id)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(vitals, "_pi", None)
    vitals._rec.pending.clear()
    vitals._rec.last_cpu = None
    yield
    vitals._rec.pending.clear()
    vitals._rec.last_cpu = None


@pytest.fixture
def pi(tmp_path, monkeypatch):
    """A Raspberry Pi 4's /proc and /sys, as plain files: the same numbers as the
    church's Pi 4 on 2026-11-29 (1266 of 3795 MB in use, 40.4 °C)."""
    proc, sys_ = tmp_path / "proc", tmp_path / "sys"
    (proc / "self").mkdir(parents=True)
    (proc / "device-tree").mkdir()
    (proc / "stat").write_text("cpu  1000 0 500 8000 500 0 0 0 0 0\ncpu0 1 2 3 4\nbtime 1764300000\n")
    (proc / "meminfo").write_text("MemTotal:        3886080 kB\nMemFree:          952320 kB\n"
                                  "MemAvailable:    2589696 kB\nSwapTotal:       2096128 kB\n"
                                  "SwapFree:        2096128 kB\n")
    (proc / "uptime").write_text("100000.5 380000.1\n")
    (proc / "sys" / "kernel" / "random").mkdir(parents=True)
    (proc / "sys" / "kernel" / "random" / "boot_id").write_text("6f1c2a0e-91d4-4c1b-a7de-0c55e2f1b9a3\n")
    (proc / "self" / "status").write_text("Name:\tpython\nVmRSS:\t   97280 kB\n")
    # The TV: cage, the kiosk Chromium under it and that Chromium's own processes, as
    # a real Pi 4 lists them. Pss_* is each process's fair share of what it shares.
    for pid, name, ppid, args, anon, shmem in (
            (1406, "cage", 1, "/usr/bin/cage -- chromium --kiosk", 19456, 0),
            (1428, "chromium", 1406, "chromium --kiosk http://localhost:8080/screen", 500000, 3000),
            (1453, "chromium", 1428, "chromium --type=zygote", 4000, 0),
            (1551, "chromium", 1453, "chromium --type=renderer", 400000, 14600),
            (1600, "chromium", 1453, "chromium --type=renderer", None, 0),     # closed just now
            (3000, "chromium", 1, "chromium --headless=new about:blank", 777000, 0),
            (3001, "chromium", 3000, "chromium --type=renderer", 777000, 0),
            (2001, "python", 1, "python -m app", 90000, 0)):
        d = proc / str(pid)
        d.mkdir()
        (d / "stat").write_text(f"{pid} ({name}) S {ppid} {pid} {pid} 0 -1 4194560\n")
        # Chromium rewrites its own command line as one string with spaces; others keep
        # the usual one word per NUL.
        (d / "cmdline").write_bytes((args if name == "chromium" else args.replace(" ", "\0")).encode() + b"\0")
        if anon is not None:
            (d / "smaps_rollup").write_text(
                f"00400000-7fff0000 ---p 00000000 00:00 0 [rollup]\nRss: 99999 kB\nPss: 99999 kB\n"
                f"Pss_Anon: {anon} kB\nPss_File: 88888 kB\nPss_Shmem: {shmem} kB\n")
    (proc / "device-tree" / "model").write_text("Raspberry Pi 4 Model B Rev 1.5\x00")
    zone = sys_ / "class" / "thermal" / "thermal_zone0"
    zone.mkdir(parents=True)
    (zone / "type").write_text("cpu-thermal\n")
    (zone / "temp").write_text("40400\n")
    monkeypatch.setattr(vitals, "PROC", proc)
    monkeypatch.setattr(vitals, "SYS", sys_)
    monkeypatch.setattr(vitals, "throttled", lambda: 0)
    return proc


def _client(role="display"):
    from app.server import create_app
    cfg = config.load_config()
    cfg["role"] = role
    config.save_config(cfg)
    return TestClient(create_app())


def _r(t, **kw):
    """A reading, as the recorder writes it."""
    base = {"t": int(t), "b": BOOT, "cpu": 4.0, "mu": 1266, "mt": 3795, "sw": 0,
            "tv": 900, "ap": 95, "c": 45.0, "th": 0, "d": 6.0}
    base.update(kw)
    return {k: v for k, v in base.items() if v is not None}


def _every_5_min(start, end, **fixed):
    return [_r(t, **fixed) for t in range(int(start), int(end), vitals.INTERVAL)]


def _row(rows, what):
    """That row, its text with plain spaces (units are joined to their numbers by a
    no-break space so a line never wraps between them)."""
    r = next(r for r in rows if r["what"] == what)
    return dict(r, text=r["text"].replace(vitals.NBSP, " "))


# --- the readings ------------------------------------------------------------------

def test_readings_come_from_what_linux_keeps(pi):
    r, cpu = vitals.reading(None, NOW)
    assert (r["mu"], r["mt"], r["sw"]) == (1266, 3795, 0)
    assert r["tv"] == 900                     # the kiosk Chromium and what it started (not cage, not
                                              # a headless one): its own memory and shared buffers
    assert r["ap"] == 95 and r["c"] == 40.4 and r["th"] == 0 and r["b"] == BOOT
    assert "cpu" not in r                     # CPU use needs two readings to compare
    (pi / "stat").write_text("cpu  1300 0 600 8500 600 0 0 0 0 0\nbtime 1764300000\n")
    later, _ = vitals.reading(cpu, NOW + 300)
    assert later["cpu"] == 40.0               # 400 of the 1000 ticks between them were busy


def test_a_pc_gets_what_a_pc_has(tmp_path, monkeypatch):
    proc, sys_ = tmp_path / "proc", tmp_path / "sys"
    proc.mkdir()
    (proc / "meminfo").write_text("MemTotal: 16384000 kB\nMemAvailable: 8192000 kB\n")
    for i, (kind, milli) in enumerate((("acpitz", "27800"), ("x86_pkg_temp", "51000"))):
        zone = sys_ / "class" / "thermal" / f"thermal_zone{i}"
        zone.mkdir(parents=True)
        (zone / "type").write_text(kind)
        (zone / "temp").write_text(milli)
    monkeypatch.setattr(vitals, "PROC", proc)
    monkeypatch.setattr(vitals, "SYS", sys_)
    monkeypatch.setattr(vitals, "throttled", lambda: None)   # no Pi firmware to ask
    r, _ = vitals.reading(None, NOW)
    assert r["c"] == 51.0                     # the CPU's sensor, not the board's
    assert r["mt"] == 16000 and "th" not in r and "tv" not in r
    assert vitals.is_pi() is False


def test_a_reading_that_fails_is_just_left_out(pi, monkeypatch):
    def broken():
        raise PermissionError("no")
    monkeypatch.setattr(vitals, "temperature", lambda: 1 / 0)
    monkeypatch.setattr(vitals, "browser_memory", broken)
    (pi / "meminfo").write_text("not what it should be")
    r = vitals.record_once(NOW)
    assert r["t"] == int(NOW) and r["ap"] == 95
    assert "c" not in r and "tv" not in r and "mu" not in r


def test_nothing_is_recorded_before_the_clock_is_set(pi):
    assert vitals.record_once(1000.0) is None
    assert vitals._rec.pending == []


# --- keeping them --------------------------------------------------------------------

def test_readings_are_written_a_few_at_a_time_one_file_a_day(pi):
    vitals.record_once(NOW)
    vitals.record_once(NOW + 300)
    assert not list(vitals.DIR.glob("*.jsonl"))              # held until there are three...
    assert len(vitals.history(now=NOW + 300)) == 2          # ...but already on the page
    vitals.record_once(NOW + 600)
    files = list(vitals.DIR.glob("*.jsonl"))
    assert len(files) == 1 and files[0].stem == vitals._day(NOW)
    lines = files[0].read_text().splitlines()
    assert len(lines) == 3 and all(len(line) < 160 for line in lines)   # a short line each
    assert vitals._rec.pending == []


def test_a_month_is_kept_and_older_days_go(pi):
    for day in range(40, 0, -1):
        for k in range(vitals.FLUSH_EVERY):
            vitals.record_once(NOW - day * DAY + k * 300)
    days = sorted(p.stem for p in vitals.DIR.glob("*.jsonl"))
    assert len(days) <= vitals.KEEP_DAYS + 1
    assert vitals._day(NOW - 40 * DAY) not in days and vitals._day(NOW - DAY) in days
    # a month of readings stays small: a few lines every 15 minutes
    per_day = 86400 // vitals.INTERVAL
    line = len(json.dumps(_r(NOW), separators=(",", ":"))) + 1
    assert per_day * line * vitals.KEEP_DAYS < 1.5 * 1024 * 1024


def test_a_line_cut_short_by_a_power_cut_is_skipped(pi):
    vitals.DIR.mkdir(parents=True)
    good = json.dumps(_r(NOW))
    (vitals.DIR / f"{vitals._day(NOW)}.jsonl").write_text(good + "\n" + good[:20] + "\n"
                                                          + json.dumps(_r(NOW + 300)) + "\n")
    assert [r["t"] for r in vitals.history(now=NOW + 600)] == [int(NOW), int(NOW) + 300]


def test_the_recorder_starts_takes_readings_and_stops(pi, monkeypatch):
    ticks = iter(range(1, 10_000))
    monkeypatch.setattr(vitals, "cpu_times", lambda: (lambda n: (n * 25, n * 100))(next(ticks)))
    monkeypatch.setattr(vitals, "INTERVAL", 0.05)
    monkeypatch.setattr(vitals, "FLUSH_EVERY", 2)
    vitals.start()
    try:
        deadline = time.time() + 5
        while time.time() < deadline and not list(vitals.DIR.glob("*.jsonl")):
            time.sleep(0.05)
    finally:
        vitals.stop()
    vitals._rec.thread.join(2)
    assert not vitals._rec.thread.is_alive()
    got = vitals.history()
    assert got and got[-1]["cpu"] == 25.0 and got[-1]["mu"] == 1266


def test_the_app_starts_the_readings_and_stops_them_on_the_way_down(monkeypatch):
    calls = []
    monkeypatch.setattr(vitals, "start", lambda: calls.append("start"))
    monkeypatch.setattr(vitals, "stop", lambda: calls.append("stop"))
    monkeypatch.setattr(discovery, "advertise", lambda *a, **k: None)
    with _client() as c:
        assert c.get("/healthz").status_code == 200
    assert calls == ["start", "stop"]


# --- what they mean ------------------------------------------------------------------

def test_steady_memory_says_steady():
    wobble = [_r(t, mu=1266 + (40 if (t // 3600) % 2 else -40))
              for t in range(int(NOW - 2 * DAY), int(NOW), vitals.INTERVAL)]
    row = _row(vitals.verdicts(_r(NOW), wobble, NOW, pi=True), "Memory")
    assert row["level"] == "good"
    assert "1.2 GB of 3.7 GB in use" in row["text"] and "Steady since" in row["text"]
    assert "the TV's browser holds 900 MB" in row["text"]


def test_growing_memory_says_how_fast_and_how_long_it_can_go(pi):
    start = NOW - 3 * DAY
    readings = [_r(t, mu=1266 + 50 * (t - start) / DAY, tv=900 + 45 * (t - start) / DAY)
                for t in range(int(start), int(NOW), vitals.INTERVAL)]
    now_r = dict(readings[-1], t=int(NOW))
    row = _row(vitals.verdicts(now_r, readings, NOW, pi=True), "Memory")
    assert "Growing about 50 MB a day" in row["text"]
    assert "mostly the TV's browser" in row["text"]
    assert "room for about 6 weeks" in row["text"]     # (2379 MB free - 10% kept spare) / 50 a day
    assert row["level"] == "watch"


def test_memory_about_to_run_out_says_check():
    start = NOW - 2 * DAY
    readings = [_r(t, mu=3000 + 120 * (t - start) / DAY) for t in range(int(start), int(NOW), 300)]
    row = _row(vitals.verdicts(dict(readings[-1], t=int(NOW)), readings, NOW, pi=True), "Memory")
    assert row["level"] == "check" and "room for about" in row["text"]
    full = _row(vitals.verdicts(_r(NOW, mu=3700), [], NOW, pi=True), "Memory")
    assert full["level"] == "check" and "nearly full" in full["text"]


def test_a_restart_starts_the_count_over():
    before = _every_5_min(NOW - 3 * DAY, NOW - 3 * 3600, mu=2500)
    after = _every_5_min(NOW - 3 * 3600, NOW, mu=1100, b="b00710ad")
    row = _row(vitals.verdicts(_r(NOW, mu=1100, b="b00710ad"), before + after, NOW, pi=True),
               "Memory")
    assert "shows after a day of readings" in row["text"] and row["level"] == "good"


def test_heat_is_judged_against_where_a_pi_slows_down():
    def heat(peak):
        readings = _every_5_min(NOW - DAY, NOW) + [_r(NOW - 3 * 3600, c=peak)]
        return _row(vitals.verdicts(_r(NOW), sorted(readings, key=lambda r: r["t"]), NOW, pi=True),
                    "Temperature")
    assert heat(58)["level"] == "good"
    assert heat(73)["level"] == "watch"
    hot = heat(82)
    assert hot["level"] == "check" and "82 °C at its hottest" in hot["text"]
    assert "more air" in hot["text"] and "slows itself down at 80 °C" in hot["text"]


def test_a_power_dip_says_when_and_what_to_do():
    readings = _every_5_min(NOW - DAY, NOW)
    readings[100] = dict(readings[100], th=0x50005)        # under-voltage right then
    for i in range(101, len(readings)):
        readings[i] = dict(readings[i], th=0x50000)        # ...and "since it started" after
    row = _row(vitals.verdicts(_r(NOW, th=0x50000), readings, NOW, pi=True), "Power")
    assert row["level"] == "check" and "dipped too low" in row["text"]
    assert vitals.when(readings[100]["t"], NOW).replace(vitals.NBSP, " ") in row["text"]
    assert "official power supply" in row["text"]


def test_heat_slowdown_without_power_trouble_is_a_watch():
    readings = _every_5_min(NOW - DAY, NOW)
    readings[50] = dict(readings[50], th=0x80008)          # soft temperature limit
    row = _row(vitals.verdicts(_r(NOW, th=0x80000), readings, NOW, pi=True), "Power")
    assert row["level"] == "watch" and "slowed itself down" in row["text"]


def test_no_trouble_says_since_when():
    readings = _every_5_min(NOW - DAY, NOW)
    row = _row(vitals.verdicts(_r(NOW), readings, NOW, pi=True), "Power")
    assert row["level"] == "good" and row["text"].startswith("No power dips or heat slowdowns since")


def test_storage_cpu_and_restarts():
    rows = vitals.verdicts(_r(NOW, d=93.0, df=4.0, up=3 * 3600, b="d15ea5e5"),
                           _every_5_min(NOW - 5 * DAY, NOW - 2 * DAY, cpu=85.0)
                           + _every_5_min(NOW - 2 * DAY, NOW, cpu=85.0, b="c0ffee42"),
                           NOW, pi=True)
    disk = _row(rows, "Storage")
    assert disk["level"] == "check" and disk["text"].startswith("93% used, 4 GB free")
    assert _row(rows, "CPU")["level"] == "check"
    running = _row(rows, "Running")
    assert running["text"].startswith("Up 3 hours since it last started")
    assert "restarted twice in the last 7 days" in running["text"]


def test_setting_the_clock_is_not_a_restart():
    # A Pi has no clock battery: after a power cut its clock jumps when it's set, but
    # it's the same start-up, so nothing may call that a restart.
    readings = _every_5_min(NOW - 2 * DAY, NOW - DAY) + _every_5_min(NOW - DAY + 5 * 3600, NOW)
    running = _row(vitals.verdicts(_r(NOW, up=2 * DAY), readings, NOW, pi=True), "Running")
    assert "restarted" not in running["text"] and running["level"] == "good"


def test_a_number_and_its_unit_stay_on_one_line():
    rows = vitals.verdicts(_r(NOW, c=82.0, up=3 * DAY, df=4.0), _every_5_min(NOW - 2 * DAY, NOW),
                           NOW, pi=True)
    words = " ".join(r["text"] for r in rows)
    assert "82\u00a0°C" in words and "80\u00a0°C" in words and "3.7\u00a0GB" in words
    assert not re.search(r"\d (MB|GB|°C|days|hours|minutes)\b", words), words
    assert vitals.size(980) == "980\u00a0MB" and vitals_page._deg(41) == "41\u00a0°C"


def test_the_browser_chart_tops_out_at_a_round_number():
    def axis(top):
        hi, ticks = vitals_page._mb_axis(top)
        return hi, [label.replace(vitals.NBSP, " ") for _, label in ticks]
    assert axis(324) == (400, ["0", "200 MB", "400 MB"])
    assert axis(3200) == (4096, ["0", "2 GB", "4 GB"])         # not "3.9 GB" for 4000 MB
    assert axis(1100) == (1536, ["0", "0.75 GB", "1.5 GB"])


def test_nothing_readable_means_no_rows_not_an_error():
    assert vitals.verdicts({"t": int(NOW)}, [], NOW, pi=False) == []


# --- the Health page -----------------------------------------------------------------

def _seed(hours=48):
    """Readings up to now, written the way the recorder writes them."""
    now = time.time()
    for t in range(int(now - hours * 3600), int(now), vitals.INTERVAL):
        vitals._rec.pending.append(_r(t))
    vitals.flush()
    return now


def test_before_any_readings_the_page_says_when_they_start(pi):
    page = _client().get("/health").text.replace(vitals.NBSP, " ")
    assert "Resource use" in page and "Nothing leaves this device" in page
    assert "The first reading is taken 5 minutes after the app starts" in page
    assert "1.2 GB of 3.7 GB in use" in page               # read on the spot meanwhile
    assert 'class="vplot"' not in page


def test_the_page_draws_a_chart_for_each_reading(pi):
    _seed()
    page = _client().get("/health?view=week").text
    assert "Over the last week" in page and 'view=week#vcharts" class=on' in page
    for title in ("CPU use", "Memory in use", "TV browser", "Temperature", "Storage used"):
        assert f'<span class="vtitle">{title}</span>' in page, title
    charts = re.findall(r'data-p="([^"]+)"', page)
    assert len(charts) == 5
    for raw in charts:
        p = json.loads(html.unescape(raw))
        assert len(p["x"]) == len(p["l"]) == len(p["t"]) > 24     # an hour a point, two days
        assert all(0 <= x <= 1000 for x in p["x"])
    assert "Day by day" in page and "<th>Power</th>" in page


def test_each_view_and_a_made_up_one(pi):
    _seed(hours=6)
    c = _client()
    assert "Over the last day" in c.get("/health").text
    assert "Over the last month" in c.get("/health?view=month").text
    odd = c.get('/health?view="><script>alert(1)</script>').text
    assert "Over the last day" in odd and "alert(1)" not in odd


def test_a_gap_in_the_readings_stays_a_gap(pi):
    now = time.time()
    for t in list(range(int(now - 20 * 3600), int(now - 12 * 3600), 300)) + \
            list(range(int(now - 4 * 3600), int(now), 300)):
        vitals._rec.pending.append(_r(t))
    html_ = vitals_page.cards("day", now)
    line = re.search(r'<path class="line" d="([^"]+)"', html_).group(1)
    assert line.count("M") == 2                            # two stretches, nothing drawn between


def test_the_charts_reach_for_nothing_outside(pi):
    _seed(hours=6)
    out = vitals_page.cards("day")
    assert "http://" not in out and "https://" not in out
    assert "innerHTML" not in vitals_page.CHART_JS          # values are set as text
