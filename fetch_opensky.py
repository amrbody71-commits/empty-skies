#!/usr/bin/env python3
"""
fetch_opensky.py — pull real aircraft tracks and inject them into
epic_fury_skies.html, replacing the built-in traffic model.

WHY TWO MODES
-------------
OpenSky's REST API will NOT serve the Feb-Mar 2026 window. Per the official
docs (https://openskynetwork.github.io/opensky-api/rest.html):

    Authenticated users: State vectors up to 1 hour in the past.
    Requests with t < now - 3600 return 400 Bad Request.

So historical reconstruction has to go through OpenSky's Trino interface,
which exposes the raw `state_vectors_data4` table with full history.
Trino access is granted to registered users on request; see
https://opensky-network.org/data/trino

  --live        Sanity-check your credentials against the last hour of
                real traffic over the bounding box. Works for any account.
  --historical  Reconstruct the actual scenario window from Trino.

AUTH
----
Username/password auth was retired. You now create an API client and get a
client_id / client_secret pair at:
    https://opensky-network.org/my-opensky/api-client

    set OPENSKY_CLIENT_ID=...
    set OPENSKY_CLIENT_SECRET=...
    (Trino additionally: OPENSKY_TRINO_USER / OPENSKY_TRINO_PASSWORD)

USAGE
-----
    python fetch_opensky.py --live --minutes 55
    python fetch_opensky.py --historical
    python fetch_opensky.py --historical --inject epic_fury_skies.html
"""

import argparse, json, os, sys, time, datetime as dt
from collections import defaultdict

try:
    import requests
except ImportError:
    sys.exit("pip install requests")

# ── Scenario window — matches the constants at the top of the HTML ──────────
T0   = dt.datetime(2026, 2, 27, 0,  0, tzinfo=dt.timezone.utc)
T1   = dt.datetime(2026, 3,  3, 23, 59, tzinfo=dt.timezone.utc)
STEP = 30 * 60                      # 30-minute state-vector cadence
BBOX = dict(lamin=20.0, lamax=45.0, lomin=25.0, lomax=65.0)

TOKEN_URL = ("https://auth.opensky-network.org/auth/realms/opensky-network"
             "/protocol/openid-connect/token")
API = "https://opensky-network.org/api"

# Callsign prefixes that indicate military / state aircraft.
MIL_PREFIXES = (
    "RCH", "CNV", "DOOM", "HOSS", "ESSO", "TOGA", "BOLT", "GRIM", "RAIDR",
    "SLAM", "VADER", "MAGIC", "KING", "SPUR", "TITAN", "VIPER", "SNTRY",
    "JAKE", "QID", "PYTON", "HAWK", "NATO", "FORTE", "HOMER", "DRAGN",
)


def is_military(callsign: str) -> bool:
    cs = (callsign or "").strip().upper()
    return any(cs.startswith(p) for p in MIL_PREFIXES)


class TokenManager:
    """Client-credentials token with refresh. Tokens last 30 minutes."""

    def __init__(self, cid, secret):
        self.cid, self.secret = cid, secret
        self._tok, self._exp = None, 0

    def token(self):
        if self._tok and time.time() < self._exp - 60:
            return self._tok
        r = requests.post(TOKEN_URL, data={
            "grant_type": "client_credentials",
            "client_id": self.cid,
            "client_secret": self.secret,
        }, timeout=30)
        if r.status_code != 200:
            sys.exit(f"Auth failed ({r.status_code}): {r.text[:300]}")
        j = r.json()
        self._tok = j["access_token"]
        self._exp = time.time() + j.get("expires_in", 1800)
        return self._tok

    def headers(self):
        return {"Authorization": f"Bearer {self.token()}"}


# ── Live mode ──────────────────────────────────────────────────────────────

def fetch_live(tm, minutes):
    """Sample the last `minutes` of traffic. Proves the credentials work and
    produces a real, playable dataset — just of today rather than February."""
    now = int(time.time())
    minutes = min(minutes, 58)                      # 1-hour hard limit
    stamps = list(range(now - minutes * 60, now + 1, 300))   # every 5 min
    snaps = []
    for i, ts in enumerate(stamps):
        p = dict(BBOX, time=ts - (ts % 5), extended=1)
        r = requests.get(f"{API}/states/all", params=p,
                         headers=tm.headers(), timeout=45)
        if r.status_code == 400:
            print(f"  400 at {ts} — outside the 1-hour window", file=sys.stderr)
            continue
        if r.status_code == 429:
            print("  rate limited; backing off 20s", file=sys.stderr)
            time.sleep(20)
            continue
        r.raise_for_status()
        j = r.json()
        snaps.append((j.get("time", ts), j.get("states") or []))
        print(f"  [{i+1}/{len(stamps)}] {dt.datetime.utcfromtimestamp(ts):%H:%M:%S}"
              f"  {len(j.get('states') or [])} aircraft", file=sys.stderr)
        time.sleep(1.0)
    return snaps


# ── Historical mode (Trino) ────────────────────────────────────────────────

TRINO_SQL = """
SELECT time, icao24, callsign, lon, lat, baroaltitude, velocity
FROM minio.osky.state_vectors_data4
WHERE hour BETWEEN {h0} AND {h1}
  AND time BETWEEN {t0} AND {t1}
  AND time %% {step} = 0
  AND lat BETWEEN {lamin} AND {lamax}
  AND lon BETWEEN {lomin} AND {lomax}
  AND onground = false
ORDER BY time
"""


def fetch_historical():
    try:
        import trino
    except ImportError:
        sys.exit("pip install trino")

    user = os.environ.get("OPENSKY_TRINO_USER")
    pw = os.environ.get("OPENSKY_TRINO_PASSWORD")
    if not user or not pw:
        sys.exit("Set OPENSKY_TRINO_USER and OPENSKY_TRINO_PASSWORD.\n"
                 "Request Trino access: https://opensky-network.org/data/trino")

    t0, t1 = int(T0.timestamp()), int(T1.timestamp())
    sql = TRINO_SQL.format(
        h0=t0 - (t0 % 3600), h1=t1 - (t1 % 3600),
        t0=t0, t1=t1, step=STEP, **BBOX)

    conn = trino.dbapi.connect(
        host="trino.opensky-network.org", port=443, user=user,
        http_scheme="https", catalog="minio", schema="osky",
        auth=trino.auth.BasicAuthentication(user, pw))
    cur = conn.cursor()
    print("Running Trino query (this scans a lot of data; be patient)…",
          file=sys.stderr)
    cur.execute(sql)

    by_time = defaultdict(list)
    n = 0
    for tm_, icao, cs, lon, lat, alt, vel in cur.fetchall():
        by_time[int(tm_)].append([icao, cs, None, None, None, lon, lat,
                                  None, None, vel, None, None, alt])
        n += 1
    print(f"  {n} state vectors across {len(by_time)} snapshots", file=sys.stderr)
    return sorted(by_time.items())


# ── Snapshot list → per-aircraft tracks ────────────────────────────────────

def to_tracks(snaps, gap=5400):
    """Stitch snapshots into per-ICAO24 tracks, splitting on long gaps so a
    returning aircraft doesn't get one implausible straight-line segment."""
    seen = defaultdict(list)
    for ts, states in snaps:
        for s in states:
            icao, cs, lon, lat = s[0], s[1], s[5], s[6]
            if lon is None or lat is None:
                continue
            alt = s[13] if len(s) > 13 and s[13] is not None else s[7]
            alt_ft = round((alt or 10668) * 3.28084)
            kt = round((s[9] or 0) * 1.94384)
            seen[icao].append([int(ts), round(lon, 4), round(lat, 4),
                               alt_ft, kt, (cs or "").strip()])

    flights = []
    for icao, pts in seen.items():
        pts.sort(key=lambda p: p[0])
        seg = [pts[0]]
        for prev, cur in zip(pts, pts[1:]):
            if cur[0] - prev[0] > gap:
                if len(seg) >= 2:
                    flights.append((icao, seg))
                seg = []
            seg.append(cur)
        if len(seg) >= 2:
            flights.append((icao, seg))

    out = []
    for icao, seg in flights:
        cs = next((p[5] for p in seg if p[5]), "") or icao.upper()
        out.append({
            "cs": cs,
            "nm": "MILITARY" if is_military(cs) else "COMMERCIAL",
            "cat": 1 if is_military(cs) else 0,
            "tr": [[p[0], p[1], p[2], p[3], p[4]] for p in seg],
        })
    out.sort(key=lambda f: f["tr"][0][0])
    return out


# ── Inject into the HTML ───────────────────────────────────────────────────

BEGIN = "/* ===== FLIGHT_DATA:BEGIN ===== */"
END = "/* ===== FLIGHT_DATA:END ===== */"


def inject(html_path, payload):
    with open(html_path, encoding="utf-8") as fh:
        html = fh.read()
    block = (BEGIN + "\nconst FLIGHT_DATA = "
             + json.dumps(payload, separators=(",", ":")) + ";\n" + END)
    if BEGIN in html and END in html:
        pre, rest = html.split(BEGIN, 1)
        html = pre + block + rest.split(END, 1)[1]
    else:
        html = html.replace("<script>", "<script>\n" + block + "\n", 1)
    with open(html_path, "w", encoding="utf-8") as fh:
        fh.write(html)
    print(f"Injected {len(payload['flights'])} tracks into {html_path}",
          file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--live", action="store_true",
                   help="last hour of real traffic (works on any account)")
    g.add_argument("--historical", action="store_true",
                   help="the Feb-Mar 2026 window, via Trino")
    ap.add_argument("--minutes", type=int, default=55)
    ap.add_argument("--out", default="flights.json")
    ap.add_argument("--inject", metavar="HTML",
                    help="write the tracks straight into the visualisation")
    a = ap.parse_args()

    if a.live:
        cid = os.environ.get("OPENSKY_CLIENT_ID")
        sec = os.environ.get("OPENSKY_CLIENT_SECRET")
        if not cid or not sec:
            sys.exit("Set OPENSKY_CLIENT_ID and OPENSKY_CLIENT_SECRET.\n"
                     "Create them at https://opensky-network.org/my-opensky/api-client")
        snaps = fetch_live(TokenManager(cid, sec), a.minutes)
        source = "OpenSky REST /states/all (live window)"
    else:
        snaps = fetch_historical()
        source = "OpenSky Trino state_vectors_data4"

    if not snaps:
        sys.exit("No data returned.")

    tracks = to_tracks(snaps)
    t_min = min(f["tr"][0][0] for f in tracks)
    t_max = max(f["tr"][-1][0] for f in tracks)
    payload = {
        "source": source,
        "fetched": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "bbox": BBOX,
        "t0": t_min, "t1": t_max,
        "flights": tracks,
    }

    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, separators=(",", ":"))
    print(f"{len(tracks)} tracks  ·  "
          f"{dt.datetime.utcfromtimestamp(t_min):%Y-%m-%d %H:%M} → "
          f"{dt.datetime.utcfromtimestamp(t_max):%H:%M} UTC  ·  {a.out}",
          file=sys.stderr)

    if a.inject:
        inject(a.inject, payload)
        print("NOTE: the HTML's T0/T1 constants still describe the scenario "
              "window. If you injected a live capture, set them to the "
              "printed range above.", file=sys.stderr)


if __name__ == "__main__":
    main()
