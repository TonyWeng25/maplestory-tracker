# Maple Tracker — © 2026 Tony WENG. All rights reserved. Unauthorized copying or reuse is prohibited (see LICENSE).
"""Data health: what the tracker should have recorded, what it did record, and what looks wrong."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from . import db
from .insights import FINAL_JOBS

# Values every daily snapshot should hold (the other boards are empty for a character who is not ranked there)
CORE = {"rank_overall": "overall rank", "rank_world": "world rank", "rank_job": "class rank",
        "rank_job_world": "class rank in world", "legion_level": "Legion"}
PEERS_EXPECTED = 95          # ~100 neighbours per class; a few leave the boards or change class
TABLES = {"snapshots": "Daily snapshots", "class_peers": "Class neighbours",
          "rank_neighbors": "Ranking neighbours", "weekly_manual": "Culvert scores",
          "demographics": "Demographics counts", "roster": "Lv 290+ lists"}
DATE_COL = {"weekly_manual": "week_start"}      # the others: snapshot_date


def _days(a: str, b: str) -> list[str]:
    x, y = date.fromisoformat(a), date.fromisoformat(b)
    return [(x + timedelta(days=i)).isoformat() for i in range((y - x).days + 1)]


# Status: ok, wait (still being collected), info (up to you, not a fault), warn, bad
def _check(status: str, title: str, text: str) -> dict:
    return {"status": status, "title": title, "text": text}


def _day(d) -> str:
    d = date.fromisoformat(str(d))
    return f"{d.day} {d:%B}"


def _plural(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def build(db_path=db.DEFAULT_DB, tracked: list[str] | None = None, no_culvert=(), now: datetime | None = None) -> dict | None:
    """`tracked`: characters still in the config (the others stopped on purpose: no missing day for them)."""
    now = now or datetime.now(timezone.utc)
    conn = db.connect(db_path)
    try:
        q = lambda sql, *p: pd.read_sql_query(sql, conn, params=p)  # noqa: E731
        snaps = q("SELECT * FROM snapshots ORDER BY character, snapshot_date")
        if snaps.empty:
            return None
        last = snaps.snapshot_date.max()
        wanted = {t.lower() for t in tracked} if tracked is not None else None

        # 1. One snapshot per character and per day, with its main values
        coverage, missing, partial, expected = [], 0, 0, 0
        since = {col: snaps[snaps[col].notna()].snapshot_date.min() for col in CORE}      # a board added later on
        for name, h in snaps.groupby("character", sort=False):
            if wanted is not None and name.lower() not in wanted:
                continue
            by_day = {r["snapshot_date"]: r for r in h.to_dict("records")}
            days = []
            for d in _days(min(by_day), last):
                r = by_day.get(d)
                lost = [label for col, label in CORE.items() if r is not None and pd.isna(r.get(col))
                        and isinstance(since[col], str) and d >= since[col]]
                days.append({"d": d, "s": "missing" if r is None else "partial" if lost else "ok",
                             **({"lost": lost} if lost else {})})
            missing += sum(x["s"] == "missing" for x in days)
            partial += sum(x["s"] == "partial" for x in days)
            expected += len(days)
            coverage.append({"name": name, "days": days})
        refresh = [{"d": d, "at": at} for d, at in snaps.groupby("snapshot_date").fetched_at.max().items()]

        # 2. Class neighbours
        peers = q("SELECT snapshot_date d, job, COUNT(*) n FROM class_peers GROUP BY 1, 2")
        peer_days = sorted(peers.d.unique())
        jobs = peers[peers.d == peer_days[-1]].job.tolist() if peer_days else []
        gaps = 0
        if peer_days:
            full = set(peers[peers.n >= PEERS_EXPECTED][["d", "job"]].itertuples(index=False, name=None))
            seen = peers.groupby("job").d.min().to_dict()
            gaps = sum((d, j) not in full for d in _days(peer_days[0], last) for j in jobs if d >= seen[j])

        # 3. Weekly counts and Lv 290+ lists
        demo = q("SELECT snapshot_date w, region, SUM(scope='job') jobs, SUM(scope='world') worlds FROM demographics GROUP BY 1, 2")
        runs = q("SELECT snapshot_date w, region, COUNT(*) lists, SUM(stored) names FROM roster_runs GROUP BY 1, 2")
        weeks = []
        for r in demo.sort_values("w", ascending=False).itertuples():
            m = runs[(runs.w == r.w) & (runs.region == r.region)]
            weeks.append({"week": r.w, "region": r.region, "classes": int(r.jobs), "classes_expected": len(FINAL_JOBS),
                          "worlds": int(r.worlds), "lists": int(m.lists.sum()), "names": int(m.names.sum())})
        week = db.week_start(now.date())
        this = [w for w in weeks if w["week"] == week.isoformat()]
        in_progress = (now.date() - week).days <= 1            # counted on Thursdays, catch-up passes until Friday

        # 4. Values that should not happen
        drops = q("SELECT character, snapshot_date FROM v_progress WHERE exp_gained < 0")
        integrity = conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        doubles = conn.execute("""SELECT COUNT(*) FROM (SELECT 1 FROM demographics
            GROUP BY region, scope, key, date(snapshot_date, '-' || ((strftime('%w', snapshot_date) + 3) % 7) || ' days')
            HAVING COUNT(*) > 1)""").fetchone()[0]

        # 5. Culvert: every completed week since the first score
        weekly = q("SELECT character, week_start, culvert FROM weekly_manual WHERE culvert IS NOT NULL")
        lacking = []
        for c in coverage:
            mine = weekly[weekly.character == c["name"]].week_start
            if c["name"].lower() in no_culvert or mine.empty:
                continue
            w = date.fromisoformat(mine.min())
            while w < week:
                if w.isoformat() not in set(mine):
                    lacking.append(f"{c['name']} ({w.day} {w:%b})")
                w += timedelta(days=7)

        tables = []
        for t, label in TABLES.items():
            col = DATE_COL.get(t, "snapshot_date")
            n, a, b = conn.execute(f"SELECT COUNT(*), MIN({col}), MAX({col}) FROM {t}").fetchone()  # nosec: constants
            tables.append({"table": t, "label": label, "rows": n, "first": a, "last": b})
    finally:
        conn.close()

    share = 100 * (expected - missing) / expected if expected else 100
    checks = [
        _check("ok" if not missing else "warn" if share >= 90 else "bad", "No missing day",
               f"{expected - missing:,} of {_plural(expected, 'snapshot')} expected ({share:.1f}%)"
               + (f", {missing} missing" if missing else "")),
        _check("ok" if not partial else "warn", "Complete snapshots",
               "every one holds its ranks and Legion level" if not partial
               else f"{partial} of {expected - missing:,} miss a value (see the grid)"),
        _check("ok" if not gaps else "warn", "Class neighbours",
               f"~100 players per class ({len(jobs)} classes), every day since {_day(peer_days[0])}" if peer_days and not gaps
               else f"{_plural(gaps, 'class-day')} incomplete" if peer_days else "none captured yet"),
        _check("ok" if this and all(w["classes"] >= w["classes_expected"] and w["lists"] for w in this) else
               "wait" if in_progress else "bad", "Weekly demographics",
               "; ".join(f"{w['region'].upper()}: {w['classes']} of {w['classes_expected']} classes, "
                         f"{_plural(w['lists'], 'Lv 290+ list')}" for w in this) + f" (week of {_day(week)})" if this
               else f"nothing yet for the week of {_day(week)}"),
        _check("ok" if drops.empty and integrity and not doubles else "bad", "Consistent values",
               "EXP never goes down, no duplicate week, database file intact" if drops.empty and integrity and not doubles
               else "; ".join(filter(None, [f"{_plural(len(drops), 'EXP drop')}" if len(drops) else "",
                                            f"{_plural(doubles, 'duplicate week')}" if doubles else "",
                                            "" if integrity else "the database file is damaged"]))),
        _check("ok" if not lacking else "info", "Culvert scores",
               "entered for every past week" if not lacking else "not entered: " + ", ".join(lacking[:6])
               + (f" and {len(lacking) - 6} more" if len(lacking) > 6 else "")),
    ]
    return {"last": last, "checks": checks, "coverage": coverage, "refresh": refresh, "weeks": weeks[:12],
            "tables": tables, "size": Path(db_path).stat().st_size}
