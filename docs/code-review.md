# Code review log

Full reviews of the code for bugs, wasted work and UI/UX problems, each followed by fixes. A pass counts as clean
when it finds nothing to change; the loop ends after three clean passes in a row.

## Pass 0 (15 Dec 2026): performance, from profiling the Pi

Found with `py-spy` on the Pi 3 while the web server was using ~40% CPU and 418 MB with nobody looking.

| # | Where | Problem | Fix |
|---|---|---|---|
| 0.1 | `web.metrics` | `SELECT DISTINCT ch FROM metrics` read the whole table on every chart poll (1.2 s on a 2.2 GB database) | One range query on the `(ts, ch)` key: 0.05 s |
| 0.2 | `web.meta` | `count(*)` and a global `max(ts)` over `band_sweeps` on every 3 s status poll | Newest sweep from the per-band index lookups; counts cached for 2 min |
| 0.3 | `web.classify_timeline` | Loaded every sweep of each chunk (thousands, with their spectra) and then kept 120 | `band_rows_thin`: timestamps from the index first, spectra only for the rows used |
| 0.4 | `web._warm_timelines` | Recomputed the 1 h, 6 h and 24 h views every minute at normal priority | 15 min view every minute, 1 h every 5 min, 6/24 h every 15 min; thread at nice 15; `malloc_trim` after each pass |
| 0.5 | `rtlsdr._read` | int16 temporaries and a complex build per sample | One 64 K-entry lookup table straight to complex64; raw values only when asked for |
| 0.6 | rtl_433 / recordings | Raw bytes → int16 → back to bytes for every block | The dongle's own cu8 bytes passed straight through |

## Pass 1 (15 Dec 2026)

### Bugs and wasted work

| # | Where | Problem | Fix |
|---|---|---|---|
| 1.1 | `web.band_overview` | Loaded every sweep in the window for every band, spectra included (up to a day of them), to count them and use the newest 120. The likely cause of the web server's 400 MB | Timestamps from the index for the count and interval; spectra for the newest 120 only |
| 1.2 | `rxd.prune` | `DELETE … WHERE ts < ?` on `band_sweeps` and `decodes`, whose keys start with `band`: once nothing was old enough, each hourly prune read the whole multi-GB table from the SD card | Band by band (a skip scan finds the bands), each delete an index range |
| 1.3 | `classify.classify` | Two per-bin 90th percentiles computed and never used, plus separate sorts for the median and 5th percentile (percentiles were the top classifier cost in the profile) | Dropped; median and 5th percentile from one call |
| 1.4 | `web` (8 places) | `db().execute(...)` one-liners left the connection for the garbage collector to close | `dbq()` helper that closes it |
| 1.5 | `/api/iq/file` | Read the whole SigMF file into memory, file left open, 500 if missing | Streamed in 1 MB blocks, closed, 404 if missing |
| 1.6 | several modules | Unused imports and variables | Removed (ruff) |

### UI / UX

| # | Where | Problem | Fix |
|---|---|---|---|
| 1.7 | every poll | A tab left open in the background kept polling every 3–20 s: the Pi rebuilt charts nobody saw (this was most of the web server's load) | Polls pause while the page is hidden and all run once when it comes back |
| 1.8 | header | "gain 60" shown from the ESP32 settings even with both ESP32 boards off | Gain only listed for ESP32 receivers that are running |
| 1.9 | band cards | The "antenna poor" tag wrapped onto two lines and the explanation next to it was cut off mid-sentence | Tag never wraps; the note may use two lines |
| 1.10 | band cards | Detection names cut off ("Frequency-hopping network (lik…") | Two lines before cutting off; the confidence tag keeps its width |

## Pass 2 (15 Dec 2026)

Static checks over every module (ruff: bugbear, pylint errors/warnings, performance rules) found no further real bugs:
the remaining hits are style (list concatenation) or deliberate (`subprocess.run` whose exit status is read from the
output; a closure in `rawiq` that's only used inside its own loop iteration). Reviewed by hand: `apitokens`,
`recorder`, `rxd` supervisor loop and pruning, `web` request handlers, the Media page.

| # | Where | Problem | Fix |
|---|---|---|---|
| 2.1 | Media page | "On the air now" and "Heard before" listed stations most-recent-first, so FM 99.5, 101.1, 104.5, 100.0… came in no useful order | Live ones first, then by band and frequency, the order they sit on the dial |
| 2.2 | `web._json_files` | Picture and recording notes opened without closing (one per file per poll) | Opened with `with` |

## Pass 3 (15 Dec 2026)

Reviewed by hand: `scanner` listening and recording sessions, `SessionWatch`, the Recordings and Bands dialogs.

| # | Where | Problem | Fix |
|---|---|---|---|
| 3.1 | `scanner.run_audio`, `run_record_iq` | **Bug.** A browser session starts with a 45 s end time that its keep-alive keeps pushing on, but the dongle stream was opened for those first 45 s only. Every ~45 s the stream ended and the session restarted: a gap in the audio, and the fax/SSTV decoder closed and started again, so a picture decode from the Listen popup (a fax takes ~20 min) could never finish | The stream runs until `SessionWatch` sees the session end (stopped, changed or past its end time) |
| 3.2 | Recordings dialog | Broadcasters publish fax and SSTV schedules in UTC, but the time box took local time with no way to check the conversion | Labelled "(your time)" with the UTC equivalent shown live beside it |
| 3.3 | Bands dialog | Bands given to a receiver that's turned off or unplugged looked assigned and scanning (2.4 GHz, 5 GHz, DECT, n41 here) | The picker says "ESP32 SDR (turned off)" / "(not plugged in)" |

## Pass 4 (15 Dec 2026)

Reviewed by hand: `mcp_server` (dispatch, HTTP bridge, errors), `audio` (demodulator chain), the Listen player bar.

| # | Where | Problem | Fix |
|---|---|---|---|
| 4.1 | `mcp_server.handle` | Only `ToolError`/`ValueError`/`KeyError` from a tool came back as a tool error; anything else (a timeout reading the web server, a `TypeError` from a bad argument) became a bare JSON-RPC protocol error that AI clients show as "the tool failed" with no reason | Every exception inside a tool comes back as a readable tool error (`isError`) |

## Pass 5 (15 Dec 2026): clean

Reviewed: `imaging` (buffers trimmed as lines are taken, so no growth over a long fax), `media`, `satpass`, `bands`,
`antennas`, `receivers/base`, `receivers/rtl433`, and the page's chart and event-handler code (every listener is
attached once at start-up or replaced with `on…=`, so redraws don't pile up handlers). Nothing to change.

## Pass 6 (15 Dec 2026): clean

Reviewed: the remaining `web` handlers (listening start/stop and its recording guard, scan mode, focus ranges, hardware
settings, custom ranges) for input checks and error paths. Nothing to change.

## Pass 7 (15 Dec 2026): clean

Whole repository: static checks (only four unused locals left in protocol-field parsing, kept for readability), the
JavaScript parse check, the full test suite (90 passed), and the deployed page checked live on the Pi. Web server with
no page open: 16% CPU in its first minutes (the timeline warmer's start-up pass), against ~40% around the clock before
pass 0. Nothing to change. Three clean passes in a row: review loop complete.

## Known and accepted

- A few files under `/sys` and one-off JSON reads use `open(...).read()` without `with`; CPython closes them at once.
- The touchscreen UI (`tft.py`) and the ESP32 firmware tooling were only covered by the static checks and tests.
