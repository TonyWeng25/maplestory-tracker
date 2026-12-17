# Maple Tracker — © 2026 Tony WENG. All rights reserved. Unauthorized copying or reuse is prohibited (see LICENSE).
"""Synthetic history for trying the dashboard and the notebook before real data accumulates.

Writes to a SEPARATE database (data/demo.db) — never mixed with real snapshots.
Saffronyx's last demo day matches the real snapshot of 2026-12-04; earlier days are simulated.
Two fictional characters (DemoBishop, DemoHero) show the multi-character views.
Also simulated: ~100 class peers per character over the last 30 days, so the benchmark view
has something to show.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import numpy as np

from . import db, levels

DEMO_DB = db.ROOT / "data" / "demo.db"

PROFILES = [
    # name, region, world, job, end level, end exp, mean EXP/day,
    # end ranks (overall, world, class, class in world), legion, raid
    ("Saffronyx", "eu", 46, "Night Lord", 294, 239_672_638_617_841, 4.8e12, (390, 266, 38, 24), 10_055, 989_684_332),
    ("DemoBishop", "eu", 46, "Bishop", 271, 2_100_000_000_000, 0.09e12, (4_120, 2_310, 310, 175), 10_055, 989_684_332),
    ("DemoHero", "eu", 30, "Hero", 283, 21_000_000_000_000, 1.6e12, (1_480, 905, 120, 61), 8_420, 512_000_000),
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
            mult = (1.6 if d.weekday() >= 5 else 1.0)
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
                "rank_job": drift(ranks[2], .3), "rank_job_world": drift(ranks[3], .3), "exp_week": week_gain,
                "legion_level": legion - int(180 * (1 - progress)),
                "raid_power": int(raid * (0.82 + 0.18 * progress)),
                "achievement_score": 26_150 - int(900 * (1 - progress)),
                "fame": 222 - int(30 * (1 - progress)),
            })
        # Weekly guild content: Culvert slowly climbing
        for w in range(days // 7):
            wk = db.week_start(end) - timedelta(weeks=w)
            base = {"Saffronyx": 61_000, "DemoBishop": 18_000, "DemoHero": 34_000}[name]
            db.upsert_weekly(conn, name, wk.isoformat(),
                             culvert=int(base * (1 - 0.012 * w) * rng.uniform(.95, 1.05)),
                             note=None, now=datetime.now(timezone.utc).isoformat())
    _demo_peers(conn, rng, end)
    _demo_neighbours(conn, rng, end)
    conn.commit()
    conn.close()
    return path


def _demo_peers(conn, rng, end: date, days: int = 30, n: int = 100):
    """~100 simulated class-leaderboard neighbours per demo character (benchmark view)."""
    for name, region, wid, job, lvl, exp, mean, ranks, *_ in PROFILES:
        start_total = levels.total_exp(lvl, exp)
        for k in range(n):
            if k == n // 2:
                continue                                  # the character itself is captured below
            pace = mean * rng.lognormal(0, .8) * (0 if rng.random() < .15 else 1)   # 15 % inactive
            total = start_total * rng.uniform(.97, 1.03)
            for i in range(days, -1, -1):
                d = end - timedelta(days=i)
                total += pace * rng.lognormal(0, .5) * (rng.random() > .2)
                l, e = levels.level_from_total(int(total))
                conn.execute("INSERT OR REPLACE INTO class_peers VALUES (?,?,?,?,?,?,?,?,?)",
                             (d.isoformat(), region, job, f"Peer{job[:3]}{k:03d}", ranks[2] - n // 2 + k,
                              l, e, int(total), wid))
        for r in conn.execute("SELECT snapshot_date, level, exp, total_exp, rank_job FROM snapshots "
                              "WHERE character=? AND snapshot_date>=?",
                              (name, (end - timedelta(days=days)).isoformat())).fetchall():
            conn.execute("INSERT OR REPLACE INTO class_peers VALUES (?,?,?,?,?,?,?,?,?)",
                         (r[0], region, job, name, r[4], r[1], r[2], r[3], wid))
        # Ranks follow lifetime EXP each day, as on the real leaderboard
        for (d,) in conn.execute("SELECT DISTINCT snapshot_date FROM class_peers WHERE job=?", (job,)).fetchall():
            rows = conn.execute("SELECT name FROM class_peers WHERE job=? AND snapshot_date=? ORDER BY total_exp DESC",
                                (job, d)).fetchall()
            for i, (nm,) in enumerate(rows):
                conn.execute("UPDATE class_peers SET rank_job=? WHERE job=? AND snapshot_date=? AND name=?",
                             (ranks[2] - n // 2 + i, job, d, nm))


DEMO_NAMES = ["Aurelith", "Brisk", "Cobaltyx", "Dawnveil", "Emberly", "Frostnil", "Galewyn", "Hollowmint",
              "Ivoryn", "Jadeflick", "Kestrelle", "Lumenta", "Mossberry", "Nimbara", "Orchidae", "Pyrelle"]


def _demo_neighbours(conn, rng, end: date):
    """Fictional 2-above / 2-below neighbours on each leaderboard for the last demo day."""
    boards = {"overall": "rank_overall", "world": "rank_world", "job": "rank_job", "job_world": "rank_job_world"}
    k = 0
    for name, region, wid, job, *_ in PROFILES:
        s = conn.execute("SELECT * FROM snapshots WHERE character=? AND snapshot_date=?",
                         (name, end.isoformat())).fetchone()
        rows = []
        for board, col in boards.items():
            rank = s[col]
            for off in (-2, -1, 0, 1, 2):
                if rank + off < 1:
                    continue
                if off == 0:
                    rows.append({"board": board, "rank": rank, "name": name, "level": s["level"], "exp": s["exp"],
                                 "total_exp": s["total_exp"], "job": job, "world_id": wid})
                    continue
                total = int(s["total_exp"] * (1 - off * rng.uniform(.002, .012)))
                lvl, exp = levels.level_from_total(total)
                rows.append({"board": board, "rank": rank + off, "name": DEMO_NAMES[k % len(DEMO_NAMES)],
                             "level": lvl, "exp": exp, "total_exp": total,
                             "job": job if board.startswith("job") else rng.choice(["Hero", "Bishop", "Ren", "Lara"]),
                             "world_id": wid})
                k += 1
        db.replace_neighbours(conn, end.isoformat(), name, rows)
