#!/usr/bin/env python3
"""Undervisited Radar: rank the next Roblox breakout.

Reads one snapshot ({"snapshot_date": ..., "games": [...]}) and writes
{"ranked": [...]}: at most ten eligible game ids (visits under 25,000)
expected to pass 100,000 total visits within the 30 days after the
snapshot, likeliest first.

Method
------
For every eligible game the program projects its visits 30 days out:

* ``recent_level`` -- a recency-weighted mean of the last four daily
  counts.  A last day above twice the mean of the three days before it
  is capped at twice that mean, so one freak day cannot set the level.
* ``growth_slope`` -- a weighted least-squares slope of log daily visits
  over the last seven days, clamped to [-0.06, 0.20] per day.
* ``project_total`` -- compounds the damped slope for the first 12 days
  and then holds the day-12 rate for the remaining 18 days, scaled by
  the recent level and by a quality factor built from the favorites
  ratio, the average session length and (for very young games) a
  fast-growth bonus.

Two guards keep the projection honest:

* Fade / spike guard -- when the last three days fall well below the
  earlier peak, or when the last two days average at least 2.5x the
  seven-day mean (a spike that is about to fade), positive growth is
  zeroed and the projection is scaled down by 0.8.
* Level bar -- a game whose recent level is above 1,500 daily visits
  may only be picked when its projection is at least 150,000, so a big
  but flat game cannot crowd out genuinely growing small games.

Selection: games projected at or above 100,000 are ranked first; while
fewer than ten are found and the whole platform is drifting up, games
projected at 80,000-100,000 fill the remaining slots.  When nothing
reaches 100,000 the program answers with at most three games projected
at 78,000 or more, and only on a week that is not drifting down hard;
otherwise it answers with an empty list, which is the right answer on
a week where nothing breaks out.

Only the Python standard library is used.  The program is fully
deterministic: no randomness, no network, no clock, no environment
input.
"""

import glob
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


def _num(value, default=0.0):
    """Return float(value), or default when it is not a finite number."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return number


def recent_level(daily):
    """Recency-weighted mean of the last four daily counts.

    A last day above twice the mean of the three days before it is
    capped at twice that mean, so a one-day spike cannot set the level.
    """
    window = [_num(v) for v in daily[-4:]]
    if not window:
        return 0.0
    if len(window) >= 4 and window[-1] > 0.0:
        previous = sum(window[-4:-1]) / 3.0
        if window[-1] > 2.0 * previous:
            window[-1] = 2.0 * previous
    weights = range(1, len(window) + 1)
    weighted = sum(v * w for v, w in zip(window, weights))
    return weighted / sum(weights)


def growth_slope(daily):
    """Weighted log-linear slope of the last seven daily counts.

    Each usable day (count > 0) is a point (i, log(count)) with weight
    i + 1, so recent days pull harder.  Returns 0.0 with fewer than
    three points or a degenerate fit, clamped to [-0.06, 0.20].
    """
    points = []
    for i, raw in enumerate(daily[-7:]):
        value = _num(raw)
        if value > 0.0:
            points.append((float(i), math.log(value), float(i + 1)))
    if len(points) < 3:
        return 0.0
    sw = sum(w for _, _, w in points)
    sx = sum(w * x for x, _, w in points)
    sy = sum(w * y for _, y, w in points)
    sxx = sum(w * x * x for x, _, w in points)
    sxy = sum(w * x * y for x, y, w in points)
    denom = sw * sxx - sx * sx
    if denom <= 0.0:
        return 0.0
    slope = (sw * sxy - sx * sy) / denom
    return max(-0.06, min(0.20, slope))


def project_total(visits, daily, fav_ratio, session, age):
    """Project a game's total visits 30 days after the snapshot.

    Compounds the damped growth slope for the first 12 days, then
    holds the day-12 daily rate for the remaining 18 days, scaled by
    the recent level and a quality factor.  The fade / spike guards
    zero positive growth and scale the projection by 0.8 when the
    recent days fall well below the earlier peak or spike far above
    the seven-day mean.
    """
    d = [_num(v) for v in daily]
    level = recent_level(d)
    if level <= 0.0:
        return float(visits)
    slope = growth_slope(d)
    fade = 1.0
    if len(d) > 3:
        last3 = sum(d[-3:]) / 3.0
        peak = max(d[:-3])
        if peak > 0.0 and last3 < 0.6 * peak:
            slope = min(slope, 0.0)
            fade = 0.8
    if len(d) >= 7:
        last2 = sum(d[-2:]) / 2.0
        avg7 = sum(d[-7:]) / 7.0
        if avg7 > 0.0 and last2 >= 2.5 * avg7:
            slope = min(slope, 0.0)
            fade = 0.8
    slope = max(-0.06, min(0.20, slope)) * 0.75
    g = 1.0 + slope
    total = 0.0
    term = 1.0
    for _ in range(GROWTH_DAYS):
        term *= g
        total += term
    total += (HORIZON - GROWTH_DAYS) * term
    quality = 1.0
    if fav_ratio > 0.0:
        quality *= max(0.8, min(1.25, (fav_ratio / 0.07) ** 0.2))
    if session > 0.0:
        quality *= max(0.85, min(1.15, (session / 8.0) ** 0.15))
    if age <= 5 and slope > 0.05:
        quality *= 1.1
    quality = max(0.7, min(1.4, quality))
    return visits + fade * quality * level * total


def platform_drift(games):
    """Overall drift of the platform's daily visits.

    Sums the first three and the last three daily counts over every
    game with at least six daily counts and returns the relative
    change; 0.0 when there is no usable game or the first sum is 0.
    """
    first = 0.0
    last = 0.0
    usable = 0
    for game in games:
        if not isinstance(game, dict):
            continue
        daily = game.get("daily_visits") or []
        if len(daily) < 6:
            continue
        counts = [max(0.0, _num(v)) for v in daily]
        first += sum(counts[:3])
        last += sum(counts[-3:])
        usable += 1
    if usable == 0 or first <= 0.0:
        return 0.0
    return (last - first) / first


def forecast(snapshot):
    """Rank the eligible games expected to pass 100,000 visits.

    Returns at most ten game ids, likeliest first.  Games projected
    at or above 100,000 rank first; while fewer than ten are found and
    the platform is drifting up, games at 80,000-100,000 fill the
    remaining slots.  When nothing reaches 100,000 the answer is at
    most three games projected at 78,000 or more, and only on a week
    that is not drifting down hard; otherwise the answer is empty.
    """
    games = snapshot.get("games") if isinstance(snapshot, dict) else []
    if not isinstance(games, list):
        games = []
    scored = []
    for game in games:
        if not isinstance(game, dict):
            continue
        gid = game.get("id")
        if not isinstance(gid, str):
            continue
        visits = _num(game.get("visits"))
        if visits >= ELIGIBLE_MAX:
            continue
        daily = game.get("daily_visits") or []
        d = [max(0.0, _num(v)) for v in daily]
        favorites = _num(game.get("favorites"))
        fav_ratio = favorites / visits if visits > 0.0 else 0.0
        session = _num(game.get("avg_session_min"), 5.0)
        try:
            age = int(game.get("days_since_release", 30))
        except (TypeError, ValueError):
            age = 30
        total = project_total(visits, d, fav_ratio, session, age)
        level = recent_level(d)
        scored.append((total, gid, level))
    scored.sort(key=lambda item: (-item[0], item[1]))
    drift = platform_drift(games)

    def passes_bar(total, level):
        return level <= 1500.0 or total >= 150000.0

    main = [
        gid for total, gid, level in scored
        if total >= TARGET and passes_bar(total, level)
    ][:MAX_PICKS]
    if main:
        if len(main) < MAX_PICKS and drift > 0.05:
            extra = [
                gid for total, gid, level in scored
                if NEAR <= total < TARGET and passes_bar(total, level)
            ]
            main = (main + extra)[:MAX_PICKS]
        return main
    if drift >= -0.20 and scored and scored[0][0] >= NEAR:
        return [
            gid for total, gid, level in scored
            if total >= 78000.0 and passes_bar(total, level)
        ][:3]
    return []


def find_case():
    """Locate the input and output files for this run.

    Two arguments give input and output directly; one argument takes
    the output next to the input with a ".out" suffix; with no
    arguments the first sorted "*.in" file under /input, then input/,
    then the working directory is used.  Returns (None, None) when
    no input file is found.
    """
    args = sys.argv[1:]
    if len(args) >= 2:
        return args[0], args[1]
    if len(args) == 1:
        return args[0], os.path.splitext(args[0])[0] + ".out"
    for in_dir, out_dir in (("/input", "/output"), ("input", "output")):
        matches = sorted(glob.glob(os.path.join(in_dir, "*.in")))
        if matches:
            stem = os.path.splitext(os.path.basename(matches[0]))[0]
            return matches[0], os.path.join(out_dir, stem + ".out")
    matches = sorted(glob.glob("*.in"))
    if matches:
        return matches[0], os.path.splitext(matches[0])[0] + ".out"
    return None, None


def main():
    """Read the snapshot, rank it, and write {"ranked": [...]}."""
    in_path, out_path = find_case()
    if in_path is None or out_path is None:
        return
    try:
        with open(in_path, "r", encoding="utf-8-sig") as handle:
            snapshot = json.load(handle)
        ranked = forecast(snapshot)
    except Exception:
        ranked = []
    try:
        parent = os.path.dirname(out_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"ranked": ranked}) + "\n")
    except Exception:
        pass


if __name__ == "__main__":
    main()
