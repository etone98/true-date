# true-date

**GNU `date`, on a true-midnight clock.**

`true-date` tells time by the Sun. On its clock, **0:00 is the exact midpoint between sunset and sunrise** at your location, so midnight is when the night is half over. Everything else works like the `date` you already know: same options, same format strings, same date parser.

```console
$ date
Mon Dec  7 09:14:32 AM EST 2026

$ true-date
Mon Dec  7 09:26:51 TRUE 2026 | +0:12 EST
```

The part after `|` says how far the true clock runs ahead (`+`) or behind (`-`) civil time, and which civil timezone that is measured against.

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Installation](#installation)
- [Quick start](#quick-start)
- [Setting your location](#setting-your-location)
- [Using it](#using-it)
- [How the clock works](#how-the-clock-works)
- [GNU `date` compatibility](#gnu-date-compatibility)
- [Reference](#reference)
- [Troubleshooting](#troubleshooting)
- [Accuracy and limitations](#accuracy-and-limitations)
- [Privacy](#privacy)
- [Development](#development)
- [License](#license)

## Features

- **Drop-in `date` behaviour.** `-d`, `-f`, `-r`, `-u`, `-I`, `-R`, `--rfc-3339`, `--debug` and `+FORMAT` all work, with every GNU format directive, flag and width.
- **Understands everything `date` understands.** Dates are parsed by your system's GNU `date`, so `"next friday"`, `"2026-12-07 09:00"`, `@1796652872` and `"3 hours ago"` all work and report `date`'s own errors.
- **Fully offline.** Sunrise and sunset are computed locally from your coordinates. The only network access is an optional, one-time ZIP-code lookup that you request.
- **Smooth and monotonic.** Each true day is scaled to exactly 24 hours, so the clock never steps: nothing is repeated or skipped at midnight.
- **Polar-aware.** In midnight sun and polar night, true midnight falls back to the moment the Sun is at its lowest.
- **One file.** A single Python script using only the standard library. Copy it anywhere.
- **Tested against the real thing.** The formatter is checked directive-by-directive against GNU `date` (see [Development](#development)).

## Requirements

| | |
| --- | --- |
| **Python** | 3.9 or newer (standard library only) |
| **GNU coreutils `date`** | Used to parse dates. Present on every mainstream Linux distribution |
| **Timezone data** | The system `tzdata` (`/usr/share/zoneinfo`), also standard |

Developed and tested on Linux with Python 3.12. On macOS, install GNU coreutils (`brew install coreutils`) and make its `date` the first `date` on your `PATH`. Windows is not supported.

## Installation

### From a clone

```bash
git clone https://github.com/<your-username>/true-date.git
cd true-date
make install              # installs to ~/.local/bin/true-date
```

`make install PREFIX=/usr/local` installs system-wide (use `sudo`). `make uninstall` removes it and leaves your config alone.

### Without `make`

`true-date` is one self-contained file:

```bash
install -Dm755 true-date ~/.local/bin/true-date
```

Make sure `~/.local/bin` is on your `PATH` (it is by default on Fedora). You can also run it in place: `./true-date`.

## Quick start

```bash
true-date                 # first run: a short setup wizard, then the time
true-date --show-solar    # today's sunrise, sunset, true midnight and offset
true-date -I              # ISO 8601 date, like date -I
true-date +%H:%M          # just the time, e.g. for a status bar
```

## Setting your location

`true-date` needs a latitude and longitude. The first time you run it in a terminal, a wizard asks for them:

```console
$ true-date
true-date: no location configured yet. Starting setup.

true-date setup
---------------
true-date needs your location to work out sunrise and sunset. Everything is
calculated offline; the only network use is an optional one-time ZIP lookup.

How would you like to give your location?
  1) ZIP / postal code   (one-time online lookup)
  2) Latitude and longitude
Choice [1]: 2
Latitude: north is positive. Longitude: east is positive (west is negative).
Latitude: 40.7128
Longitude: -74.0060
Timezone of this location [America/New_York]:

Saved to /home/you/.config/true-date/config.toml
  location: 40.7128, -74.006
  timezone: America/New_York
```

You can change it any time:

| Command | What it does |
| --- | --- |
| `true-date --setup` | Run the interactive wizard again |
| `true-date --set-location LAT LON` | Save coordinates (north and east are positive; west and south are negative) |
| `true-date --set-zip ZIP [--country CC]` | Save a location by ZIP/postal code. One-time online lookup; `--country` defaults to `US` |
| `true-date --set-timezone ZONE` | Save the IANA timezone of your location, e.g. `America/Chicago` |
| `true-date --config` | Show the config file path and the saved location |

Or edit the config file directly. It lives at `~/.config/true-date/config.toml` (it follows `$XDG_CONFIG_HOME`, and `TRUE_DATE_CONFIG` points to a different file):

```toml
# true-date configuration
latitude = 40.7128
longitude = -74.006
timezone = "America/New_York"
place = ""
source = "manual"
```

### Why a timezone setting?

A ZIP lookup returns coordinates but not a timezone, and finding the timezone from coordinates offline requires a large boundary database. So the timezone is a saved setting that defaults to your system's. It matters because the offset after the `|` is measured against civil time in that zone, and the calendar date is judged in it. The tool warns you when the timezone looks implausible for the longitude.

### One-off overrides

`--lat` and `--lon` override the saved value for a single invocation. Given together, they need no config at all:

```console
$ true-date --lat 51.5074 --lon -0.1278 --tz Europe/London -d "2026-06-21 12:00"
Sun Jun 21 10:57:40 TRUE 2026 | -1:02 BST
```

## Using it

Everything below uses the New York coordinates from the wizard example. The civil time is 09:14:32 EST on 2026-12-07.

```console
$ true-date -d '2026-12-07 09:14:32'
Mon Dec  7 09:26:51 TRUE 2026 | +0:12 EST

$ true-date -d '2026-12-07 09:14:32' '+%F %T'
2026-12-07 09:26:51

$ true-date -d '2026-12-07 09:14:32' '+%A, %B %-d, %Y  %-I:%M %p'
Monday, December 7, 2026  9:26 AM

$ true-date -d '2026-12-07 09:14:32' -Iseconds
2026-12-07T09:26:51-04:47

$ true-date -d '2026-12-07 09:14:32' -R
Mon, 07 Dec 2026 09:26:51 -0447

$ true-date -d '2026-12-07 09:14:32' --offset '+%H:%M'
09:26 | +0:12 EST

$ true-date -d '2026-12-07 09:14:32' '+%T.%3N'      # true clock, with milliseconds
09:26:51.810

$ true-date -d @1796652872        # any instant, however you spell it
Mon Dec  7 09:26:51 TRUE 2026 | +0:12 EST
```

### Recipes

**Convert a batch of dates** (read from a file, or `-` for standard input):

```console
$ printf '%s\n' "2026-03-20 12:00" "2026-06-21 12:00" "2026-09-22 12:00" "2026-12-21 12:00" \
    | true-date -f - --offset '+%F %H:%M'
2026-03-20 10:56 | -1:03 EDT
2026-06-21 11:02 | -0:58 EDT
2026-09-22 11:10 | -0:49 EDT
2026-12-21 12:05 | +0:06 EST
```

**A live clock in the terminal:** `watch -n 1 true-date`

**A status-bar or prompt snippet:** `true-date +%H:%M`

**Today's solar facts:**

```console
$ true-date --show-solar -d '2026-12-07 12:00'
Solar report for Mon Dec  7 2026
Location:       40.7128, -74.006  (America/New_York)
Sunrise:        07:06:32 EST
Sunset:         16:28:26 EST
Day length:     9h 21m 55s
Solar noon:     11:47:34 EST
True midnight:  Sun Dec  6 23:47:30 EST   <- this true day began
                Mon Dec  7 23:47:56 EST   <- the next begins
True day:       24h 00m 26s long (+26 s vs 24 h), scaled to exactly 24 h
True second:    1.000295 real seconds (the true clock runs slow)
Offset:         +0:12:17 at solar noon  (true clock runs ahead of EST)
Offset drift:   -26 s over the true day (smooth, never a step)
```

**Scripting:** with `+FORMAT`, `-I`, `-R` and `--rfc-3339` the output contains exactly what you asked for (no `|` suffix), and `%s` is the real Unix time, so existing scripts that parse `date` output keep working.

## How the clock works

### Definitions

- **Sunrise and sunset:** the Sun's upper edge at the horizon, with standard atmospheric refraction (the same convention as most almanacs and `timeanddate.com`).
- **True midnight:** the exact midpoint between a sunset and the following sunrise, so each half of the night is the same length.
- **True day:** the span from one true midnight to the next.

```
        sunset            true midnight             sunrise
          │                    │                      │
  ────────●━━━━━━━━━━━━━━━━━━━━◆━━━━━━━━━━━━━━━━━━━━━━●────────
          │◄──── equal ───────►│◄───────  equal ─────►│
                    0:00 on the true clock
```

True noon (12:00) lands close to the midpoint of sunrise and sunset, but not exactly, because the day length changes by a minute or so through the year.

### Scaled to exactly 24 hours: smooth and monotonic

The gap between consecutive true midnights is not exactly 24 hours. It is within about a minute of it all year at mid-latitudes. So each true day is **scaled** onto exactly 24 hours:

```
true time of day = 24 h × (now − last true midnight) ÷ (length of this true day)
```

Because the whole day is scaled evenly:

- **The clock never steps.** True midnight reads exactly `00:00:00.000000000`, and one nanosecond earlier it reads `23:59:59.999999999`. Nothing is repeated or skipped at the day boundary.
- **A true second is a hair longer or shorter than a real second** (about 0.03% at most in New York, a few tenths of a millisecond). Over a day, that adds up to the day-length error: in a 24 h 00 m 26 s day, the true clock runs 26 s slow, spread evenly.
- **A program sampling once per real second** (like `watch -n 1`) will see a displayed second repeat (long day) or be skipped (short day) about as many times a day as the true day is seconds away from 24 h, typically a few dozen, at no particular time of day. Midnights are kept to the nanosecond so this is not tied to midnight itself. Over a whole year at New York, a one-second sampler saw a skipped `23:59:59` or repeated `00:00:00` at midnight on none of 364 days. Use `%N` or `%3N` to see the fractional seconds and the smooth progression.

### The date

The date rolls over at the exact instant the clock wraps from `23:59:59.999…` to `00:00:00`. In winter at US longitudes that is shortly before civil midnight (New York in December: about 23:47). In summer, because daylight saving puts civil clocks an hour ahead of the Sun, it is shortly after civil midnight (New York in June: about 00:58).

### The offset

`+0:12 EST` is the true clock minus civil time in the location's timezone, rounded to the minute (`--show-solar` shows the seconds). It drifts smoothly through the day by the day-length error, and continues unbroken across midnight, so there is never a step.

Daylight saving matters here. Civil clocks run an hour ahead of the Sun in summer, so the true clock then reads *behind* them. Seasonal values for New York (40.7128°N, 74.006°W), at noon civil time:

| Date | Offset | Length of that true day |
| --- | --- | --- |
| Mar 20 | -1:03 (EDT) | -18 s vs 24 h |
| Jun 21 | -0:58 (EDT) | +13 s |
| Sep 22 | -0:49 (EDT) | -21 s |
| Dec 21 | +0:06 (EST) | +29 s |

Over a whole year the offset ranges from about -1:06 to +0:20, and the day-length error from -21 s to +29 s.

### Polar day and night

Inside the polar circles there are days with no sunrise or no sunset. There, true midnight is the **solar antitransit**: the moment the Sun is at its lowest point. `--show-solar` marks any midnight chosen this way:

```console
$ true-date --lat 69.65 --lon 18.96 --tz Europe/Oslo --show-solar -d '2026-12-21 12:00'
Solar report for Mon Dec 21 2026
Location:       69.65, 18.96  (Europe/Oslo)
Sunrise:        none (polar night: the Sun stays below the horizon)
Sunset:         none (polar night: the Sun stays below the horizon)
Solar noon:     11:42:13 CET
True midnight:  Sun Dec 20 23:41:58 CET  (solar antitransit)   <- this true day began
                Mon Dec 21 23:42:27 CET  (solar antitransit)   <- the next begins
True day:       24h 00m 30s long (+30 s vs 24 h), scaled to exactly 24 h
True second:    1.000344 real seconds (the true clock runs slow)
Offset:         +0:17:47 at solar noon  (true clock runs ahead of CET)
Offset drift:   -30 s over the true day (smooth, never a step)
```

### Relation to the True Midnight Clock panel widget

If you also run the companion KDE Plasma widget: it uses the same scaling and the same solar math, so the two agree. (They matched on the displayed minute at every one of 3,000 random instants across a year at four locations, two hemispheres.)

## GNU `date` compatibility

### What works the same

| | |
| --- | --- |
| **Dates** | `-d/--date`, `-f/--file` (including `-f -` for stdin), `-r/--reference`, `--debug`. Parsing is done by your system's GNU `date` itself |
| **Output formats** | `+FORMAT`, `-I[FMT]/--iso-8601` (`date`, `hours`, `minutes`, `seconds`, `ns`), `-R/--rfc-email`, `--rfc-3339=FMT` (`date`, `seconds`, `ns`) |
| **Directives** | All of `%a %A %b %B %c %C %d %D %e %F %g %G %h %H %I %j %k %l %m %M %n %N %p %P %r %R %s %S %t %T %u %U %V %w %W %x %X %y %Y %z %:z %::z %:::z %Z %%`, with the `_ - 0 ^ #` flags and field widths, including `%3N`, `%9N` and so on |
| **Command line** | Bundled short options (`-ud`), unique long-option abbreviations (`--ut`), options after operands, `--`, and `date`'s error messages and exit status |
| **Exit status** | `0` on success; `1` on any error, including an invalid line in a `-f` file (the valid lines still print) |

The formatter was checked against the real `date` for every directive, flag and width combination, in UTC and in unusual zones (+05:30, +12:45, DST transitions, and a historical -00:44:30 offset with seconds).

### How the true clock shows up in formats

| Directive | What it gives |
| --- | --- |
| `%H %M %S %e %d %m %Y %j %a %A …` | the **true** clock's date and time |
| `%Z` | the literal `TRUE` |
| `%z`, `%:z` | the true clock's offset from UTC, so `-I` and `-R` output stays self-consistent |
| `%N` | the true clock's **fractional second** (so `%S.%N` is consistent with the clock) |
| `%s` | the **real** Unix time, so it matches GNU `date` exactly. Note that `%s.%N` no longer reconstructs the instant |

### The ` | +X:XX TZ` suffix

It is part of the default output only. With `+FORMAT`, `-I`, `-R` or `--rfc-3339` it is left off, so scripts get exactly what they asked for. `--offset` forces it onto any format, and `--no-offset` removes it from the default.

### Timezones: `-u`, `--tz`, `$TZ`

Dates you type, and the offset shown, are interpreted in a "reference" timezone, chosen in this order:

1. `-u` / `--utc` / `--universal`: UTC (the label becomes `UTC`)
2. `--tz ZONE`
3. the `TZ` environment variable
4. the `timezone` saved in your config

```console
$ true-date -d '2026-12-07 09:14:32' -u
Mon Dec  7 04:26:57 TRUE 2026 | -4:48 UTC
```

### Differences from GNU `date`

- **No clock setting.** `-s/--set` and the `MMDDhhmm` operand are refused with an error, because they would set the real system clock. Use `/usr/bin/date` for that.
- **English names.** Weekday, month and AM/PM names are always English, like `LC_ALL=C date`, whatever your locale.
- **Years 1 through 9999.** Anything beyond reports `date out of range`.
- **`%Z` is `TRUE`.** It has to be: the true clock isn't in any named timezone.
- **`%N` is the true clock's fraction of a second**, not the real nanoseconds (see above).

## Reference

### Options

```
true-date options:
  --setup                 Run the interactive location setup wizard
  --set-location LAT LON  Save latitude and longitude to config
  --set-zip ZIP           Save location by ZIP/postal code
  --set-timezone ZONE     Save the IANA timezone of your location
  --config                Show current configuration path and saved location
  --show-solar            Show today's sunset, sunrise, solar midnight, and offset
  --lat LAT               Override latitude for this invocation only
  --lon LON               Override longitude for this invocation only
  --tz ZONE               Civil timezone to compare against, this invocation only
  --country CC            Country for --set-zip (default US)
  --offset                Append ' | +X:XX TZ' to any output format
  --no-offset             Omit the ' | +X:XX TZ' suffix from the default output
  -h, --help              Display this help and exit
  -V, --version           Output version information and exit

GNU date options:
  -d, --date=STRING       Display the time described by STRING, not 'now'
      --debug             Annotate the parsed date
  -f, --file=DATEFILE     Like --date, once for each line of DATEFILE
  -I[FMT], --iso-8601[=FMT]   date (default), hours, minutes, seconds, ns
  -R, --rfc-email         RFC 5322 output
      --rfc-3339=FMT      date, seconds, or ns
  -r, --reference=FILE    Display the last modification time of FILE
  -u, --utc, --universal  Compare against UTC
```

`--set-location`, `--set-zip`, `--set-timezone`, `--setup` and `--config` are stand-alone commands: they do their job and exit. `--show-solar` can be combined with `-d`, `-f`, `-r`, `--lat`, `--lon` and `--tz`.

### Configuration file

| Key | Required | Meaning |
| --- | --- | --- |
| `latitude` | yes | Degrees, -90 to 90. North is positive |
| `longitude` | yes | Degrees, -180 to 180. East is positive, west negative |
| `timezone` | yes | IANA zone name, e.g. `America/New_York` |
| `place` | no | Informational (set by ZIP lookup) |
| `source` | no | Informational (how the location was chosen) |

The file uses a small subset of TOML: `key = "text"` or `key = number`, with `#` comments. Anything else is reported with its line number.

### Environment variables

| Variable | Effect |
| --- | --- |
| `TRUE_DATE_CONFIG` | Use this file instead of `~/.config/true-date/config.toml` |
| `XDG_CONFIG_HOME` | Base directory for the default config path |
| `TZ` | Reference timezone (see above) |
| `TRUE_DATE_ZIP_URL` | Base URL of the ZIP lookup service. It must answer `GET <base>/<country>/<code>` with Zippopotam-style JSON. Mainly for testing |

## Troubleshooting

**`true-date: no location configured. Run 'true-date --setup', or pass both --lat and --lon.`**
You ran it somewhere without a terminal (a script, cron, a pipe) before configuring a location. Run `true-date --setup` once in a terminal, or use `--set-location LAT LON`.

**`true-date: GNU date (coreutils) is required…`**
`-d`, `-f` and `-r` rely on GNU `date`. On macOS or BSD, install GNU coreutils and put it first on `PATH`. Plain `true-date` with no date option does not need it.

**`warning: timezone … looks far from longitude …`**
Your saved timezone doesn't match your coordinates (common right after `--set-location` for a place away from your system's timezone). Fix it with `true-date --set-timezone ZONE`. Zone names are listed by `timedatectl list-timezones`.

**`lookup failed. Check your internet connection…`**
`--set-zip` and the wizard's ZIP option need internet access once. If you're offline, use `--set-location LAT LON`. Nothing else ever touches the network.

**The offset is negative in summer.**
That's daylight saving: civil clocks run an hour ahead of standard time, and the true clock follows the Sun. See [the offset](#the-offset).

**The panel widget shows a different time.**
They use the same scaling and agree to the millisecond, so check that both are set to the same location (and timezone).

**`watch -n 1` sometimes repeats or skips a second.**
Expected: a true second isn't exactly a real second, so a once-per-second sampler occasionally sees a repeat or a skip. See [Scaled to exactly 24 hours](#scaled-to-exactly-24-hours-smooth-and-monotonic). The clock itself is continuous (`+%T.%N` shows it).

**`setting the system clock is not supported`**
By design. See [Differences from GNU `date`](#differences-from-gnu-date).

## Accuracy and limitations

- Sunrise and sunset use the NOAA solar equations with a fixed -0.833° horizon. They agree with an independent ephemeris to within about 5 seconds over a range of latitudes, and with published almanac values to within the minute they print. They are less precise very close to the poles.
- Published sunrise/sunset tables differ from each other by a couple of minutes because of differing horizon conventions (Sun's centre versus upper limb, assumed refraction, observer height). `true-date` uses the standard upper-limb convention. Elevation and local terrain are ignored.
- True midnight is carried to the nanosecond so the clock is exactly continuous, but that is arithmetic precision, not accuracy: the solar equations themselves are good to a few seconds.
- The ZIP lookup uses [api.zippopotam.us](https://api.zippopotam.us), a free third-party service with no guarantee of availability. Its use is entirely optional.
- Linux and GNU `date` only. See [Requirements](#requirements).

## Privacy

- No telemetry, no accounts, no network access except the optional ZIP lookup you invoke yourself (`--set-zip` or the wizard's ZIP option).
- That lookup sends only the ZIP/postal code and country to api.zippopotam.us.
- Your location is stored only in the local config file. There is no automatic IP geolocation.

## Development

The tool is a single script, `true-date`, with no dependencies. To work on it:

```bash
make test            # runs the whole suite (about 20 seconds)
python3 tests/test_true_date.py
```

Run the tests with GNU `date` on your `PATH`. Several tests compare against it directly.

What the 60 tests cover:

- **Formatter parity:** every directive × flag × width against the real `date`, in UTC and in non-UTC zones, including offsets with seconds and years before 1000.
- **Solar accuracy:** against an independent ephemeris with bisection, and published values.
- **Clock behaviour:** exact `00:00:00.000000000` at true midnight and `23:59:59.999999999` just before; continuity across midnight to the nanosecond; every true day exactly 24 h on the clock; smooth offset drift with no step; no skipped or repeated second at midnight for a once-per-second sampler over a year; one date rollover per true midnight; every date exactly once through both daylight-saving changes; and the southern hemisphere and date line.
- **Polar rule:** midnight really is where the Sun is lowest.
- **CLI end to end:** option parsing, errors, config round-trips and hand-editing, the setup wizard, and ZIP lookup against a local fake server.

```
true-date            the tool (single file)
tests/               unit and end-to-end tests
Makefile             install, uninstall, test
```

Contributions are welcome. Please keep it a single dependency-free file, and add a test with any behaviour change.

## License

No license has been chosen yet; until one is added, all rights are reserved by the author.
