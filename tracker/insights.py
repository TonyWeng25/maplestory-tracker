# Maple Tracker — © 2026 TonyWeng25. All rights reserved. Unauthorized copying or reuse is prohibited (see LICENSE).
"""Community data: class peers (benchmark) and GMS demographics.

Both rely on the fact that the ranking API returns any 10-rank slice in one request
(`page_index` = start rank), and that leaderboards are sorted by lifetime EXP (level, then EXP).
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone

from . import levels
from .nexon import FINAL_JOBS, PAGE_SIZE, REGION_WORLDS, NexonClient, NexonError, world_name

log = logging.getLogger("tracker")
THRESHOLDS = (300, 290, 280, 270, 260)     # descending: each search narrows the next one
MAX_CONSECUTIVE_FAILURES = 3                # 3 boards in a row refused = we are being blocked: stop


def demographics_week(today: date) -> date:
    """Snapshots are filed under the Thursday of their week (the scheduled run day), so any re-run
    later in the week resumes the same snapshot instead of starting a new, partial one."""
    return today - timedelta(days=(today.weekday() - 3) % 7)


# --------------------------------------------------------------------- project 1: peers
def peer_window(rank: int, size: int = 100) -> list[int]:
    """Start ranks of the slices covering `size` ranks centred on `rank`."""
    start = max(1, rank - size // 2)
    return list(range(start, start + size, PAGE_SIZE))


def collect_peers(client: NexonClient, conn, characters: list[dict], day: str, size: int = 100) -> int:
    """Store the ~`size` characters around each tracked character in its class leaderboard."""
    done, stored = set(), 0
    for c in characters:
        if not c.get("job") or not c.get("rank_job"):
            continue
        key = (c["job"], int(c["rank_job"]) // size)   # two alts close in the same class share a window
        if key in done:
            continue
        done.add(key)
        for start in peer_window(int(c["rank_job"]), size):
            try:
                _, rows = client.slice("job", start, id=c["job"], reboot_index=0)
            except NexonError as exc:
                log.warning("  peers %s @%s: %s", c["job"], start, exc)
                continue
            for r in rows:
                lvl, exp = int(r["level"]), int(r.get("exp") or 0)
                conn.execute(
                    "INSERT OR REPLACE INTO class_peers VALUES (?,?,?,?,?,?,?,?,?)",
                    (day, client.region, c["job"], r["characterName"], r["rank"], lvl, exp,
                     levels.total_exp(lvl, exp), r.get("worldID")),
                )
                stored += 1
        log.info("  ✓ peers · %s around #%s", c["job"], c["rank_job"])
    conn.commit()
    return stored


# --------------------------------------------------------------------- project 2: demographics
class _Board:
    """Memoised access to one leaderboard, by start rank."""

    def __init__(self, client: NexonClient, board: str, **params):
        self.client, self.board, self.params, self.cache = client, board, params, {}
        self.total = None

    def at(self, start: int) -> list[dict]:
        if start not in self.cache:
            total, rows = self.client.slice(self.board, start, **self.params)
            self.total = total
            self.cache[start] = rows
        return self.cache[start]


def _total(row: dict) -> int:
    return levels.total_exp(int(row["level"]), int(row.get("exp") or 0))


def count_at_least(board: _Board, level: int, lo: int, hi: int) -> int:
    """Number of characters with level >= `level`, knowing the answer is in [lo, hi].

    Leaderboards are sorted by lifetime EXP, and "level >= L" means "lifetime EXP >= EXP needed for L".
    Lifetime EXP falls smoothly with rank, so we interpolate on log(EXP) to guess the cut-off rank
    (usually 2-4 requests), alternating with plain bisection so the worst case stays logarithmic.
    Each request resolves 10 ranks at once.
    """
    import math
    target = levels.cumulative_at_level()[level]
    t_lo = t_hi = None                    # lifetime EXP observed at rank lo and rank hi + 1
    step = 0
    while hi - lo > PAGE_SIZE:
        mid = (lo + hi) // 2
        if step % 2 == 0 and t_lo and t_hi and t_lo > target > t_hi > 0:
            frac = (math.log(t_lo) - math.log(target)) / (math.log(t_lo) - math.log(t_hi))
            mid = int(lo + frac * (hi - lo)) - PAGE_SIZE // 2
        mid = min(max(mid, lo + 1), hi - PAGE_SIZE + 1)
        step += 1
        rows = board.at(mid)
        if not rows:
            hi = mid - 1
            continue
        totals = [_total(r) for r in rows]
        if totals[-1] >= target:
            lo, t_lo = int(rows[-1]["rank"]), totals[-1]
        elif totals[0] < target:
            hi, t_hi = int(rows[0]["rank"]) - 1, totals[0]
        else:
            return max(int(r["rank"]) for r, t in zip(rows, totals) if t >= target)
    rows = board.at(lo + 1) if hi > lo else []
    inside = [int(r["rank"]) for r in rows if _total(r) >= target and int(r["rank"]) <= hi]
    return max(inside, default=lo)


def threshold_counts(board: _Board) -> dict:
    board.at(1)                                    # fills board.total
    total = board.total or 0
    out, hi, lo, counts = {"total": total}, total, 0, {}
    # Highest threshold first: count(300) <= count(290) <= ... so each answer is the next lower bound
    for t in THRESHOLDS:
        counts[t] = count_at_least(board, t, lo, hi)
        lo = counts[t]
    out.update({f"ge_{t}": counts[t] for t in THRESHOLDS})
    return out


class Blocked(NexonError):
    pass


def collect_demographics(client: NexonClient, conn, day: str | None = None, jobs=None) -> tuple[int, int]:
    """Weekly snapshot: Lv 260/270/280/290/300 counts per class and per world of the region.

    Returns (boards stored this run, boards still missing). Raises Blocked after
    MAX_CONSECUTIVE_FAILURES refused boards in a row, keeping what was stored so far.
    """
    day = day or demographics_week(datetime.now(timezone.utc).date()).isoformat()
    rows, failures, missing = 0, 0, 0
    targets = [("job", j, dict(id=j, reboot_index=0)) for j in (jobs or FINAL_JOBS)]
    targets += [("world", world_name(w), dict(id=w)) for w in REGION_WORLDS.get(client.region, [])]
    done = {(r[0], r[1]) for r in conn.execute(
        "SELECT scope, key FROM demographics WHERE snapshot_date=? AND region=?", (day, client.region))}
    for scope, key, params in targets:
        if (scope, key) in done:                   # resumable: a re-run only fills what is missing
            continue
        board = _Board(client, scope, **params)
        try:
            c = threshold_counts(board)
            failures = 0
        except NexonError as exc:
            log.warning("  demographics %s: %s", key, exc)
            failures += 1
            missing += 1
            if failures >= MAX_CONSECUTIVE_FAILURES:
                conn.commit()
                raise Blocked(f"{failures} boards refused in a row after {client.calls} calls — "
                              f"Nexon is rate-limiting this IP; {rows} boards stored, re-run later this week")
            continue
        conn.execute(
            "INSERT OR REPLACE INTO demographics VALUES (?,?,?,?,?,?,?,?,?,?)",
            (day, client.region, scope, key, c["total"], c["ge_260"], c["ge_270"],
             c["ge_280"], c["ge_290"], c["ge_300"]),
        )
        rows += 1
        conn.commit()                              # commit per board: nothing is lost if the job is killed
        log.info("  %-18s total %7s · 260+ %5s · 290+ %4s · 300 %3s (%s calls so far)",
                 key, c["total"], c["ge_260"], c["ge_290"], c["ge_300"], client.calls)
    conn.commit()
    return rows, missing


def tracked_characters(conn) -> list[dict]:
    """Latest job + class rank of every tracked character (input of collect_peers)."""
    q = """SELECT s.character, c.region, s.job, s.rank_job FROM v_latest s
           JOIN characters c ON c.name = s.character"""
    return [dict(r) for r in conn.execute(q)]
