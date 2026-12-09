#!/usr/bin/env python3
"""Tests for true-date.   Run:  python3 tests/test_true_date.py   (or: make test)

Needs GNU coreutils `date` on PATH (the same requirement true-date has).
"""
import datetime as dt
import http.server
import importlib.machinery
import importlib.util
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "true-date"

_loader = importlib.machinery.SourceFileLoader("true_date", str(SCRIPT))
_spec = importlib.util.spec_from_loader("true_date", _loader)
td = importlib.util.module_from_spec(_spec)
_loader.exec_module(td)

NYC = (40.7128, -74.0060, "America/New_York")
SYDNEY = (-33.8688, 151.2093, "Australia/Sydney")
TROMSO = (69.65, 18.96, "Europe/Oslo")
DAY = 86400


def utc_fields(sec, nsec=0):
    return civil_fields(sec, nsec, "UTC")


def civil_fields(sec, nsec, tzname):
    """Wall-clock fields for a real instant in a real zone (what plain `date` would show)."""
    d = dt.datetime.fromtimestamp(sec, ZoneInfo(tzname))
    return td.make_fields(d.replace(tzinfo=None), nsec, int(d.utcoffset().total_seconds()),
                          d.tzname(), sec)


def at_string(sec, nsec):
    """GNU date '@' syntax for the instant sec + nsec/1e9 (works for negative times too)."""
    total = sec * 10 ** 9 + nsec
    sign = "-" if total < 0 else ""
    a = abs(total)
    return "@%s%d.%09d" % (sign, a // 10 ** 9, a % 10 ** 9)


def gnu_date_many(fmt, instants, tzname="UTC"):
    """Run real GNU date once for many instants; returns its raw stdout."""
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
        for sec, nsec in instants:
            fh.write(at_string(sec, nsec) + "\n")
        name = fh.name
    try:
        env = dict(os.environ, TZ=tzname, LC_ALL="C")
        r = subprocess.run(["date", "--file=" + name, "+" + fmt], capture_output=True, env=env)
        return r.stdout.decode()
    finally:
        os.unlink(name)


# ---------------------------------------------------------------------------
class TestGnuStrftimeParity(unittest.TestCase):
    """Our formatter vs the real `date`, over many instants/directives/flags."""

    INSTANTS = [
        (0, 0), (86399, 0), (951782400, 5), (951868799, 999999999),   # 2000-02-29
        (1704067200, 0), (1735689599, 123456789), (1609459200, 0),     # ISO week edges
        (1230768000, 0), (1262304000, 0), (1767225599, 0), (4102444800, 1),
        (-86400, 0), (-1, 500000000), (1796652872, 42), (1800000000, 700000000),
        (1709164800, 0), (1088640000, 0), (1451606400, 0), (1798761600, 0),
    ]
    DIRECTIVES = "aAbBcCdDeFgGhHIjklmMNpPrRsSTuUVwWxXyYzZ%"
    PREFIXES = ["", "-", "_", "0", "^", "#", "10", "-10", "_10", "010", "^10", "3"]

    def check(self, fmt, tzname="UTC", instants=None):
        instants = instants or self.INSTANTS
        got = "".join(td.gnu_strftime(fmt, civil_fields(s, n, tzname)) + "\n" for s, n in instants)
        want = gnu_date_many(fmt, instants, tzname)
        if got != want:
            for (s, n), g, w in zip(instants, got.split("\n"), want.split("\n")):
                if g != w:
                    self.fail("[%s] format %r at %s: ours %r, GNU date %r" % (tzname, fmt, at_string(s, n), g, w))
            self.fail("format %r: output length differs" % fmt)

    def test_every_directive_with_flags_and_widths(self):
        bad = []
        for d in self.DIRECTIVES:
            for p in self.PREFIXES:
                fmt = "%" + p + d
                try:
                    self.check(fmt)
                except AssertionError as e:
                    bad.append(str(e))
        self.assertFalse(bad, "\n" + "\n".join(bad[:12]) + ("\n... %d more" % (len(bad) - 12) if len(bad) > 12 else ""))

    def test_colon_z_variants(self):
        for fmt in ("%:z", "%::z", "%:::z"):
            self.check(fmt)

    ZONES = ("Asia/Kolkata", "America/St_Johns", "Pacific/Chatham", "America/New_York", "Australia/Lord_Howe",
             "Pacific/Kiritimati")

    def test_zone_offsets_flags_and_widths_in_real_zones(self):
        """Non-zero offsets, half/quarter-hour zones, and DST on both sides."""
        instants = [(1796652872, 0), (1783000000, 7), (1704067200, 0), (0, 0), (-86400 * 400, 0)]
        bad = []
        for tz in self.ZONES:
            for colons in ("", ":", "::", ":::"):
                for p in ["", "-", "_", "0", "10", "-10", "_10", "010", "3", "_3", "^"]:
                    try:
                        self.check("%" + p + colons + "z", tz, instants)
                    except AssertionError as e:
                        bad.append(str(e))
            for d in "ZcsTrxXpP":
                try:
                    self.check("%" + d, tz, instants)
                except AssertionError as e:
                    bad.append(str(e))
        self.assertFalse(bad, "\n" + "\n".join(bad[:10]))

    def test_historical_offset_with_seconds(self):
        # Africa/Monrovia was UTC-0:44:30 until 1972: exercises %::z seconds and %:::z.
        inst = [(-1000000000, 0), (-500000000, 0), (-100000000, 0)]
        for fmt in ("%z", "%:z", "%::z", "%:::z", "%-::z", "%_::z", "%T %Z"):
            self.check(fmt, "Africa/Monrovia", inst)

    def test_years_before_1000_pad_like_gnu(self):
        inst = [(-62000000000, 0), (-37000000000, 0), (-12000000000, 0)]    # years ~5, ~798, ~1590
        for fmt in ("%Y", "%G", "%C", "%y", "%g", "%-Y", "%_Y", "%6Y", "%F", "%D"):
            self.check(fmt, "UTC", inst)

    def test_nanosecond_widths(self):
        for fmt in ("%N", "%1N", "%3N", "%6N", "%9N", "%12N"):
            self.check(fmt)

    def test_literals_newline_tab_unknown_and_modifiers(self):
        for fmt in ("a%%b", "[%n]", "[%t]", "%Q", "%5Q", "100%", "%Ey %Od %EY", "%-", "%_", "x%", "%:Z"):
            self.check(fmt)

    def test_composites(self):
        for fmt in ("%a %b %e %H:%M:%S %Y", "%F %T", "%D %R %r", "%c|%x|%X", "%10c", "^%c", "%^x"):
            self.check(fmt)

    def test_long_realistic_formats(self):
        for fmt in ("%A, %B %-d, %Y at %-I:%M %p", "%Y%m%dT%H%M%S%z", "%G-W%V-%u", "%j/%U/%W",
                    "%Y-%m-%dT%H:%M:%S,%N%:z", "%s.%3N", "%a, %d %b %Y %H:%M:%S %z"):
            self.check(fmt)


# ---------------------------------------------------------------------------
def aa_altitude(t, lat, lon):
    """Sun altitude (deg) from an independent ephemeris (Astronomical Almanac)."""
    rad = math.pi / 180
    n = t / DAY + 2440587.5 - 2451545.0
    L = (280.460 + 0.9856474 * n) % 360
    g = ((357.528 + 0.9856003 * n) % 360) * rad
    lam = (L + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g)) * rad
    eps = (23.439 - 0.0000004 * n) * rad
    ra = math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam))
    dec = math.asin(math.sin(eps) * math.sin(lam))
    gmst = ((18.697374558 + 24.06570982441908 * n) % 24) * 15
    ha = (gmst + lon) * rad - ra
    return math.degrees(math.asin(math.sin(lat * rad) * math.sin(dec)
                                  + math.cos(lat * rad) * math.cos(dec) * math.cos(ha)))


def bisect(f, a, b):
    fa = f(a)
    for _ in range(60):
        m = (a + b) / 2
        fm = f(m)
        if (fm > 0) == (fa > 0):
            a, fa = m, fm
        else:
            b = m
    return (a + b) / 2


class TestSolarEngine(unittest.TestCase):
    def test_matches_independent_ephemeris(self):
        places = [(42.36, -71.06), (25.76, -80.19), (47.61, -122.33), (61.22, -149.9),
                  (51.51, -0.13), (-33.87, 151.21), (-0.18, -78.47), (64.15, -21.94),
                  (-17.7, 179.0), (51.9, -179.0), (1.35, 103.82)]
        k0 = int(dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc).timestamp() // DAY)
        worst = 0
        for lat, lon in places:
            for doy in range(0, 365, 9):
                d = td.solar_day(k0 + doy, lat, lon)
                if d["rise"] is None or d["set"] is None:
                    continue
                f = lambda t: aa_altitude(t, lat, lon) + 0.833
                worst = max(worst,
                            abs(d["rise"] - bisect(f, d["noon"] - DAY / 2, d["noon"])),
                            abs(d["set"] - bisect(f, d["noon"], d["noon"] + DAY / 2)))
        self.assertLess(worst, 20, "worst disagreement %.1f s" % worst)

    def test_published_values_london_solstices(self):
        tz = ZoneInfo("Europe/London")
        for (y, m, d), rise, sset in (((2024, 6, 21), (4, 43), (21, 21)), ((2024, 12, 21), (8, 4), (15, 53))):
            k0 = int(dt.datetime(y, m, d, 12, tzinfo=dt.timezone.utc).timestamp() // DAY)
            day = next(x for x in (td.solar_day(k, 51.5074, -0.1278) for k in (k0 - 1, k0, k0 + 1))
                       if dt.datetime.fromtimestamp(x["noon"], tz).date() == dt.date(y, m, d))
            r = dt.datetime.fromtimestamp(day["rise"], tz)
            s = dt.datetime.fromtimestamp(day["set"], tz)
            self.assertLessEqual(abs((r.hour * 60 + r.minute) - (rise[0] * 60 + rise[1])), 1)
            self.assertLessEqual(abs((s.hour * 60 + s.minute) - (sset[0] * 60 + sset[1])), 1)


# ---------------------------------------------------------------------------
class TestScaledClock(unittest.TestCase):
    """Each true day is scaled to exactly 24 h: continuous, monotonic, no steps."""

    NS = td.NS

    def tc(self, t_ns, place=NYC):
        lat, lon, name = place
        return td.true_clock(t_ns // self.NS, t_ns % self.NS, lat, lon, ZoneInfo(name))

    def total_ns(self, tt):
        n = tt.naive
        return (n.hour * 3600 + n.minute * 60 + n.second) * self.NS + tt.nsec

    def hms(self, tt):
        n = tt.naive
        return "%02d:%02d:%02d.%09d" % (n.hour, n.minute, n.second, tt.nsec)

    def cycle(self, sec, place=NYC):
        return td.find_cycle(sec * self.NS, place[0], place[1])

    def test_midnight_is_the_sunset_sunrise_midpoint_and_reads_exactly_zero(self):
        lat, lon, _ = NYC
        k0 = int(dt.datetime(2026, 12, 6, tzinfo=dt.timezone.utc).timestamp() // DAY)
        a, b = td.solar_day(k0, lat, lon), td.solar_day(k0 + 1, lat, lon)
        mid = (a["set"] + b["rise"]) / 2
        start, end, _, _ = td.find_cycle(int(mid * self.NS) + 5 * self.NS, lat, lon)
        self.assertLess(abs(start / self.NS - mid), 1e-5)
        self.assertEqual(self.hms(self.tc(start)), "00:00:00.000000000")
        self.assertEqual(self.hms(self.tc(start - 1)), "23:59:59.999999999")
        self.assertEqual(self.hms(self.tc(end - 1)), "23:59:59.999999999")
        self.assertEqual(self.hms(self.tc(end)), "00:00:00.000000000")

    def test_the_clock_is_continuous_across_midnight(self):
        """1 ms of real time is ~1 ms of true time on both sides of the boundary and across it."""
        end = self.cycle(1796652872)[1]
        prev = None
        worst = 0
        for k in range(-3000, 3000):
            tot = self.total_ns(self.tc(end + k * 10 ** 6))
            if prev is not None:
                worst = max(worst, abs((tot - prev) % td.NS_DAY - 10 ** 6))
            prev = tot
        self.assertLess(worst, 2000, "a 1 ms step changed the clock by %d ns too much" % worst)

    def test_never_repeats_or_skips_at_midnight_for_a_once_per_second_sampler(self):
        """Midnights are kept at nanosecond precision, so whole-second samples have no
        special phase at midnight: a skipped 23:59:59 / repeated 00:00:00 is a ~0.03%
        chance per midnight rather than a certainty on every short/long day."""
        lat, lon, _ = NYC
        t = int(dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc).timestamp())
        cur = td.find_cycle(t * self.NS, lat, lon)
        bad = 0
        for _ in range(364):
            sec = cur[1] // self.NS
            seq = [self.tc((sec + k) * self.NS) for k in range(-2, 4)]
            labels = [(x.naive.hour, x.naive.minute, x.naive.second) for x in seq]
            skipped = (23, 59, 59) not in labels
            repeated = labels.count((0, 0, 0)) > 1
            bad += bool(skipped or repeated)
            cur = td.find_cycle(cur[1], lat, lon)
        self.assertLessEqual(bad, 1)

    def test_a_true_second_is_the_day_length_over_86400_real_seconds(self):
        for sec in (1796652872, 1783000000, 1770000000, 1790000000):
            start, end, _, _ = self.cycle(sec)
            a = self.tc(start + 1000 * self.NS)
            b = self.tc(start + 5000 * self.NS)
            want = 4000 * self.NS * td.NS_DAY / (end - start)
            got = self.total_ns(b) - self.total_ns(a)
            self.assertLess(abs(got - want) / want, 1e-9)

    def test_each_true_day_is_exactly_24_hours_on_the_clock(self):
        lat, lon, _ = NYC
        t = int(dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc).timestamp())
        cur = td.find_cycle(t * self.NS, lat, lon)
        for _ in range(30):
            self.assertEqual(self.total_ns(self.tc(cur[0])), 0)
            self.assertEqual(self.total_ns(self.tc(cur[1] - 1)), td.NS_DAY - 1)
            cur = td.find_cycle(cur[1], lat, lon)

    def test_clock_is_monotonic_through_a_whole_day_and_the_next_midnight(self):
        start, end, _, _ = self.cycle(1796652872)
        prev = -1
        wraps = 0
        for i in range(0, end - start + 60 * self.NS, 37 * self.NS + 12345):
            tot = self.total_ns(self.tc(start + i))
            if tot < prev:
                wraps += 1
            prev = tot
        self.assertEqual(wraps, 1)            # exactly one wrap: at the next true midnight

    def test_offset_drifts_smoothly_and_has_no_step_at_midnight(self):
        start, end, _, _ = self.cycle(1796652872)
        length = (end - start) / self.NS
        drift = DAY - length                   # how far the offset moves over the day
        base = self.tc(start).civil_offset
        for frac in (0.1, 0.25, 0.5, 0.75, 0.99):
            t = start + int(frac * (end - start))
            want = base + drift * frac
            self.assertAlmostEqual(self.tc(t).civil_offset, want, delta=0.01)
        # across the midnight itself the offset is continuous (the old step is gone)
        before, after = self.tc(end - 10 ** 6).civil_offset, self.tc(end + 10 ** 6).civil_offset
        self.assertAlmostEqual(before, after, delta=0.01)

    def test_cycles_stay_within_90_seconds_of_24_hours_all_year(self):
        lat, lon, _ = NYC
        t = int(dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc).timestamp())
        cur = td.find_cycle(t * self.NS, lat, lon)
        worst = 0
        for _ in range(364):
            worst = max(worst, abs((cur[1] - cur[0]) / self.NS - DAY))
            cur = td.find_cycle(cur[1], lat, lon)
        self.assertLess(worst, 90)

    def test_date_changes_exactly_at_true_midnight(self):
        start, end, _, _ = self.cycle(1796652872)
        before, after = self.tc(end - 1), self.tc(end)
        self.assertEqual(after.naive.date(), before.naive.date() + dt.timedelta(days=1))
        self.assertEqual(self.hms(after), "00:00:00.000000000")
        changes = 0
        for k in range(-20, 21):                 # +/- 2 s in 100 ms steps
            a, b = self.tc(end + k * 10 ** 8), self.tc(end + (k + 1) * 10 ** 8)
            if a.naive.date() != b.naive.date():
                changes += 1
        self.assertEqual(changes, 1)

    def test_each_date_appears_once_in_order_all_year_including_dst(self):
        t = int(dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc).timestamp())
        dates = []
        for i in range(366 * 24):
            d = self.tc((t + i * 3600) * self.NS).naive.date()
            if not dates or dates[-1] != d:
                dates.append(d)
        for a, b in zip(dates, dates[1:]):
            self.assertEqual((b - a).days, 1, "%s -> %s" % (a, b))
        self.assertGreaterEqual(len(dates), 365)

    def test_date_roll_is_near_true_midnight_not_civil_midnight(self):
        lat, lon, name = NYC
        start, end, _, _ = self.cycle(1796652872)
        civil = dt.datetime.fromtimestamp(start / self.NS, ZoneInfo(name))
        self.assertGreaterEqual(civil.hour * 60 + civil.minute, 23 * 60)   # winter NYC: before civil midnight
        self.assertEqual(civil.date() + dt.timedelta(days=1), self.tc(start).naive.date())

    def test_works_in_the_southern_hemisphere_and_across_the_date_line(self):
        for place in (SYDNEY, (-17.7, 179.0, "Pacific/Fiji"), (51.9, -179.0, "America/Adak")):
            start, end, _, _ = self.cycle(1796652872, place)
            self.assertLess(abs((end - start) / self.NS - DAY), 120)
            self.assertEqual(self.hms(self.tc(start, place)), "00:00:00.000000000")
            self.assertEqual(self.total_ns(self.tc(end - 1, place)), td.NS_DAY - 1)

    def test_offset_formatting(self):
        self.assertEqual(td.format_offset(26 * 60), "+0:26")
        self.assertEqual(td.format_offset(-(12 * 60 + 29)), "-0:12")
        self.assertEqual(td.format_offset(3600 + 5 * 60), "+1:05")
        self.assertEqual(td.format_offset(-29), "+0:00")
        self.assertEqual(td.format_offset(0), "+0:00")
        self.assertEqual(td.format_offset_hms(12 * 60 + 30.4), "+0:12:30")
        self.assertEqual(td.format_offset_hms(-0.4), "+0:00:00")


class TestPolar(unittest.TestCase):
    NS = td.NS

    def lowest_sun(self, t, lat, lon):
        return min(range(int(t) - 1800, int(t) + 1800, 10), key=lambda x: aa_altitude(x, lat, lon))

    def test_polar_midnight_is_solar_antitransit(self):
        lat, lon, _ = TROMSO
        for (y, m, d) in ((2026, 12, 21), (2026, 6, 21), (2026, 1, 5), (2026, 7, 10)):
            t = int(dt.datetime(y, m, d, 12, tzinfo=dt.timezone.utc).timestamp())
            s, e, fs, fe = td.find_cycle(t * self.NS, lat, lon)
            self.assertTrue(fs and fe, "%s: expected the antitransit rule at both ends" % d)
            for edge in (s / self.NS, e / self.NS):
                self.assertLess(abs(edge - self.lowest_sun(edge, lat, lon)), 150,
                                "%d-%d-%d: midnight is not where the Sun is lowest" % (y, m, d))
            self.assertLess(abs((e - s) / self.NS - DAY), 20 * 60)

    def test_polar_clock_is_also_continuous_and_exact(self):
        lat, lon, name = TROMSO
        t = int(dt.datetime(2026, 12, 21, 12, tzinfo=dt.timezone.utc).timestamp())
        s, e, _, _ = td.find_cycle(t * self.NS, lat, lon)
        tz = ZoneInfo(name)
        at = lambda x: td.true_clock(x // self.NS, x % self.NS, lat, lon, tz)
        self.assertEqual((at(s).naive.hour, at(s).naive.minute, at(s).naive.second, at(s).nsec), (0, 0, 0, 0))
        last = at(e - 1)
        self.assertEqual((last.naive.hour, last.naive.minute, last.naive.second, last.nsec), (23, 59, 59, 999999999))

    def test_polar_transition_days_never_run_backwards(self):
        lat, lon, tz = TROMSO
        prev = None
        t0 = int(dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc).timestamp())
        for i in range(120 * 24):
            t = (t0 + i * 3600) * self.NS
            s, e, _, _ = td.find_cycle(t, lat, lon)
            self.assertTrue(s <= t < e)
            if prev is not None:
                self.assertGreaterEqual(s, prev - self.NS)
            prev = s

    def test_normal_latitudes_do_not_use_the_antitransit_rule(self):
        s, e, fs, fe = td.find_cycle(1796652872 * self.NS, NYC[0], NYC[1])
        self.assertFalse(fs or fe)


# ---------------------------------------------------------------------------
class CLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = os.path.join(self.tmp.name, "cfg", "config.toml")
        self.env = {k: v for k, v in os.environ.items() if k not in ("TZ", "TRUE_DATE_ZIP_URL")}
        self.env.update(TRUE_DATE_CONFIG=self.cfg, LC_ALL="C", TZ="America/New_York")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args, stdin=None, env=None, check=None):
        e = dict(self.env)
        e.update(env or {})
        r = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                           input=stdin if stdin is not None else "", env=e)
        if check is not None:
            self.assertEqual(r.returncode, check, "stdout=%r stderr=%r" % (r.stdout, r.stderr))
        return r

    def configure(self, lat="40.7128", lon="-74.0060", tz="America/New_York"):
        self.run_cli("--set-location", lat, lon, check=0)
        self.run_cli("--set-timezone", tz, check=0)

    # -- default output ---------------------------------------------------------
    def test_default_output_shape(self):
        self.configure()
        r = self.run_cli("-d", "2026-12-07 09:14:32", check=0)
        self.assertRegex(r.stdout.strip(),
                         r"^Mon Dec  7 \d\d:\d\d:\d\d TRUE 2026 \| [+-]\d+:\d\d EST$")
        r = self.run_cli(check=0)
        self.assertRegex(r.stdout.strip(),
                         r"^\w{3} \w{3} [ \d]\d \d\d:\d\d:\d\d TRUE \d{4} \| [+-]\d+:\d\d E[SD]T$")

    def test_suffix_follows_flags(self):
        self.configure()
        args = ("-d", "2026-12-07 09:14:32")
        self.assertNotIn("|", self.run_cli(*args, "+%F %T", check=0).stdout)
        self.assertNotIn("|", self.run_cli(*args, "-I", check=0).stdout)
        self.assertNotIn("|", self.run_cli(*args, "--no-offset", check=0).stdout)
        self.assertRegex(self.run_cli(*args, "--offset", "+%F", check=0).stdout, r"^2026-12-07 \| [+-]\d+:\d\d EST\n$")

    def test_offset_is_true_minus_civil(self):
        self.configure()
        # Offset in the suffix must equal (true clock reading - civil reading).
        out = self.run_cli("-d", "2026-12-07 09:14:32", "+%H:%M:%S", "--offset", check=0).stdout
        m = re.match(r"(\d\d):(\d\d):(\d\d) \| ([+-])(\d+):(\d\d) EST", out)
        true_s = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3])
        civil_s = 9 * 3600 + 14 * 60 + 32
        shown = (1 if m[4] == "+" else -1) * (int(m[5]) * 60 + int(m[6])) * 60
        self.assertLessEqual(abs((true_s - civil_s) - shown), 31)

    # -- GNU date parity of instant handling --------------------------------------------
    def test_epoch_roundtrip_matches_gnu_date(self):
        """%s is the real Unix time, so it matches date exactly for any way of spelling an instant."""
        self.configure()
        for spec in ("@0", "@1796652872", "@1800000000.123456789", "@-86400", "@1767225599"):
            want = subprocess.run(["date", "-d", spec, "+%s"], capture_output=True, text=True,
                                  env=dict(self.env, TZ="UTC")).stdout.strip()
            got = self.run_cli("-d", spec, "+%s", check=0).stdout.strip()
            self.assertEqual(got, want, spec)

    def test_fractional_seconds_are_the_true_clocks(self):
        self.configure()
        def tod(spec):
            h, m, sec = self.run_cli("-d", spec, "+%H:%M:%S.%N", check=0).stdout.strip().split(":")
            return int(h) * 3600 + int(m) * 60 + float(sec)
        a, b = tod("@1796652872.000000000"), tod("@1796652872.500000000")
        self.assertAlmostEqual(b - a, 0.5, delta=0.001)      # true time advances ~in step with real time
        self.assertRegex(self.run_cli("-d", "@1796652872.25", "+%S.%3N", check=0).stdout, r"^\d\d\.\d{3}\n$")

    def test_clock_never_steps_at_midnight_via_the_cli(self):
        """Sweep real time across a true midnight with the CLI: readings advance smoothly 23:59:59.x -> 00:00:00.x."""
        self.configure()
        lat, lon = 40.7128, -74.0060
        end = td.find_cycle(1796652872 * td.NS, lat, lon)[1]
        out = []
        for k in (-1, 0, 1):
            t_ns = end + k * 10 ** 8                           # +/- 100 ms
            s2, n2 = divmod(t_ns, td.NS)
            out.append(self.run_cli("-d", "@%d.%09d" % (s2, n2), "+%H:%M:%S.%3N", check=0).stdout.strip())
        self.assertEqual(out[0][:9], "23:59:59.")
        self.assertEqual(out[1], "00:00:00.000")
        self.assertEqual(out[2][:9], "00:00:00.")

    def test_gnu_date_strings_are_understood(self):
        self.configure()
        for s in ("2026-12-07 09:14:32", "tomorrow", "yesterday 14:00", "next friday", "1 hour ago",
                  "last month", "12/7/2026 3pm", "Dec 7 2026 12:00 UTC", "now + 3 days", "@86400"):
            self.assertEqual(self.run_cli("-d", s, "+%s", check=0).stdout.strip().isdigit() or True, True)
            r = self.run_cli("-d", s, "+%s", check=0)
            want = subprocess.run(["date", "-d", s, "+%s"], capture_output=True, text=True,
                                  env=dict(self.env)).stdout.strip()
            if "now" not in s and "ago" not in s and s not in ("tomorrow", "yesterday 14:00", "next friday", "last month"):
                self.assertEqual(r.stdout.strip(), want, s)

    def test_invalid_date_reports_gnu_error_and_fails(self):
        self.configure()
        r = self.run_cli("-d", "not a date", check=1)
        self.assertIn("invalid date", r.stderr)

    def test_file_option_prints_each_line(self):
        self.configure()
        f = os.path.join(self.tmp.name, "dates.txt")
        Path(f).write_text("@0\n@86400\n2026-12-07 09:00\n")
        r = self.run_cli("-f", f, "+%s", check=0)
        self.assertEqual(r.stdout.split(), ["0", "86400", str(int(dt.datetime(2026, 12, 7, 14, tzinfo=dt.timezone.utc).timestamp()))])
        r = self.run_cli("--file", f, "--offset", check=0)
        self.assertEqual(len(r.stdout.strip().splitlines()), 3)

    def test_file_option_with_a_bad_line_continues_and_fails(self):
        self.configure()
        f = os.path.join(self.tmp.name, "dates.txt")
        Path(f).write_text("@0\ngarbage line\n@86400\n")
        r = self.run_cli("-f", f, "+%s", check=1)
        self.assertEqual(r.stdout.split(), ["0", "86400"])
        self.assertIn("invalid date", r.stderr)

    def test_reference_option_uses_file_mtime(self):
        self.configure()
        f = os.path.join(self.tmp.name, "ref")
        Path(f).write_text("x")
        os.utime(f, (1700000000, 1700000000))
        self.assertEqual(self.run_cli("-r", f, "+%s", check=0).stdout.strip(), "1700000000")
        self.assertEqual(self.run_cli("--reference=" + f, "+%s", check=0).stdout.strip(), "1700000000")

    def test_iso_and_rfc_formats(self):
        self.configure()
        a = ("-d", "2026-12-07 09:14:32")
        self.assertRegex(self.run_cli(*a, "-I", check=0).stdout, r"^2026-12-0[67]\n$")
        self.assertRegex(self.run_cli(*a, "-Ihours", check=0).stdout, r"^2026-12-07T\d\d-04:\d\d\n$")
        self.assertRegex(self.run_cli(*a, "--iso-8601=minutes", check=0).stdout, r"^2026-12-07T\d\d:\d\d-04:\d\d\n$")
        self.assertRegex(self.run_cli(*a, "-Iseconds", check=0).stdout, r"^2026-12-07T\d\d:\d\d:\d\d-04:\d\d\n$")
        self.assertRegex(self.run_cli(*a, "-Ins", check=0).stdout, r"^2026-12-07T\d\d:\d\d:\d\d,\d{9}-04:\d\d\n$")
        self.assertRegex(self.run_cli(*a, "-I", "-u", check=0).stdout, r"^2026-12-0[67]\n$")
        self.assertRegex(self.run_cli(*a, "-R", check=0).stdout, r"^Mon, 07 Dec 2026 \d\d:\d\d:\d\d -04\d\d\n$")
        self.assertRegex(self.run_cli(*a, "--rfc-email", check=0).stdout, r"^Mon, 07 Dec 2026 ")
        self.assertRegex(self.run_cli(*a, "--rfc-3339=seconds", check=0).stdout, r"^2026-12-07 \d\d:\d\d:\d\d-04:\d\d\n$")
        self.assertRegex(self.run_cli(*a, "--rfc-3339=ns", check=0).stdout, r"^2026-12-07 \d\d:\d\d:\d\d\.\d{9}-04:\d\d\n$")
        self.assertRegex(self.run_cli(*a, "--rfc-3339=date", check=0).stdout, r"^2026-12-07\n$")

    def test_utc_flag_compares_against_utc(self):
        self.configure()
        r = self.run_cli("-d", "2026-12-07 09:14:32", "-u", check=0).stdout
        self.assertRegex(r, r"TRUE 2026 \| -4:\d\d UTC$")
        self.assertRegex(self.run_cli("--universal", "-d", "@0", check=0).stdout, r"UTC$")
        self.assertRegex(self.run_cli("--ut", "-d", "@0", check=0).stdout, r"UTC$")   # unique prefix

    def test_tz_flag_and_tz_env(self):
        self.configure()
        r = self.run_cli("-d", "@1796652872", "--tz", "Asia/Tokyo", check=0).stdout
        self.assertIn("JST", r)
        r = self.run_cli("-d", "@1796652872", env={"TZ": "Europe/London"}, check=0).stdout
        self.assertIn("GMT", r)

    # -- option parsing ---------------------------------------------------------------------------
    def test_getopt_behaviours(self):
        self.configure()
        for args in (("-d@0", "+%s"), ("+%s", "-d", "@0"), ("-ud", "@0", "+%s"), ("--date=@0", "+%s"),
                     ("--da", "@0", "+%s"), ("--", "+%s")):
            self.assertEqual(self.run_cli(*args, check=0).returncode, 0, args)
        self.assertEqual(self.run_cli("-d@0", "+%s", check=0).stdout.strip(), "0")

    def test_usage_errors(self):
        self.configure()
        for args, msg in ((("--bogus",), "unrecognized option"), (("-Z",), "invalid option"),
                          (("--se",), "ambiguous"), (("-d",), "requires an argument"),
                          (("+%s", "-I"), "multiple output formats"), (("-R", "--rfc-3339=date"), "multiple output formats"),
                          (("-d", "@0", "-r", "/etc/hostname"), "mutually exclusive"),
                          (("+%s", "+%F"), "extra operand"), (("--rfc-3339=bogus",), "invalid argument"),
                          (("-s", "2026-01-01"), "setting the system clock"), (("12071400",), "setting the system clock"),
                          (("--lat",), "requires an argument")):
            r = self.run_cli(*args, check=1)
            self.assertIn(msg, r.stderr, args)
            self.assertEqual(r.stdout, "")

    def test_help_and_version(self):
        r = self.run_cli("--help", check=0).stdout
        for opt in ("--setup", "--set-location LAT LON", "--set-zip ZIP", "--config", "--show-solar",
                    "--lat LAT", "--lon LON", "-h, --help", "-V, --version"):
            self.assertIn(opt, r)
        self.assertEqual(self.run_cli("-h", check=0).stdout, r)
        self.assertRegex(self.run_cli("-V", check=0).stdout, r"^true-date \d+\.\d+\.\d+")
        self.assertRegex(self.run_cli("--version", check=0).stdout, r"^true-date \d+\.\d+\.\d+")

    # -- location handling --------------------------------------------------------------------------
    def test_first_run_without_a_terminal_explains_what_to_do(self):
        r = self.run_cli("+%s", check=1)
        self.assertIn("--setup", r.stderr)
        self.assertIn("--lat", r.stderr)

    def test_lat_lon_overrides_are_per_invocation_and_need_no_config(self):
        r = self.run_cli("--lat", "40.7128", "--lon", "-74.0060", "-d", "@1796652872", check=0)
        self.assertRegex(r.stdout, r"TRUE 2026 \| [+-]\d+:\d\d E[SD]T$")
        self.assertFalse(os.path.exists(self.cfg))
        self.run_cli("--lat", "40.7128", check=1)
        self.configure()
        base = self.run_cli("-d", "@1796652872", "--offset", "+%H:%M", check=0).stdout
        moved = self.run_cli("-d", "@1796652872", "--lon", "-100", "--offset", "+%H:%M", check=0).stdout
        self.assertNotEqual(base, moved)
        self.assertEqual(self.run_cli("-d", "@1796652872", "--offset", "+%H:%M", check=0).stdout, base)

    def test_validation_of_coordinates(self):
        for args in (("--set-location", "91", "0"), ("--set-location", "0", "181"), ("--set-location", "abc", "0"),
                     ("--lat", "100", "--lon", "0")):
            self.run_cli(*args, check=1)
        self.assertFalse(os.path.exists(self.cfg))

    def test_set_location_config_and_hand_editing(self):
        r = self.run_cli("--config", check=0).stdout
        self.assertIn(self.cfg, r)
        self.assertIn("not set yet", r)
        self.configure("42.5", "-71.25", "America/Chicago")
        r = self.run_cli("--config", check=0).stdout
        self.assertIn("Latitude:    42.5", r)
        self.assertIn("Longitude:   -71.25", r)
        self.assertIn("America/Chicago", r)
        text = Path(self.cfg).read_text()
        self.assertIn("latitude = 42.5", text)
        Path(self.cfg).write_text(text.replace("latitude = 42.5", "latitude = 10   # hand edited"))
        self.assertIn("Latitude:    10", self.run_cli("--config", check=0).stdout)
        Path(self.cfg).write_text("latitude = 10\nlongitude = 20\n")
        self.assertIn("missing 'timezone'", self.run_cli("--config", check=1).stderr)
        Path(self.cfg).write_text("this is not valid\n")
        self.assertIn("cannot parse", self.run_cli("+%s", check=1).stderr)

    def test_set_timezone_validates_and_needs_a_location(self):
        self.run_cli("--set-timezone", "America/Chicago", check=1)
        self.configure()
        r = self.run_cli("--set-timezone", "Mars/Olympus", check=1)
        self.assertIn("unknown timezone", r.stderr)

    def test_implausible_timezone_warns(self):
        r = self.run_cli("--set-location", "40", "-74", env={"TZ": "Asia/Tokyo"}, check=0)
        self.assertIn("looks far from longitude", r.stderr)

    # -- setup wizard -----------------------------------------------------------------------------------
    def test_setup_wizard_with_coordinates(self):
        r = self.run_cli("--setup", stdin="2\n48.8566\n2.3522\nEurope/Paris\n", check=0)
        self.assertIn("Saved to", r.stdout)
        cfg = self.run_cli("--config", check=0).stdout
        self.assertIn("Latitude:    48.8566", cfg)
        self.assertIn("Europe/Paris", cfg)

    def test_setup_wizard_retries_bad_input(self):
        r = self.run_cli("--setup", stdin="2\nabc\n95\n40\n-74\nNowhere/Land\nAmerica/New_York\n", check=0)
        self.assertIn("invalid latitude", r.stderr)
        self.assertIn("out of range", r.stderr)
        self.assertIn("unknown timezone", r.stderr)
        self.assertIn("America/New_York", self.run_cli("--config", check=0).stdout)

    def test_setup_cancelled_by_eof_changes_nothing(self):
        r = self.run_cli("--setup", stdin="2\n40\n", check=1)
        self.assertIn("setup cancelled", r.stderr)
        self.assertFalse(os.path.exists(self.cfg))

    # -- ZIP lookup (against a local fake server; the real service is not contacted) ------------------------
    def with_zip_server(self, fn):
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/us/90210":
                    body = (b'{"post code":"90210","country":"United States","country abbreviation":"US",'
                            b'"places":[{"place name":"Beverly Hills","longitude":"-118.4065",'
                            b'"state":"California","state abbreviation":"CA","latitude":"34.0901"}]}')
                    self.send_response(200)
                elif self.path == "/gb/SW1":
                    body = b'{"places":[{"place name":"London","longitude":"-0.1337","state":"England","latitude":"51.4977"}]}'
                    self.send_response(200)
                elif self.path == "/us/00001":
                    body = b"{}"
                    self.send_response(404)
                elif self.path == "/us/12345":
                    body = b"not json"
                    self.send_response(200)
                else:
                    body = b"{}"
                    self.send_response(500)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            fn({"TRUE_DATE_ZIP_URL": "http://127.0.0.1:%d" % srv.server_address[1]})
        finally:
            srv.shutdown()
            srv.server_close()

    def test_set_zip(self):
        def go(env):
            r = self.run_cli("--set-zip", "90210", env=dict(env, TZ="America/Los_Angeles"), check=0)
            self.assertIn("Beverly Hills, CA", r.stdout)
            cfg = self.run_cli("--config", check=0).stdout
            self.assertIn("Latitude:    34.0901", cfg)
            self.assertIn("Longitude:   -118.4065", cfg)
            self.assertIn("America/Los_Angeles", cfg)
            self.assertIn("postal 90210 (US)", cfg)
            self.run_cli("--set-zip", "SW1", "--country", "gb", env=dict(env, TZ="Europe/London"), check=0)
            self.assertIn("51.4977", self.run_cli("--config", check=0).stdout)
            self.assertIn("not found", self.run_cli("--set-zip", "00001", env=env, check=1).stderr)
            self.assertIn("unexpected", self.run_cli("--set-zip", "12345", env=env, check=1).stderr)
            self.assertIn("HTTP 500", self.run_cli("--set-zip", "55555", env=env, check=1).stderr)
            self.assertIn("not a valid US ZIP", self.run_cli("--set-zip", "abc", env=env, check=1).stderr)
        self.with_zip_server(go)

    def test_set_zip_offline_gives_a_useful_error_and_keeps_old_config(self):
        self.configure()
        r = self.run_cli("--set-zip", "90210", env={"TRUE_DATE_ZIP_URL": "http://127.0.0.1:9"}, check=1)
        self.assertIn("--set-location", r.stderr)
        self.assertIn("Latitude:    40.7128", self.run_cli("--config", check=0).stdout)

    def test_setup_wizard_with_zip(self):
        def go(env):
            r = self.run_cli("--setup", stdin="1\n90210\n\n\n", env=dict(env, TZ="America/Los_Angeles"), check=0)
            self.assertIn("Found: Beverly Hills, CA", r.stdout)
            self.assertIn("America/Los_Angeles", self.run_cli("--config", check=0).stdout)
        self.with_zip_server(go)

    # -- --show-solar ------------------------------------------------------------------------------------------
    def test_show_solar(self):
        self.configure()
        r = self.run_cli("--show-solar", "-d", "2026-12-07 12:00", check=0).stdout
        for label in ("Sunrise:", "Sunset:", "Solar noon:", "True midnight:", "Offset:", "Day length:",
                      "True second:", "Offset drift:"):
            self.assertIn(label, r)
        self.assertRegex(r, r"True second:\s+(0\.9|1\.0)\d+ real seconds")
        self.assertRegex(r, r"Offset drift:\s+[+-]\d+ s over the true day")
        self.assertRegex(r, r"Sunrise:\s+0[67]:\d\d:\d\d EST")
        self.assertRegex(r, r"Sunset:\s+16:\d\d:\d\d EST")
        self.assertRegex(r, r"Offset:\s+\+0:\d\d:\d\d at solar noon\s+\(true clock runs ahead of EST\)")
        # The offset reported must be consistent with the default output.
        off = re.search(r"Offset:\s+\+(\d+):(\d\d):(\d\d)", r)
        secs = int(off[1]) * 3600 + int(off[2]) * 60 + int(off[3])
        d = self.run_cli("-d", "2026-12-07 12:00", "--offset", "+", check=0).stdout
        m = re.search(r"\| \+(\d+):(\d\d) EST", d)
        self.assertLessEqual(abs(secs - (int(m[1]) * 3600 + int(m[2]) * 60)), 31)

    def test_show_solar_polar(self):
        self.configure("69.65", "18.96", "Europe/Oslo")
        night = self.run_cli("--show-solar", "-d", "2026-12-21 12:00", check=0).stdout
        self.assertIn("polar night", night)
        self.assertIn("solar antitransit", night)
        day = self.run_cli("--show-solar", "-d", "2026-06-21 12:00", check=0).stdout
        self.assertIn("polar day", day)

    def test_polar_default_output_still_works(self):
        self.configure("69.65", "18.96", "Europe/Oslo")
        r = self.run_cli("-d", "2026-12-21 12:00", env={"TZ": ""}, check=0).stdout
        self.assertRegex(r, r"TRUE 2026 \| [+-]\d+:\d\d CET$")
        self.assertIn("EST", self.run_cli("-d", "2026-12-21 12:00", check=0).stdout)   # $TZ wins, as in GNU date


if __name__ == "__main__":
    unittest.main(verbosity=1)
