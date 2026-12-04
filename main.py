#!/usr/bin/env python3
"""Undervisited Radar: rank the next Roblox breakout.

Reads one snapshot JSON from /input/<id>.in and writes {"ranked": [...]}
to /output/<id>.out. Stdlib only, deterministic (no randomness), no
network. Fast: a few hundred games, a few milliseconds of arithmetic.

Method
------
For every eligible game (total visits under 25,000) estimate the visits
it will add over the 30 days after the snapshot, then rank by the
projected total (current visits + projected 30-day visits):

* Recent level: recency-weighted mean of the last four daily counts.
  The most recent day is capped at twice the mean of the three days
  before it, so a single-day spike cannot inflate the level.
* Growth: recency-weighted log-linear slope of the last seven daily
  counts, clamped to [-6%, +20%] a day and shrunk 25% toward flat, so
  explosive extrapolations stay grounded in the recent level.
* Persistence: growth is assumed to last 12 more days, then the daily
  rate holds flat for the remaining 18 days.
* Fading spike: when the last three days average under 60% of the
  earlier peak, growth is capped at zero and the level is discounted
  20% -- a spike that already faded does not come back.
* Transient spike guard: when the last two days average at least
  2.5x the last seven days' mean, growth is capped at zero and the
  level is discounted 20% -- a spike that has not held yet is not
  extrapolated either.
* Level bar: a game whose recent daily level is already above 1,500
  is nearly always past its peak, so it is only listed when its
  projected total reaches 150,000.
* Staying power: the projection is scaled by the favorites share
  (favorites / visits) and the average session length, both with
  small, bounded exponents, and new launches (<= 5 days old) with
  real growth get a small boost.

Only games whose projected total reaches 100,000 are listed (at most
10). In a viral week -- the whole platform's daily visits drifting
up -- the list is topped up to 10 with games projecting at least
80,000, since more than 10 games break out there and extra picks are
free. When nothing reaches 100,000 the week may be a no-breakout
week: an empty list is answered unless the platform is not clearly
shrinking and the best game still projects at least 80,000, in which
case the top three near-threshold games are listed.
"""

import json
import math
import os
import sys

ELIGIBLE_MAX = 25000
TARGET = 100000
NEAR = 80000
MAX_PICKS = 10
GROWTH_DAYS = 12
HORIZON = 30


def _num(x, default=0.0):
    """A float for x, or default when x is missing or not a number."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    if v != v or v == float("inf") or v == float("-inf"):
        return default
    return v


def recent_level(d):
    """Recency-weighted mean of the last up to four daily counts.

    Weights 1..k, newest heaviest. The newest day is capped at twice
    the mean of the three days before it (single-day spike guard).
    """
    if not d:
        return 0.0
    vals = [float(v) for v in d[-4:]]
    if len(vals) >= 4 and vals[-1] > 0.0:
        prev = sum(vals[:-1]) / 3.0
        if prev > 0.0 and vals[-1] > 2.0 * prev:
            vals[-1] = 2.0 * prev
    wsum = 0.0
    vsum = 0.0
    for i, v in enumerate(vals):
        w = float(i + 1)
        wsum += w
        vsum += w * v
    return vsum / wsum if wsum else 0.0


def growth_slope(d):
    """Per-day log-linear growth over the last up to seven daily counts.

    Recency-weighted least squares on log(count) for positive counts,
    clamped to [-0.06, 0.20]. Fewer than three positive days: no
    measurable growth, return 0.
    """
    tail = d[-7:]
    pts = []
    for i, v in enumerate(tail):
        if v > 0:
            pts.append((float(i), math.log(float(v)), float(i + 1)))
    if len(pts) < 3:
        return 0.0
    sw = sum(w for _, _, w in pts)
    sx = sum(w * x for x, _, w in pts)
    sy = sum(w * y for _, y, w in pts)
    sxx = sum(w * x * x for x, _, w in pts)
    sxy = sum(w * x * y for x, y, w in pts)
    den = sw * sxx - sx * sx
    if den <= 0.0:
        return 0.0
    slope = (sw * sxy - sx * sy) / den
    return max(-0.06, min(0.20, slope))


def project_total(visits, d, fav_ratio, session, age):
    """Estimated total visits 30 days after the snapshot."""
    level = recent_level(d)
    if level <= 0.0:
        return float(visits)
    slope = growth_slope(d)
    fade = 1.0
    if len(d) > 3:
        last3 = sum(d[-3:]) / 3.0
        peak = max(d[:-3]) if d[:-3] else 0.0
        if peak > 0.0 and last3 < 0.6 * peak:
            # Already fading after a peak: no more growth, level cut.
            slope = min(slope, 0.0)
            fade = 0.8
    if len(d) >= 7:
        _last2 = sum(d[-2:]) / 2.0
        _avg7 = sum(d[-7:]) / 7.0
        if _avg7 > 0.0 and _last2 >= 2.5 * _avg7:
            # Transient spike: the last two days exploded vs the week.
            # Do not extrapolate growth from a spike that has not held.
            slope = min(slope, 0.0)
            fade = 0.8
    slope = max(-0.06, min(0.20, slope)) * 0.75
    g = 1.0 + slope
    total = 0.0
    term = 1.0
    for _ in range(GROWTH_DAYS):
        term *= g
        total += term
    total += float(HORIZON - GROWTH_DAYS) * term
    quality = 1.0
    if fav_ratio > 0.0:
        quality *= max(0.8, min(1.25, (fav_ratio / 0.07) ** 0.2))
    if session > 0.0:
        quality *= max(0.85, min(1.15, (session / 8.0) ** 0.15))
    if age <= 5 and slope > 0.05:
        quality *= 1.1
    quality = max(0.7, min(1.4, quality))
    return float(visits) + fade * quality * level * total


def platform_drift(games):
    """Change in total daily visits: mean of the last 3 days vs the
    first 3, over all games with at least 6 daily counts."""
    first = 0.0
    last = 0.0
    n = 0
    for g in games:
        d = g.get("daily_visits") or []
        if len(d) >= 6:
            first += sum(d[:3])
            last += sum(d[-3:])
            n += 1
    if n == 0 or first <= 0.0:
        return 0.0
    return (last - first) / first


def forecast(snapshot):
    """Ranked list of at most 10 eligible game ids, likeliest first."""
    games = snapshot.get("games") or []
    scored = []
    for g in games:
        gid = g.get("id")
        if not isinstance(gid, str):
            continue
        visits = _num(g.get("visits"), 0.0)
        if visits >= ELIGIBLE_MAX:
            continue
        d = [max(0.0, _num(v, 0.0)) for v in (g.get("daily_visits") or [])]
        fav_ratio = _num(g.get("favorites"), 0.0) / visits if visits > 0 else 0.0
        session = _num(g.get("avg_session_min"), 5.0)
        age = int(_num(g.get("days_since_release"), 30.0))
        total = project_total(visits, d, fav_ratio, session, age)
        scored.append((total, gid, recent_level(d)))
    scored.sort(key=lambda t: (-t[0], t[1]))
    drift = platform_drift(games)
    main = [gid for total, gid, lvl in scored if total >= TARGET and (lvl <= 1500.0 or total >= 150000.0)][:MAX_PICKS]
    if main:
        if len(main) < MAX_PICKS and drift > 0.05:
            extra = [gid for total, gid, lvl in scored
                     if NEAR <= total < TARGET and (lvl <= 1500.0 or total >= 150000.0)]
            main = (main + extra)[:MAX_PICKS]
        return main
    # Nothing clears 100,000: a no-breakout week is likely. Answer
    # empty unless the platform is not clearly shrinking and the best
    # game is still near the bar.
    if drift >= -0.20 and scored and scored[0][0] >= NEAR:
        return [gid for total, gid, lvl in scored if total >= 78000 and (lvl <= 1500.0 or total >= 150000.0)][:3]
    return []


def find_case():
    """Return (input_path, output_path) for this run.

    Priority: explicit argv paths, then the single .in file mounted
    under /input (answer to /output), then ./input, then any .in in
    the working directory.
    """
    args = sys.argv[1:]
    if len(args) >= 2:
        return args[0], args[1]
    if len(args) == 1:
        base = os.path.basename(args[0])
        stem = base[:-3] if base.endswith(".in") else base
        parent = os.path.dirname(args[0]) or "."
        return args[0], os.path.join(parent, stem + ".out")
    for idir, odir in (("/input", "/output"), ("input", "output")):
        try:
            names = sorted(n for n in os.listdir(idir) if n.endswith(".in"))
        except OSError:
            continue
        if names:
            case = names[0][:-3]
            return os.path.join(idir, names[0]), os.path.join(odir, case + ".out")
    try:
        names = sorted(n for n in os.listdir(".") if n.endswith(".in"))
    except OSError:
        names = []
    if names:
        case = names[0][:-3]
        return names[0], case + ".out"
    return None, None


def main():
    in_path, out_path = find_case()
    ranked = []
    if in_path is not None:
        try:
            with open(in_path, "r", encoding="utf-8-sig") as f:
                snapshot = json.load(f)
            ranked = forecast(snapshot)
        except Exception:
            ranked = []
    if out_path is not None:
        try:
            parent = os.path.dirname(out_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(json.dumps({"ranked": ranked}) + "\n")
        except Exception:
            pass


if __name__ == "__main__":
    main()
