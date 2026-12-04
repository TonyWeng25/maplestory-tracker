"""Synthetic history for trying the dashboard and the notebook before real data accumulates.

Writes to a SEPARATE database (data/demo.db) — never mixed with real snapshots.
Saffronyx's last demo day matches the real snapshot of 2026-12-04; earlier days are simulated.
Two fictional characters (DemoBishop, DemoHero) show the multi-character views.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import numpy as np

from . import db, levels

DEMO_DB = db.ROOT / "data" / "demo.db"

PROFILES = [
    # name, region, world, job, end level, end exp, mean EXP/day, end ranks (overall, world, job), legion, raid
    ("Saffronyx", "eu", 46, "Night Lord", 294, 239_672_638_617_841, 4.8e12, (390, 266, 38), 10_055, 989_684_332),
    ("DemoBishop", "eu", 46, "Bishop", 271, 2_100_000_000_000, 0.09e12, (4_120, 2_310, 310), 10_055, 989_684_332),
    ("DemoHero", "eu", 30, "Hero", 283, 21_000_000_000_000, 1.6e12, (1_480, 905, 120), 8_420, 512_000_000),
]


def generate(days: int = 120, end: date = date(2026, 12, 4), seed: int = 7, path=DEMO_DB):
    rng = np.random.default_rng(seed)
    if path.exists():
        path.unlink()
    conn = db.connect(path)
    for name, region, wid, job, lvl, exp, mean, ranks, legion, raid in PROFILES:
        # Daily gains: weekends ~1.6x, ~12 % rest days, lognormal noise
        dates = [end - timedelta(days=i) for i in range(days)][::-1]
        gains = []
        for d in dates:
            if rng.random() < 0.12:
                gains.append(0)
                continue
            mult = 1.6 if d.weekday() >= 5 else 1.0
            gains.append(int(mean * mult * rng.lognormal(0, 0.45)))
        end_total = levels.total_exp(lvl, exp)
        after = np.concatenate([np.cumsum(gains[::-1])[::-1][1:], [0]])  # EXP earned after day i
        img = None
        fixture = db.ROOT / "tests" / "fixtures" / "saffronyx_2026-12-04.json"
        if name == "Saffronyx" and fixture.exists():
            img = json.loads(fixture.read_text())["responses"]["Saffronyx"]["overall"]["characterImgURL"]
        db.upsert_character(conn, name, region, wid, {46: "Solis", 30: "Luna"}[wid], job,
                            img, dates[0].isoformat())
        conn.execute("UPDATE characters SET last_seen=? WHERE name=?", (end.isoformat(), name))
        for i, d in enumerate(dates):
            total = int(end_total - after[i])
            l, e = levels.level_from_total(total)
            progress = i / (len(dates) - 1)
            last_day = i == len(dates) - 1          # last day = exact real values, no noise
            drift = lambda r, spread: r if last_day else int(r * (1 + spread * (1 - progress)) * rng.uniform(.99, 1.01))  # noqa: E731
            monday = d - timedelta(days=d.weekday())
            week_gain = sum(gains[max(0, i - (d - monday).days): i + 1])
            db.upsert_snapshot(conn, {
                "character": name, "snapshot_date": d.isoformat(),
                "fetched_at": datetime.combine(d, datetime.min.time(), timezone.utc).isoformat(),
                "level": l, "exp": e, "exp_pct": levels.exp_pct(l, e), "total_exp": total,
                "job": job, "world_id": wid,
                "rank_overall": drift(ranks[0], .35), "rank_world": drift(ranks[1], .35),
                "rank_job": drift(ranks[2], .3), "exp_week": week_gain,
                "legion_level": legion - int(180 * (1 - progress)),
                "raid_power": int(raid * (0.82 + 0.18 * progress)),
                "achievement_score": 26_150 - int(900 * (1 - progress)),
                "fame": 222 - int(30 * (1 - progress)),
            })
        # Weekly guild content: Culvert slowly climbing, Flag Race fairly flat
        for w in range(days // 7):
            wk = (end - timedelta(days=end.weekday())) - timedelta(weeks=w)
            base = {"Saffronyx": 61_000, "DemoBishop": 18_000, "DemoHero": 34_000}[name]
            db.upsert_weekly(conn, name, wk.isoformat(),
                             culvert=int(base * (1 - 0.012 * w) * rng.uniform(.95, 1.05)),
                             flag_race=int(rng.choice([800, 900, 1000, 1000, 1000])),
                             note=None, now=datetime.now(timezone.utc).isoformat())
    conn.commit()
    conn.close()
    return path
