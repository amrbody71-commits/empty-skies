# EMPTY SKIES — Middle East airspace collapse, 27 Feb – 3 Mar 2026

[![Empty Skies at 05:30 UTC on 28 February: Iran, Iraq, Kuwait and the UAE closed in red, diverting flights in orange](docs/hero.jpg)](https://empty-skies.vercel.app)

An interactive, animated reconstruction of commercial flight disruption over the
Middle East during Operation Epic Fury. One self-contained HTML file, no build
step, no network calls, no dependencies — open it and it runs.

```bash
start epic_fury_skies.html
```

---

## Read this first: where the data comes from

**The tracks are modelled, not observed.** Two things in the original spec cannot
work as written, and I'd rather say so than quietly ship fabricated history.

**1. OpenSky's REST API will not serve a window five months in the past.** From
the [official docs](https://openskynetwork.github.io/opensky-api/rest.html):

> Authenticated users: State vectors up to 1 hour in the past.
> Requests with `t < now - 3600` return **400 Bad Request**.

Querying `/states/all` at 30-minute intervals across 27 Feb – 3 Mar 2026 returns
400 on every single call. Historical state vectors live in OpenSky's
**Trino/MinIO** interface, not the REST API.

**2. The username/password in the prompt is the retired auth scheme.** OpenSky
moved to OAuth2 `client_credentials`. You need a `client_id` / `client_secret`
from [your API client page](https://opensky-network.org/my-opensky/api-client).

So the visualisation ships with a **deterministic traffic model** — seeded with
real ICAO airport coordinates, real airline callsign prefixes, real great-circle
geometry and a real diurnal traffic curve — and it is labelled
`◆ SYNTHETIC — MODELLED, NOT OBSERVED` on screen at all times. Swap in ground
truth with `fetch_opensky.py` and that badge turns green by itself.

I also could not verify "Operation Epic Fury" as a real named operation, so the
event times are treated as scenario parameters, not claims. Only the first pin's
timestamp was specified; the other three are assumptions, and all four sit in one
editable block at the top of the script.

---

## What you're looking at

The model doesn't script the collapse — it **emerges**. A flight is cancelled if
its origin, destination, or great-circle path intersects an airspace that is
closed at its departure time. Aircraft already airborne when an airspace shuts
turn toward the nearest open field. Everything else is scaled by a regional
avoidance factor. Airspace closures do the rest.

| | |
|---|---|
| Peak traffic (27 Feb) | **667** aircraft in box |
| Pre-strike mean | **546** |
| Floor (1 Mar) | **62** — **−89%** |
| In-flight diversions | **441** |
| Flights simulated | ~13,000 across 120 hours |

At the floor, military traffic outnumbers commercial.

### Aircraft you will still see inside a closed airspace

Three things legitimately appear inside a red zone. Only one of them was ever a bug.

- **Yellow — military.** Deliberately exempt from every closure. As commercial
  traffic drains, military becomes the majority of what's moving; by 1 Mar it
  outnumbers commercial 33 to 29. That inversion is the point of the colour split.
- **Orange — diverting.** Aircraft caught airborne when the airspace shut. They
  are inside it because they are *leaving* it, turning for the nearest open field.
- **Faint blue dots — the ghost layer** (on by default). Yesterday's traffic at
  the same clock time, drawn headingless and trail-less so it reads as a haze of
  absence. Press `G` to switch it off. This is the one most easily mistaken for
  live aircraft still flying the corridor.

Everything else was a genuine defect, now fixed: closures were evaluated at the
start of each spawn hour rather than at each flight's actual departure instant,
so aircraft departing in the 59 minutes after an event launched into airspace
that had already shut — and the diversion pass ignored them, because it only
turns aircraft that were already airborne. Path sampling was also too coarse
(~280 km between samples on a long route, wider than Kuwait) and missed narrow
FIR crossings entirely. Verified across all 187 snapshots that have closures:
**zero** non-diverting commercial aircraft inside closed airspace.

### Timeline

| Event | Time (UTC) | Effect |
|---|---|---|
| Strikes begin | 28 Feb 01:15 | *(the one specified time)* |
| Iran no-fly zone | 28 Feb 02:50 | Iran FIR closed |
| Gulf airspaces close | 28 Feb 05:30 | Iraq, Kuwait, UAE closed |
| Partial reopening | 02 Mar 12:00 | UAE + Kuwait reopen; traffic trickles back |

---

## Controls

Two views: a draggable **globe** with lifted origin→destination arcs, and a
**flat regional map** with hatched closed-airspace overlays.

| Key | Action |
|---|---|
| `V` | Globe ↔ map |
| `Space` | Play / pause |
| `← →` | Step one 30-min snapshot |
| `1`–`5` | Speed: 1× · 10× · 30× · 300× · 1800× |
| `R` / `G` | Toggle route arcs / ghost layer |
| drag · wheel | Spin the globe (or pan the map) · zoom |

**Hover any aircraft** to light up its full route with origin and destination
labelled. The timeline is a stacked density ridge — commercial, diverting and
military — so the cliff is visible before you press play. Click or drag to scrub.

The **ghost layer** overlays the previous day's traffic at the same clock time:
the faint dots are the flights that should have been there.

### Deep links

Any moment is shareable:

```
epic_fury_skies.html?t=29.5&view=map     # the moment the Gulf closes
epic_fury_skies.html?t=72&view=globe     # the floor
epic_fury_skies.html?t=8&play=1          # peak traffic, rolling
```

`t` is hours from 27 Feb 00:00 UTC. Also accepts `lon`, `lat`, `play`.

---

## Swapping in real data

```bash
pip install requests trino

set OPENSKY_CLIENT_ID=...
set OPENSKY_CLIENT_SECRET=...

# Verify your credentials against the last hour of real traffic
python fetch_opensky.py --live --minutes 55 --inject epic_fury_skies.html

# The actual scenario window — needs Trino access
set OPENSKY_TRINO_USER=...
set OPENSKY_TRINO_PASSWORD=...
python fetch_opensky.py --historical --inject epic_fury_skies.html
```

`--inject` rewrites the `FLIGHT_DATA` block inside the HTML. The renderer detects
it, bypasses the traffic model, flies the observed tracks instead, and flips the
badge to `● OPENSKY OBSERVED DATA`. Snapshots are stitched into per-`icao24`
tracks and split on gaps over 90 minutes; military is inferred from callsign
prefix. Trino access is requested at
[opensky-network.org/data/trino](https://opensky-network.org/data/trino).

If you inject a **live** capture, update the `T0` / `T1` constants at the top of
the script to the range the fetcher prints — the timeline still describes
February.

---

## How it's built

No Leaflet, and deliberately so: a tile layer means a tile server, which breaks
"self-contained," and Leaflet's DOM markers will not animate ~800 aircraft with
comet trails at 60 fps. Instead it's a custom canvas renderer with two
projections — orthographic globe and Mercator — over **embedded Natural Earth
geometry** (1:50m clipped to the region, 1:110m for the rest of the world),
Douglas–Peucker simplified to ~107 KB of the 180 KB file.

Performance work that mattered, at the 771-aircraft peak:

- Trails were ~8,500 individual `stroke()` calls. Batching by
  (segment × class) cut that to 33.
- `shadowBlur` on every mark → additive bloom discs, 3 fills.
- Chevrons rotate by hand into one shared path per class, 3 fills.
- Each trail sample round-tripped vector→lat/lon→vector. Projecting vectors
  directly, with each flight's arc angle precomputed at build time, removed six
  transcendentals per point.
- The globe basemap and density ridge are cached, not redrawn per frame.

Net: **19 fps → ~60 fps** at peak, 278 fps once traffic collapses.

Everything is deterministic — a seeded PRNG means every reload is identical.
