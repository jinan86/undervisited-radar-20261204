# Undervisited Radar: Rank the Next Roblox Breakout

![make.fun](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4.svg)
![rank](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/jinan86/undervisited-radar-20261204/rank.svg)
![reward](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/jinan86/undervisited-radar-20261204/reward.svg)

Entry for the make.fun bounty [Undervisited Radar: Rank the Next Roblox Breakout](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4).

## What it does

`main.py` reads one snapshot of Roblox game records from `/input/<id>.in`
and writes a ranked shortlist of the games under 25,000 total visits most
likely to pass 100,000 visits within the 30 days after the snapshot to
`/output/<id>.out`, as `{"ranked": ["g123", ...]}` (at most 10 ids, most
likely first; an empty list when the week looks like a no-breakout week).

## How it forecasts

For each eligible game it estimates the visits the game will add over the
next 30 days and ranks by the projected total (current visits + projected
30-day visits):

- **Recent level** — recency-weighted mean of the last four daily visit
  counts. The most recent day is capped at twice the mean of the three
  days before it, so a single-day spike cannot inflate the level.
- **Growth** — recency-weighted log-linear slope of the last seven daily
  counts, clamped to −6%…+20% a day and shrunk 25% toward flat, so
  explosive extrapolations stay grounded in the recent level.
- **Persistence** — growth is assumed to last 12 more days, then the
  daily rate holds flat for the remaining 18 days.
- **Fading spike** — when the last three days average under 60% of the
  earlier peak, growth is capped at zero and the level is discounted
  20%: a spike that already faded does not come back.
- **Staying power** — the projection is scaled by the favorites share
  (`favorites / visits`) and the average session length, both with
  small bounded exponents; new launches (≤ 5 days old) with real growth
  get a small boost.

Only games whose projected total reaches 100,000 are listed. In a viral
week — the whole platform's daily visits drifting up — the list is topped
up to 10 with games projecting at least 80,000, since more than 10 games
break out there and extra picks are free. When nothing reaches 100,000 the
week may be a no-breakout week: an empty list is answered unless the
platform is not clearly shrinking and the best game still projects at
least 80,000, in which case the top three near-threshold games are listed.

## Running it

```sh
python3 main.py            # reads /input/<id>.in, writes /output/<id>.out
python3 main.py in.json out.json   # explicit paths
```

Python 3.13, standard library only. No network, no randomness, fully
deterministic: two runs write byte-identical output. A snapshot of a few
hundred games takes milliseconds, far inside the 2-second cap per case.

## License

MIT — see [LICENSE](LICENSE).
