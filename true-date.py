#!/usr/bin/env python3
"""true-date - GNU `date`, but on a "true midnight" clock.

0:00 on the true clock is the exact midpoint between a sunset and the next
sunrise at your location. Seconds are ordinary seconds. The clock steps once
per day: at each true midnight it re-anchors to 0:00:00 (skipping or repeating
a few seconds, since days between true midnights are not exactly 24 h long).

Everything is computed offline from latitude/longitude. Dates are parsed by
the system's GNU `date`, so -d/-f/-r accept exactly what `date` accepts.
Single file, standard library only, Python 3.9+.
"""

import datetime as dt
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from types import SimpleNamespace
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

__version__ = "1.0.0"
PROG = "true-date"

DAY = 86400
RAD = math.pi / 180.0
SUN_ALTITUDE_DEG = -0.833          # upper limb at the horizon, with refraction
EPOCH = dt.datetime(1970, 1, 1)
ZIP_API = "https://api.zippopotam.us"


class UserError(Exception):
    """A problem to report as 'true-date: message' with exit status 1."""


class UsageError(Exception):
    """A bad command line; also followed by a hint to try --help."""


# =============================================================================
# Solar engine (NOAA solar equations; offline; seconds-level accuracy)
# Longitudes are degrees EAST-positive; times are Unix seconds (UTC).
# =============================================================================

def solar_position(t):
    """-> (declination in radians, equation of time in minutes) at Unix time t."""
    jd = t / DAY + 2440587.5
    c = (jd - 2451545.0) / 36525.0
    l0 = (280.46646 + c * (36000.76983 + c * 0.0003032)) % 360
    m = 357.52911 + c * (35999.05029 - 0.0001537 * c)
    e = 0.016708634 - c * (0.000042037 + 0.0000001267 * c)
    mr = m * RAD
    ctr = (math.sin(mr) * (1.914602 - c * (0.004817 + 0.000014 * c))
           + math.sin(2 * mr) * (0.019993 - 0.000101 * c)
           + math.sin(3 * mr) * 0.000289)
    omega = (125.04 - 1934.136 * c) * RAD
    app_long = l0 + ctr - 0.00569 - 0.00478 * math.sin(omega)
    mean_obl = 23 + (26 + (21.448 - c * (46.815 + c * (0.00059 - c * 0.001813))) / 60) / 60
    obl = mean_obl + 0.00256 * math.cos(omega)
    decl = math.asin(math.sin(obl * RAD) * math.sin(app_long * RAD))
    y = math.tan(obl * RAD / 2) ** 2
    l0r = l0 * RAD
    eq = (y * math.sin(2 * l0r) - 2 * e * math.sin(mr)
          + 4 * e * y * math.sin(mr) * math.cos(2 * l0r)
          - 0.5 * y * y * math.sin(4 * l0r) - 1.25 * e * e * math.sin(2 * mr))
    return decl, eq / RAD * 4


def _horizon_crossing(base, noon, lat, lon, sign):
    """Sunrise (sign=-1) or sunset (sign=+1) of solar day `base`; None if none."""
    phi = max(-89.9, min(89.9, lat)) * RAD
    sin_h0 = math.sin(SUN_ALTITUDE_DEG * RAD)
    t = noon
    iterations = 6
    for i in range(iterations):
        decl, eq = solar_position(t)
        cos_h = (sin_h0 - math.sin(phi) * math.sin(decl)) / (math.cos(phi) * math.cos(decl))
        if cos_h > 1 or cos_h < -1:
            # Near the polar boundary the declination at the event itself can
            # differ from the one at noon; only the last pass may say "none".
            if i == iterations - 1:
                return None
            cos_h = 1.0 if cos_h > 1 else -1.0
        hour_angle = math.degrees(math.acos(cos_h))
        t = base + (720 - 4 * lon + sign * 4 * hour_angle - eq) * 60
    return t


def solar_day(k, lat, lon):
    """Solar day k = the one whose solar noon falls in the 24 h after UTC
    midnight of day number k. -> dict(noon, rise, set); rise/set may be None."""
    base = k * DAY
    noon = base + (720 - 4 * lon) * 60
    for _ in range(3):
        noon = base + (720 - 4 * lon - solar_position(noon)[1]) * 60
    return {"noon": noon,
            "rise": _horizon_crossing(base, noon, lat, lon, -1),
            "set": _horizon_crossing(base, noon, lat, lon, +1)}


def antitransit(k, lat, lon):
    """The Sun's lowest point (solar antitransit) following solar noon k."""
    base = k * DAY
    t = base + (1440 - 4 * lon) * 60
    for _ in range(3):
        t = base + (1440 - 4 * lon - solar_position(t)[1]) * 60
    return t


def _round_sec(x):
    return int(math.floor(x + 0.5))


def midnights_around(sec, lat, lon):
    """Sorted true midnights around `sec` as [(unix_sec_int, fallback_bool)].
    Normal case: midpoint of sunset and the next sunrise. If the Sun doesn't
    set or rise (polar day/night): the solar antitransit instead."""
    idx = math.floor(sec / DAY)
    days = [(k, solar_day(k, lat, lon)) for k in range(idx - 2, idx + 3)]
    out = []
    for (ka, a), (_, b) in zip(days, days[1:]):
        if a["set"] is not None and b["rise"] is not None:
            out.append((_round_sec((a["set"] + b["rise"]) / 2), False))
        else:
            out.append((_round_sec(antitransit(ka, lat, lon)), True))
    return out


def find_cycle(sec, lat, lon):
    """The true day containing integer second `sec`: (start, end, start_fb, end_fb)."""
    mids = midnights_around(sec, lat, lon)
    for (a, fa), (b, fb) in zip(mids, mids[1:]):
        if a <= sec < b:
            return a, b, fa, fb
    start = (sec // DAY) * DAY                        # unreachable in practice
    return start, start + DAY, True, True


# =============================================================================
# The true clock
# =============================================================================

def true_clock(sec, nsec, lat, lon, tz):
    """Map a real instant (unix `sec` + `nsec`) to true-clock wall fields.

    elapsed = real seconds since the last true midnight (so seconds are
    standard length). The calendar date is the civil date of the middle of
    that true day, so it rolls over at true midnight. If a true day runs a few
    seconds past 24 h, the surplus shows as 00:00:0x of the next date, then the
    clock re-anchors (the daily step)."""
    start, end, fb_s, fb_e = find_cycle(sec, lat, lon)
    mid = (start + end) // 2
    date = dt.datetime.fromtimestamp(mid, tz).date()
    elapsed = sec - start
    if elapsed >= DAY:
        elapsed -= DAY
        date += dt.timedelta(days=1)
    naive = dt.datetime.combine(date, dt.time()) + dt.timedelta(seconds=elapsed)

    utc_naive = EPOCH + dt.timedelta(seconds=sec)
    civil = dt.datetime.fromtimestamp(sec, tz)
    civil_naive = civil.replace(tzinfo=None)
    utc_offset = int(round((naive - utc_naive).total_seconds()))
    diff = (naive - civil_naive).total_seconds()
    civil_offset = int(round(((diff + DAY / 2) % DAY) - DAY / 2))   # in [-12h, +12h)
    return SimpleNamespace(naive=naive, nsec=nsec, epoch=sec,
                           utc_offset=utc_offset, civil_offset=civil_offset,
                           zone_abbr=civil.tzname() or "", start=start, end=end,
                           fallback=fb_s or fb_e)


# =============================================================================
# GNU-compatible strftime (C-locale names, like `LC_ALL=C date`)
# =============================================================================

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]

COMPOSITE = {"c": "%a %b %e %H:%M:%S %Y", "D": "%m/%d/%y", "F": "%Y-%m-%d",
             "T": "%H:%M:%S", "R": "%H:%M", "r": "%I:%M:%S %p",
             "x": "%m/%d/%y", "X": "%H:%M:%S"}


def make_fields(naive, nsec, utc_offset, zone, epoch):
    iso = naive.isocalendar()
    return SimpleNamespace(
        year=naive.year, mon=naive.month, day=naive.day, hour=naive.hour,
        min=naive.minute, sec=naive.second, nsec=nsec,
        wday=(naive.weekday() + 1) % 7, yday=naive.timetuple().tm_yday - 1,
        iso_year=iso[0], iso_week=iso[1], iso_wday=iso[2],
        utc_offset=utc_offset, zone=zone, epoch=epoch)


def _num(value, digits, default_pad, pad, width):
    if pad == "-":
        return str(value)
    ch = " " if pad == "_" else "0" if pad == "0" else default_pad
    w = width if width is not None else digits
    body = str(abs(value))
    if ch == "0":
        sign = "-" if value < 0 else ""
        return sign + body.rjust(w - len(sign), "0")
    return (("-" if value < 0 else "") + body).rjust(w, " ")


def _text(s, pad, width, upper=False, lower=False):
    if upper:
        s = s.upper()
    if lower:
        s = s.lower()
    if pad == "-" or width is None or len(s) >= width:
        return s
    return s.rjust(width, "0" if pad == "0" else " ")


def _zone_offset(offset, colons, pad, width):
    """%z, %:z, %::z, %:::z with GNU's flag/width behaviour."""
    sign = "-" if offset < 0 else "+"
    a = abs(offset)
    hh, mm, ss = a // 3600, (a % 3600) // 60, a % 60
    if colons == 0:                              # numeric +hhmm (sign counts toward width)
        val = str(hh * 100 + mm)
        if pad == "-":
            return sign + val
        w = width if width is not None else 5
        if pad == "_":
            return (sign + val).rjust(w, " ")
        return sign + val.rjust(max(w - 1, 0), "0")
    if colons == 1:
        rest = ":%02d" % mm
    elif colons == 2:
        rest = ":%02d:%02d" % (mm, ss)
    else:                                        # %:::z -> shortest exact form
        rest = (":%02d" % mm if (mm or ss) else "") + (":%02d" % ss if ss else "")
    if pad == "-":
        return sign + str(hh) + rest
    if pad == "_":
        natural = len(sign + "%02d" % hh + rest)
        return (sign + str(hh) + rest).rjust(width if width is not None else natural, " ")
    digits = max(1, width - 1 - len(rest)) if width is not None else 2
    return sign + str(hh).rjust(digits, "0") + rest


def gnu_strftime(fmt, f):
    out = []
    i, n = 0, len(fmt)
    while i < n:
        ch = fmt[i]
        if ch != "%":
            out.append(ch)
            i += 1
            continue
        j = i + 1
        pad = None
        upper = swap = False
        while j < n and fmt[j] in "_-0^#":
            if fmt[j] in "_-0":
                pad = fmt[j]
            elif fmt[j] == "^":
                upper = True
            else:
                swap = True
            j += 1
        w_start = j
        while j < n and fmt[j].isdigit():
            j += 1
        width = int(fmt[w_start:j]) if j > w_start else None
        while j < n and fmt[j] in "EO":
            j += 1
        colons = 0
        while j < n and fmt[j] == ":":
            colons += 1
            j += 1
        if j >= n:                               # lone/trailing '%...' -> literal
            out.append(fmt[i:])
            break
        d = fmt[j]
        raw = fmt[i:j + 1]
        if colons and (d != "z" or colons > 3):
            out.append(raw)
            i = j + 1
            continue

        hour12 = f.hour % 12 or 12
        s = None
        if d == "%":
            s = "%"
        elif d == "n":
            s = "\n"
        elif d == "t":
            s = "\t"
        elif d == "D":
            # GNU quirk: a - or _ flag on %D reaches its %y.
            inner = "%m/%d/%" + (pad if pad in ("-", "_") else "") + "y"
            s = _text(gnu_strftime(inner, f), pad, width, upper=upper)
        elif d in COMPOSITE:
            s = _text(gnu_strftime(COMPOSITE[d], f), pad, width, upper=upper)
        elif d in "aA":
            name = WEEKDAYS[f.wday]
            s = _text(name[:3] if d == "a" else name, pad, width, upper=upper or swap)
        elif d in "bBh":
            name = MONTHS[f.mon - 1]
            s = _text(name[:3] if d in "bh" else name, pad, width, upper=upper or swap)
        elif d == "p":
            s = _text("AM" if f.hour < 12 else "PM", pad, width, upper=upper, lower=swap)
        elif d == "P":
            s = _text("am" if f.hour < 12 else "pm", pad, width)
        elif d == "Z":
            s = _text(f.zone, pad, width, upper=upper, lower=swap)
        elif d == "z":
            s = _zone_offset(f.utc_offset, colons, pad, width)
        elif d == "Y":
            s = _num(f.year, 4, "0", pad, width)
        elif d == "C":
            s = _num(f.year // 100, 2, "0", pad, width)
        elif d == "y":
            s = _num(f.year % 100, 2, "0", pad, width)
        elif d == "G":
            s = _num(f.iso_year, 4, "0", pad, width)
        elif d == "g":
            s = _num(f.iso_year % 100, 2, "0", pad, width)
        elif d == "m":
            s = _num(f.mon, 2, "0", pad, width)
        elif d == "d":
            s = _num(f.day, 2, "0", pad, width)
        elif d == "e":
            s = _num(f.day, 2, " ", pad, width)
        elif d == "H":
            s = _num(f.hour, 2, "0", pad, width)
        elif d == "k":
            s = _num(f.hour, 2, " ", pad, width)
        elif d == "I":
            s = _num(hour12, 2, "0", pad, width)
        elif d == "l":
            s = _num(hour12, 2, " ", pad, width)
        elif d == "M":
            s = _num(f.min, 2, "0", pad, width)
        elif d == "S":
            s = _num(f.sec, 2, "0", pad, width)
        elif d == "j":
            s = _num(f.yday + 1, 3, "0", pad, width)
        elif d == "u":
            s = _num(f.iso_wday, 1, "0", pad, width)
        elif d == "w":
            s = _num(f.wday, 1, "0", pad, width)
        elif d == "U":
            s = _num((f.yday + 7 - f.wday) // 7, 2, "0", pad, width)
        elif d == "W":
            s = _num((f.yday + 7 - (f.wday + 6) % 7) // 7, 2, "0", pad, width)
        elif d == "V":
            s = _num(f.iso_week, 2, "0", pad, width)
        elif d == "s":
            s = _num(f.epoch, 1, "0", pad, width)
        elif d == "N":
            # Width < 9 truncates; width > 9 extends on the right. '-' (with a width)
            # strips trailing zeros; '_' turns them into trailing spaces.
            digits = width if width is not None else 9
            s9 = "%09d" % f.nsec
            if pad == "-" and width is not None:
                s = (s9[:digits] if digits <= 9 else s9).rstrip("0") or "0"
            elif pad == "_":
                s = ((s9[:digits] if digits <= 9 else s9).rstrip("0") or "0").ljust(digits, " ")
            else:
                s = s9[:digits] if digits <= 9 else s9.ljust(digits, "0")
        if d == "%" and (pad or width is not None or upper or swap):
            # GNU prints "%" with flags/width as its raw text, padded to width + 1.
            padn = (width - len(raw) + 1) if (width is not None and pad != "-") else 0
            s = (("0" if pad == "0" else " ") * max(padn, 0)) + raw
        if s is None:                            # unknown directive: GNU prints it verbatim
            padn = (width - len(raw)) if (width is not None and pad != "-") else 0
            s = (("0" if pad == "0" else " ") * max(padn, 0)) + raw
        out.append(s)
        i = j + 1
    return "".join(out)


# =============================================================================
# Config file
# =============================================================================

def config_path():
    override = os.environ.get("TRUE_DATE_CONFIG")
    if override:
        return override
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "true-date", "config.toml")


def read_config(path):
    """-> dict, or None if the file doesn't exist. Understands the small TOML
    subset this tool writes (key = "string" | number, # comments)."""
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except FileNotFoundError:
        return None
    except OSError as e:
        raise UserError("cannot read config %s: %s" % (path, e.strerror or e))
    cfg = {}
    for no, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r'^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$', line)
        if not m:
            raise UserError("%s:%d: cannot parse line: %s" % (path, no, line))
        key, raw = m.group(1), m.group(2).strip()
        if raw.startswith('"'):
            sm = re.match(r'^"((?:\\.|[^"\\])*)"\s*(?:#.*)?$', raw)
            if not sm:
                raise UserError("%s:%d: unterminated string" % (path, no))
            cfg[key] = re.sub(r'\\(.)', r'\1', sm.group(1))
        else:
            raw = re.sub(r'\s+#.*$', '', raw)
            try:
                cfg[key] = float(raw)
            except ValueError:
                raise UserError("%s:%d: bad value for '%s': %s" % (path, no, key, raw))
    return cfg


def _q(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def write_config(path, cfg):
    lines = [
        "# true-date configuration. Edit by hand or use:",
        "#   true-date --set-location LAT LON | --set-zip ZIP | --set-timezone ZONE | --setup",
        "",
        "# Degrees. Latitude: north is positive. Longitude: east is positive (west is negative).",
        "latitude = %s" % repr(float(cfg["latitude"])),
        "longitude = %s" % repr(float(cfg["longitude"])),
        "",
        "# IANA timezone of your location. The offset shown after '|' is measured against",
        "# civil time in this zone, and it is the zone the date is judged in.",
        "timezone = %s" % _q(cfg["timezone"]),
        "",
        "# Informational only (how the location was chosen).",
        "place = %s" % _q(cfg.get("place", "")),
        "source = %s" % _q(cfg.get("source", "manual")),
        "",
    ]
    d = os.path.dirname(path)
    try:
        if d:
            os.makedirs(d, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
        os.replace(tmp, path)
    except OSError as e:
        raise UserError("cannot write config %s: %s" % (path, e.strerror or e))


def parse_coord(text, what, lo, hi):
    try:
        v = float(str(text).replace(",", "."))
    except ValueError:
        raise UserError("invalid %s '%s' (expected a number)" % (what, text))
    if not (lo <= v <= hi) or math.isnan(v):
        raise UserError("%s %s is out of range (%g to %g)" % (what, text, lo, hi))
    return v


def validate_config(cfg, path):
    for key in ("latitude", "longitude", "timezone"):
        if key not in cfg:
            raise UserError("%s: missing '%s'. Run '%s --setup' to fix it." % (path, key, PROG))
    if isinstance(cfg["latitude"], str) or isinstance(cfg["longitude"], str):
        raise UserError("%s: latitude/longitude must be numbers" % path)
    parse_coord(cfg["latitude"], "latitude", -90, 90)
    parse_coord(cfg["longitude"], "longitude", -180, 180)
    get_zone(cfg["timezone"])


def get_zone(name):
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise UserError("unknown timezone '%s' (use an IANA name such as America/New_York)" % name)


def system_timezone_name():
    tz = os.environ.get("TZ")
    if tz:
        tz = tz.lstrip(":")
        try:
            ZoneInfo(tz)
            return tz
        except Exception:
            pass
    try:
        link = os.readlink("/etc/localtime")
        if "zoneinfo/" in link:
            name = link.split("zoneinfo/", 1)[1]
            ZoneInfo(name)
            return name
    except Exception:
        pass
    try:
        with open("/etc/timezone", encoding="utf-8") as fh:
            name = fh.read().strip()
        ZoneInfo(name)
        return name
    except Exception:
        pass
    return "UTC"


def tz_longitude_warning(lat, lon, tzname):
    """A hint if the timezone looks implausible for the longitude."""
    try:
        off = dt.datetime.now(ZoneInfo(tzname)).utcoffset().total_seconds() / 3600
    except Exception:
        return None
    if abs(off - lon / 15.0) > 4.0:
        return ("warning: timezone %s (UTC%+g) looks far from longitude %g. "
                "Fix it with: %s --set-timezone ZONE" % (tzname, off, lon, PROG))
    return None


# =============================================================================
# ZIP / postal code lookup (the only network use; explicit, one-time, optional)
# =============================================================================

def lookup_zip(code, country="US"):
    country = country.strip().lower()
    code = code.strip()
    if country == "us":
        m = re.match(r"^(\d{5})(?:-\d{4})?$", code)
        if not m:
            raise UserError("'%s' is not a valid US ZIP code (expected 5 digits)" % code)
        code = m.group(1)
    base = os.environ.get("TRUE_DATE_ZIP_URL", ZIP_API).rstrip("/")
    url = "%s/%s/%s" % (base, urllib.parse.quote(country), urllib.parse.quote(code))
    req = urllib.request.Request(url, headers={"Accept": "application/json",
                                               "User-Agent": "%s/%s" % (PROG, __version__)})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise UserError("postal code '%s' (%s) was not found" % (code, country.upper()))
        raise UserError("lookup failed (HTTP %d). Use --set-location LAT LON instead." % e.code)
    except (urllib.error.URLError, OSError, ValueError):
        raise UserError("lookup failed. Check your internet connection, or use "
                        "--set-location LAT LON (works offline).")
    try:
        data = json.loads(body.decode("utf-8"))
        place = data["places"][0]
        lat, lon = float(place["latitude"]), float(place["longitude"])
        region = place.get("state abbreviation") or place.get("state") or ""
        name = place["place name"] + (", " + region if region else "")
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        raise UserError("the lookup service returned something unexpected. "
                        "Use --set-location LAT LON instead.")
    return lat, lon, name, code


# =============================================================================
# Saving a location; interactive setup
# =============================================================================

def save_location(path, lat, lon, tzname, place, source):
    cfg = {"latitude": lat, "longitude": lon, "timezone": tzname,
           "place": place, "source": source}
    write_config(path, cfg)
    print("Saved to %s" % path)
    print("  location: %s, %s%s" % (_fmt_coord(lat), _fmt_coord(lon), "  (%s)" % place if place else ""))
    print("  timezone: %s" % tzname)
    w = tz_longitude_warning(lat, lon, tzname)
    if w:
        print(w, file=sys.stderr)


def _fmt_coord(v):
    return ("%.4f" % v).rstrip("0").rstrip(".") if v != int(v) else "%d" % int(v)


def _existing_tz(path):
    try:
        cfg = read_config(path)
        if cfg and "timezone" in cfg:
            get_zone(cfg["timezone"])
            return cfg["timezone"]
    except UserError:
        pass
    return system_timezone_name()


def ask(prompt, default=None):
    suffix = " [%s]" % default if default else ""
    try:
        reply = input("%s%s: " % (prompt, suffix)).strip()
    except (EOFError, KeyboardInterrupt):
        print(file=sys.stderr)
        raise UserError("setup cancelled")
    return reply or (default or "")


def run_setup(path):
    print("%s setup" % PROG)
    print("-" * (len(PROG) + 6))
    print("%s needs your location to work out sunrise and sunset. Everything is" % PROG)
    print("calculated offline; the only network use is an optional one-time ZIP lookup.")
    print()
    print("How would you like to give your location?")
    print("  1) ZIP / postal code   (one-time online lookup)")
    print("  2) Latitude and longitude")
    while True:
        choice = ask("Choice", "1")
        if choice in ("1", "2"):
            break
        print("Please enter 1 or 2.")

    lat = lon = None
    place, source = "", "manual"
    while lat is None:
        try:
            if choice == "1":
                code = ask("ZIP / postal code")
                country = ask("Country code", "US")
                lat, lon, place, code = lookup_zip(code, country)
                source = "postal %s (%s)" % (code, country.upper())
                print("Found: %s  (%s, %s)" % (place, _fmt_coord(lat), _fmt_coord(lon)))
            else:
                print("Latitude: north is positive. Longitude: east is positive (west is negative).")
                lat = parse_coord(ask("Latitude"), "latitude", -90, 90)
                lon = parse_coord(ask("Longitude"), "longitude", -180, 180)
        except UserError as e:
            if str(e) == "setup cancelled":
                raise
            print("%s: %s" % (PROG, e), file=sys.stderr)
            lat = lon = None
            if choice == "1":
                again = ask("Try again (t), or enter coordinates instead (c)", "t").lower()
                if again.startswith("c"):
                    choice = "2"

    default_tz = _existing_tz(path)
    while True:
        tzname = ask("Timezone of this location", default_tz)
        try:
            get_zone(tzname)
            break
        except UserError as e:
            print("%s: %s" % (PROG, e), file=sys.stderr)
    print()
    save_location(path, lat, lon, tzname, place, source)
    print()
    print("Try it:  %s" % PROG)
    print("Details: %s --show-solar" % PROG)


# =============================================================================
# Command line (GNU getopt-style: bundling, abbreviations, permutation, --)
# =============================================================================

LONG_OPTS = {
    # name: (key, arity)  arity: 0 none, 1 required, "opt" optional via '=', 2 two args
    "date": ("date", 1), "debug": ("debug", 0), "file": ("file", 1),
    "iso-8601": ("iso", "opt"), "rfc-email": ("rfc_email", 0),
    "rfc-822": ("rfc_email", 0), "rfc-2822": ("rfc_email", 0),
    "rfc-3339": ("rfc3339", 1), "reference": ("reference", 1), "set": ("set", 1),
    "utc": ("utc", 0), "universal": ("utc", 0), "help": ("help", 0), "version": ("version", 0),
    "setup": ("setup", 0), "set-location": ("set_location", 2), "set-zip": ("set_zip", 1),
    "set-timezone": ("set_timezone", 1), "config": ("show_config", 0),
    "show-solar": ("show_solar", 0), "lat": ("lat", 1), "lon": ("lon", 1),
    "tz": ("tz", 1), "country": ("country", 1),
    "offset": ("offset", 0), "no-offset": ("no_offset", 0),
}
SHORT_REQ = {"d": "date", "f": "file", "r": "reference", "s": "set"}
SHORT_FLAG = {"R": "rfc_email", "u": "utc", "h": "help", "V": "version"}


def parse_args(argv):
    o = SimpleNamespace(date=None, debug=False, file=None, iso=None, rfc_email=False,
                        rfc3339=None, reference=None, set=None, utc=False, help=False,
                        version=False, setup=False, set_location=None, set_zip=None,
                        set_timezone=None, show_config=False, show_solar=False, lat=None,
                        lon=None, tz=None, country=None, offset=False, no_offset=False,
                        operands=[])
    args = list(argv)
    i = 0

    def need(opt):
        nonlocal i
        i += 1
        if i >= len(args):
            if opt.startswith("--"):
                raise UsageError("option '%s' requires an argument" % opt)
            raise UsageError("option requires an argument -- '%s'" % opt)
        return args[i]

    while i < len(args):
        a = args[i]
        if a == "--":
            o.operands.extend(args[i + 1:])
            break
        if a.startswith("--"):
            name, eq, val = a[2:].partition("=")
            if name in LONG_OPTS:
                match = name
            else:
                cands = [n for n in LONG_OPTS if n.startswith(name)]
                if not cands:
                    raise UsageError("unrecognized option '--%s'" % name)
                if len({LONG_OPTS[c] for c in cands}) > 1:
                    raise UsageError("option '--%s' is ambiguous; possibilities: %s"
                                     % (name, " ".join("'--%s'" % c for c in sorted(cands))))
                match = cands[0]
            key, arity = LONG_OPTS[match]
            if arity == 0:
                if eq:
                    raise UsageError("option '--%s' doesn't allow an argument" % match)
                setattr(o, key, True)
            elif arity == "opt":
                setattr(o, key, val if eq else "date")
            elif arity == 1:
                setattr(o, key, val if eq else need("--" + match))
            else:                                   # two arguments (--set-location LAT LON)
                if eq:
                    raise UsageError("option '--%s' takes two arguments: LAT LON" % match)
                first = need("--" + match)
                second = need("--" + match)
                setattr(o, key, (first, second))
        elif a.startswith("-") and a != "-":
            j = 1
            while j < len(a):
                c = a[j]
                if c in SHORT_REQ:
                    rest = a[j + 1:]
                    setattr(o, SHORT_REQ[c], rest if rest else need(c))
                    break
                if c == "I":
                    o.iso = a[j + 1:] or "date"
                    break
                if c in SHORT_FLAG:
                    setattr(o, SHORT_FLAG[c], True)
                    j += 1
                    continue
                raise UsageError("invalid option -- '%s'" % c)
        else:
            o.operands.append(a)
        i += 1
    return o


def pick_choice(value, choices, option):
    hits = [c for c in choices if c.startswith(value)] if value else []
    if value in choices:
        hits = [value]
    if len(hits) != 1:
        raise UsageError("invalid argument '%s' for '--%s'\nValid arguments are:\n%s"
                         % (value, option, "\n".join("  - '%s'" % c for c in choices)))
    return hits[0]


ISO_FORMATS = {"date": "%Y-%m-%d", "hours": "%Y-%m-%dT%H%:z",
               "minutes": "%Y-%m-%dT%H:%M%:z", "seconds": "%Y-%m-%dT%H:%M:%S%:z",
               "ns": "%Y-%m-%dT%H:%M:%S,%N%:z"}
RFC3339_FORMATS = {"date": "%Y-%m-%d", "seconds": "%Y-%m-%d %H:%M:%S%:z",
                   "ns": "%Y-%m-%d %H:%M:%S.%N%:z"}
RFC_EMAIL_FORMAT = "%a, %d %b %Y %H:%M:%S %z"
DEFAULT_FORMAT = "%a %b %e %H:%M:%S %Z %Y"


HELP = """\
Usage: true-date [OPTION]... [+FORMAT]

Like GNU date, but on a "true midnight" clock: 0:00 is the exact midpoint
between sunset and sunrise at your location. Seconds are normal length; the
clock steps once per day, at true midnight. Dates are parsed by the system's
GNU date, so -d/-f/-r accept anything date does.

Default output looks like:
  Mon Dec  7 09:27:02 TRUE 2026 | +0:13 EST
where the part after '|' is how far the true clock runs ahead (+) or behind (-)
civil time, and the civil timezone of your configured location.

true-date options:
  --setup                 Run the interactive location setup wizard
  --set-location LAT LON  Save latitude and longitude to config
  --set-zip ZIP           Save location by ZIP/postal code (one-time online lookup)
  --set-timezone ZONE     Save the IANA timezone of your location (e.g. America/Chicago)
  --config                Show current configuration path and saved location
  --show-solar            Show today's sunset, sunrise, solar midnight, and offset
  --lat LAT               Override latitude for this invocation only
  --lon LON               Override longitude for this invocation only
  --tz ZONE               Civil timezone to compare against, for this invocation only
  --country CC            Country for --set-zip (default US)
  --offset                Append ' | +X:XX TZ' to any output format
  --no-offset             Omit the ' | +X:XX TZ' suffix from the default output
  -h, --help              Display this help and exit
  -V, --version           Output version information and exit

GNU date options (same meaning as in date):
  -d, --date=STRING       Display the time described by STRING, not 'now'
      --debug             Annotate the parsed date, and warn about questionable usage
  -f, --file=DATEFILE     Like --date, once for each line of DATEFILE
  -I[FMT], --iso-8601[=FMT]  ISO 8601 output; FMT is date (default), hours,
                          minutes, seconds, or ns
  -R, --rfc-email         RFC 5322 output
      --rfc-3339=FMT      RFC 3339 output; FMT is date, seconds, or ns
  -r, --reference=FILE    Display the last modification time of FILE
  -u, --utc, --universal  Compare against UTC instead of the location's timezone
Not supported: -s/--set and the MMDDhhmm operand (they would set the real
system clock; use /usr/bin/date for that).

FORMAT controls the output exactly as in GNU date (all of %a %A %b %B %c %C %d
%D %e %F %g %G %h %H %I %j %k %l %m %M %n %N %p %P %r %R %s %S %t %T %u %U %V
%w %W %x %X %y %Y %z %:z %::z %:::z %Z %%, with the _ - 0 ^ # flags and
widths). Names are in English, like LC_ALL=C date. On this clock %Z is 'TRUE',
%z is the true clock's offset from UTC, and %s is the real Unix time.

Location is read from {config}
"""


def help_text():
    return HELP.replace("{config}", config_path())


# =============================================================================
# Resolving instants via GNU date
# =============================================================================

def resolve_instants(o, ref_name):
    """-> (list of (sec, nsec), exit_status)."""
    if o.date is None and o.file is None and o.reference is None:
        ns = time.time_ns()
        return [(ns // 10 ** 9, ns % 10 ** 9)], 0
    cmd = ["date"]
    if o.debug:
        cmd.append("--debug")
    if o.date is not None:
        cmd.append("--date=" + o.date)
    elif o.file is not None:
        cmd.append("--file=" + o.file)
    else:
        cmd.append("--reference=" + o.reference)
    cmd.append("+%s.%N")
    env = dict(os.environ)
    env["TZ"] = ref_name
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, env=env)
    except FileNotFoundError:
        raise UserError("GNU date (coreutils) is required to parse dates, but 'date' was not found")
    out = []
    for line in proc.stdout.decode("utf-8", "replace").splitlines():
        m = re.match(r"^(-?\d+)\.(\d{9})$", line.strip())
        if not m:
            raise UserError("could not understand the output of the system 'date' command; "
                            "GNU coreutils date is required")
        out.append((int(m.group(1)), int(m.group(2))))
    return out, (1 if proc.returncode else 0)


# =============================================================================
# Output
# =============================================================================

def format_offset(seconds):
    m = int(abs(seconds) / 60 + 0.5)
    sign = "-" if (seconds < 0 and m) else "+"
    return "%s%d:%02d" % (sign, m // 60, m % 60)


def format_offset_hms(seconds):
    sign = "-" if seconds < 0 else "+"
    a = abs(int(seconds))
    return "%s%d:%02d:%02d" % (sign, a // 3600, (a % 3600) // 60, a % 60)


def _civil(sec, tz):
    return dt.datetime.fromtimestamp(sec, tz)


def _civil_str(sec, tz, with_date=True):
    d = _civil(sec, tz)
    fields = make_fields(d.replace(tzinfo=None), 0, int(d.utcoffset().total_seconds()), d.tzname(), sec)
    return gnu_strftime("%a %b %e %H:%M:%S %Z" if with_date else "%H:%M:%S %Z", fields)


def solar_report(sec, lat, lon, tz, tzname):
    """Today's solar facts for the civil date containing `sec`, as text lines."""
    civil = _civil(sec, tz)
    today = civil.date()
    k0 = sec // DAY
    day = None
    for k in (k0 - 1, k0, k0 + 1):
        cand = solar_day(k, lat, lon)
        if _civil(int(cand["noon"]), tz).date() == today:
            day = cand
            break
    if day is None:
        day = solar_day(k0, lat, lon)
    noon = int(round(day["noon"]))
    start, end, fb_s, fb_e = find_cycle(noon, lat, lon)
    tt = true_clock(noon, 0, lat, lon, tz)
    abbr = _civil(noon, tz).tzname()

    lines = []
    lines.append("Solar report for %s" % gnu_strftime("%a %b %e %Y", make_fields(
        dt.datetime.combine(today, dt.time()), 0, 0, "", 0)))
    lines.append("Location:       %s, %s  (%s)" % (_fmt_coord(lat), _fmt_coord(lon), tzname))

    if day["rise"] is not None and day["set"] is not None:
        lines.append("Sunrise:        %s" % _civil_str(int(round(day["rise"])), tz, False))
        lines.append("Sunset:         %s" % _civil_str(int(round(day["set"])), tz, False))
        length = int(round(day["set"] - day["rise"]))
        lines.append("Day length:     %dh %02dm %02ds" % (length // 3600, (length % 3600) // 60, length % 60))
    else:
        decl, _ = solar_position(day["noon"])
        phi = max(-89.9, min(89.9, lat)) * RAD
        alt = math.degrees(math.asin(math.sin(phi) * math.sin(decl)
                                     + math.cos(phi) * math.cos(decl)))
        kind = ("polar day: the Sun stays above the horizon" if alt > SUN_ALTITUDE_DEG
                else "polar night: the Sun stays below the horizon")
        if day["rise"] is not None:
            lines.append("Sunrise:        %s" % _civil_str(int(round(day["rise"])), tz, False))
            lines.append("Sunset:         none today")
        elif day["set"] is not None:
            lines.append("Sunrise:        none today")
            lines.append("Sunset:         %s" % _civil_str(int(round(day["set"])), tz, False))
        else:
            lines.append("Sunrise:        none (%s)" % kind)
            lines.append("Sunset:         none (%s)" % kind)
    lines.append("Solar noon:     %s" % _civil_str(noon, tz, False))
    tag = lambda fb: "  (solar antitransit)" if fb else ""
    lines.append("True midnight:  %s%s   <- this true day began" % (_civil_str(start, tz), tag(fb_s)))
    lines.append("                %s%s   <- the next begins" % (_civil_str(end, tz), tag(fb_e)))
    cycle = end - start
    delta = cycle - DAY
    lines.append("True day:       %dh %02dm %02ds long (%+d s vs 24 h)" % (
        cycle // 3600, (cycle % 3600) // 60, cycle % 60, delta))
    direction = "ahead of" if tt.civil_offset >= 0 else "behind"
    lines.append("Offset:         %s  (true clock runs %s %s)" % (
        format_offset_hms(tt.civil_offset), direction, abbr))
    return lines


# =============================================================================
# Main
# =============================================================================

def location_from(o, path):
    """-> (lat, lon, tzname, have_config)"""
    cfg = read_config(path)
    if cfg is not None:
        validate_config(cfg, path)
    lat = parse_coord(o.lat, "latitude", -90, 90) if o.lat is not None else None
    lon = parse_coord(o.lon, "longitude", -180, 180) if o.lon is not None else None
    if lat is None and cfg is not None:
        lat = float(cfg["latitude"])
    if lon is None and cfg is not None:
        lon = float(cfg["longitude"])
    if lat is None or lon is None:
        return None, None, None, cfg is not None
    tzname = cfg["timezone"] if cfg is not None else system_timezone_name()
    return lat, lon, tzname, cfg is not None


def run(argv):
    try:
        o = parse_args(argv)
    except UsageError as e:
        print("%s: %s\nTry '%s --help' for more information." % (PROG, e, PROG), file=sys.stderr)
        return 1

    if o.help:
        sys.stdout.write(help_text())
        return 0
    if o.version:
        print("%s %s" % (PROG, __version__))
        print("A GNU date companion for the true-midnight clock. Offline solar math (NOAA).")
        return 0

    path = config_path()

    # ---- configuration commands (stand-alone) ----------------------------------
    if o.setup:
        run_setup(path)
        return 0
    if o.set_location is not None:
        lat = parse_coord(o.set_location[0], "latitude", -90, 90)
        lon = parse_coord(o.set_location[1], "longitude", -180, 180)
        save_location(path, lat, lon, _existing_tz(path), "", "manual")
        return 0
    if o.set_zip is not None:
        lat, lon, place, code = lookup_zip(o.set_zip, o.country or "US")
        save_location(path, lat, lon, _existing_tz(path), place,
                      "postal %s (%s)" % (code, (o.country or "US").upper()))
        return 0
    if o.set_timezone is not None:
        get_zone(o.set_timezone)
        cfg = read_config(path)
        if cfg is None:
            raise UserError("no location saved yet. Run '%s --setup' first." % PROG)
        validate_config(cfg, path)
        save_location(path, float(cfg["latitude"]), float(cfg["longitude"]), o.set_timezone,
                      cfg.get("place", ""), cfg.get("source", "manual"))
        return 0
    if o.show_config:
        cfg = read_config(path)
        print("Config file: %s" % path)
        if cfg is None:
            print("Location:    not set yet (run '%s --setup')" % PROG)
            return 0
        validate_config(cfg, path)
        print("Latitude:    %s" % _fmt_coord(float(cfg["latitude"])))
        print("Longitude:   %s" % _fmt_coord(float(cfg["longitude"])))
        print("Timezone:    %s" % cfg["timezone"])
        if cfg.get("place"):
            print("Place:       %s" % cfg["place"])
        print("Source:      %s" % cfg.get("source", "manual"))
        return 0

    # ---- date options ------------------------------------------------------------
    sources = [x for x in (o.date, o.file, o.reference) if x is not None]
    if len(sources) > 1:
        raise UserError("the options to specify dates for printing are mutually exclusive")
    if o.set is not None or any(not a.startswith("+") for a in o.operands):
        raise UserError("setting the system clock is not supported (it would set the real "
                        "clock, not the true one); use /usr/bin/date for that")
    formats = [x for x in (o.iso is not None, o.rfc_email, o.rfc3339 is not None,
                           bool(o.operands)) if x]
    if len(formats) > 1:
        raise UserError("multiple output formats specified")
    if len(o.operands) > 1:
        raise UserError("extra operand '%s'" % o.operands[1])

    explicit_format = True
    if o.iso is not None:
        fmt = ISO_FORMATS[pick_choice(o.iso, list(ISO_FORMATS), "iso-8601")]
    elif o.rfc_email:
        fmt = RFC_EMAIL_FORMAT
    elif o.rfc3339 is not None:
        fmt = RFC3339_FORMATS[pick_choice(o.rfc3339, list(RFC3339_FORMATS), "rfc-3339")]
    elif o.operands:
        fmt = o.operands[0][1:]
    else:
        fmt = DEFAULT_FORMAT
        explicit_format = False
    suffix = o.offset or (not explicit_format and not o.no_offset)

    # ---- location ---------------------------------------------------------------------
    lat, lon, cfg_tz, have_cfg = location_from(o, path)
    if lat is None:
        if not have_cfg and o.lat is None and o.lon is None and sys.stdin.isatty() and sys.stderr.isatty():
            print("%s: no location configured yet. Starting setup.\n" % PROG, file=sys.stderr)
            run_setup(path)
            print(file=sys.stderr)
            lat, lon, cfg_tz, have_cfg = location_from(o, path)
        else:
            if have_cfg or o.lat is not None or o.lon is not None:
                raise UserError("need both latitude and longitude (use --lat with --lon, "
                                "or save a location with --setup)")
            raise UserError("no location configured. Run '%s --setup', or pass both --lat and --lon." % PROG)

    if o.utc:
        ref_name = "UTC"
    elif o.tz:
        ref_name = o.tz
    elif os.environ.get("TZ"):
        ref_name = os.environ["TZ"].lstrip(":")
    else:
        ref_name = cfg_tz
    tz = get_zone(ref_name)

    instants, status = resolve_instants(o, ref_name)
    for sec, nsec in instants:
        if o.show_solar:
            print("\n".join(solar_report(sec, lat, lon, tz, ref_name)))
            continue
        try:
            tt = true_clock(sec, nsec, lat, lon, tz)
            fields = make_fields(tt.naive, nsec, tt.utc_offset, "TRUE", sec)
        except (OverflowError, ValueError, OSError):
            raise UserError("date out of range")
        text = gnu_strftime(fmt, fields)
        if suffix:
            text += " | %s %s" % (format_offset(tt.civil_offset), tt.zone_abbr)
        sys.stdout.write(text + "\n")
    return status


def main():
    try:
        sys.exit(run(sys.argv[1:]))
    except UserError as e:
        print("%s: %s" % (PROG, e), file=sys.stderr)
        sys.exit(1)
    except BrokenPipeError:
        try:
            sys.stdout.close()
        except Exception:
            pass
        sys.exit(0)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
