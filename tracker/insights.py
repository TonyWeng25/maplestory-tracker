# Maple Tracker — © 2026 Tony WENG. All rights reserved. Unauthorized copying or reuse is prohibited (see LICENSE).
"""Community data: class peers (benchmark) and GMS demographics.

Both rely on the fact that the ranking API returns any 10-rank slice in one request
(`page_index` = start rank), and that leaderboards are sorted by lifetime EXP (level, then EXP).
"""

from __future__ import annotations

import logging
import time
from datetime import date, datetime, timezone

from . import db, levels
from .nexon import FINAL_JOBS, PAGE_SIZE, REGION_WORLDS, NexonClient, NexonError, world_name

log = logging.getLogger("tracker")
THRESHOLDS = (300, 295, 290, 285, 280, 270, 260)
MAX_CONSECUTIVE_FAILURES = 3   # 3 boards in a row refused = we are being blocked: stop
MAX_STEPS = 200                # safety net for one threshold search (a real one takes < 30 requests)


def demographics_week(today: date) -> date:
    """Snapshots are filed under the Thursday of their week (the scheduled run day), so any re-run
    later in the week resumes the same snapshot instead of starting a new, partial one."""
    return db.week_start(today)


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
    """Memoised access to one leaderboard, by position.

    Each row gets `_pos`, its position in the board (page_index + offset). Never use the `rank` field
    for counting: tied characters share a rank (positions 5008 and 5009 can both be "rank 5008"),
    so after a long tie the rank stops matching the position."""

    def __init__(self, client: NexonClient, board: str, **params):
        self.client, self.board, self.params, self.cache = client, board, params, {}
        self.total = None

    def at(self, start: int) -> list[dict]:
        if start not in self.cache:
            total, rows = self.client.slice(self.board, start, **self.params)
            self.total = total
            self.cache[start] = [{**r, "_pos": start + i} for i, r in enumerate(rows)]
        return self.cache[start]


def _total(row: dict) -> int:
    return levels.total_exp(int(row["level"]), int(row.get("exp") or 0))


def count_at_least(board: _Board, level: int, lo: int, hi: int, guess: int | None = None) -> int:
    """Number of characters with level >= `level`, knowing the answer is in [lo, hi].

    Leaderboards are sorted by lifetime EXP, and "level >= L" means "lifetime EXP >= EXP needed for L",
    so the answer is the rank where lifetime EXP crosses that value. Each request reads 10 ranks.

    1. Bracket: start next to `guess` (last week's count; the cut-off barely moves in a week) or,
       without one, just below `lo`, and gallop away with doubling steps until the cut-off is
       enclosed. Usually 1-2 requests, since counts are tiny next to the board size.
    2. Narrow: interpolate on log(lifetime EXP), alternating with bisection so the worst case
       stays logarithmic.
    """
    import math
    target = levels.cumulative_at_level()[level]
    if hi <= lo:
        return lo
    t_lo = t_hi = None                    # lifetime EXP observed at rank lo and rank hi + 1
    lo_known = hi_known = False           # bounds given by the caller are loose: tighten them first
    for rows in board.cache.values():     # slices read for other thresholds often enclose this one
        for r in rows:
            rank, t = r["_pos"], _total(r)
            if t >= target and rank >= lo:
                lo, t_lo, lo_known = rank, t, True
            elif t < target and rank - 1 <= hi:
                hi, t_hi, hi_known = rank - 1, t, True
    if hi <= lo:
        return lo
    if guess is not None and lo < guess <= hi:
        start = guess - PAGE_SIZE // 2 + 1
        lo_known = hi_known = False       # bracket around the guess, even inside known bounds
    else:
        start = lo + 1
    gallop, step = PAGE_SIZE, 0

    for _ in range(MAX_STEPS):
        if hi - lo <= PAGE_SIZE:
            break
        if not (lo_known and hi_known):   # phase 1: bracket
            mid = start
        else:                             # phase 2: narrow
            mid = (lo + hi) // 2
            if step % 2 == 0 and t_lo and t_hi and t_lo > target > t_hi > 0:
                frac = (math.log(t_lo) - math.log(target)) / (math.log(t_lo) - math.log(t_hi))
                mid = int(lo + frac * (hi - lo)) - PAGE_SIZE // 2
            step += 1
        mid = min(max(mid, lo + 1), hi - PAGE_SIZE + 1)
        rows = board.at(mid)
        if not rows:                      # past the end of the board
            hi, hi_known = mid - 1, True
            start = hi - gallop
            gallop *= 2
            continue
        totals = [_total(r) for r in rows]
        if totals[-1] >= target:          # whole slice qualifies: the cut-off is further down
            lo, t_lo, lo_known = rows[-1]["_pos"], totals[-1], True
            start = lo + 1 + gallop
        elif totals[0] < target:          # nobody in the slice qualifies: the cut-off is above
            hi, t_hi, hi_known = rows[0]["_pos"] - 1, totals[0], True
            start = hi - gallop - PAGE_SIZE + 1
        else:                             # the cut-off is inside this slice
            return max(r["_pos"] for r, t in zip(rows, totals) if t >= target)
        gallop *= 2
    else:   # every probe moves lo or hi, so this only happens if the board is not sorted as expected
        raise NexonError(f"{board.board} {board.params}: Lv {level} search did not converge "
                         f"(positions {lo}-{hi}) — leaderboard not sorted by lifetime EXP?")
    if hi <= lo:
        return lo
    rows = board.at(lo + 1)
    inside = [r["_pos"] for r in rows if _total(r) >= target and r["_pos"] <= hi]
    return max(inside, default=lo)


def threshold_counts(board: _Board, previous: dict | None = None) -> dict:
    """Counts of characters at or above each threshold. `previous` = last week's counts (warm start)."""
    board.at(1)                                    # fills board.total
    total = board.total or 0
    out, hi, counts = {"total": total}, total, {}
    # Lowest threshold first: its search reads slices spread down the board, which then enclose
    # the higher thresholds (count(300) <= count(290) <= ... <= count(260) = their upper bound).
    for t in sorted(THRESHOLDS):
        guess = (previous or {}).get(f"ge_{t}")
        counts[t] = count_at_least(board, t, 0, hi, guess if guess is not None and guess <= hi else None)
        hi = counts[t]
    out.update({f"ge_{t}": counts[t] for t in THRESHOLDS})
    return out


def _keep_order(conn, day: str, region: str, scope: str, key: str) -> None:
    """Counts must not grow with the level (300+ <= 295+ <= ... <= 260+). A level filled in on another
    day than its neighbours can break that by a few characters: clamp it between them."""
    cols = [f"ge_{t}" for t in sorted(THRESHOLDS)]            # 260 ... 300
    row = conn.execute(f"SELECT {', '.join(cols)} FROM demographics WHERE snapshot_date=? AND region=? "
                       "AND scope=? AND key=?", (day, region, scope, key)).fetchone()
    vals, out = list(row), list(row)
    for i in range(1, len(vals)):                               # never above the level below it
        if out[i] is not None and out[i - 1] is not None and out[i] > out[i - 1]:
            out[i] = out[i - 1]
    if out != vals:
        conn.execute(f"UPDATE demographics SET {', '.join(f'{c}=?' for c in cols)} WHERE snapshot_date=? "
                     "AND region=? AND scope=? AND key=?", (*out, day, region, scope, key))


class Blocked(NexonError):
    pass


# --------------------------------------------------------------------- project 4: leaderboard departures
ROSTER_LEVEL = 290       # every character at or above this level is listed weekly (~1 800 in EU, ~180 requests)


def _list_world(client: NexonClient, world: int, expected: int) -> dict[str, dict] | None:
    """Every Lv ROSTER_LEVEL+ character of a world {name: row}, or None if the list cannot be trusted."""
    def top():
        return [(r["characterName"], r["level"], r.get("exp")) for r in client.slice("world", 1, id=world)[1]]

    before, rows, start, complete = top(), {}, 1, False
    # The end is the first lower level; the count is only a safety net against an endless loop
    while start <= 2 * expected + 500:
        page = client.slice("world", start, id=world)[1]
        rows.update({str(r["characterName"]): r for r in page if int(r["level"]) >= ROSTER_LEVEL})
        if not page or int(page[-1]["level"]) < ROSTER_LEVEL:
            complete = bool(page)
            break
        start += PAGE_SIZE
    if not complete or top() != before:                 # cut short, or Nexon refreshed the board meanwhile
        return None
    return rows


def collect_roster(client: NexonClient, conn, day: str | None = None, deadline: float | None = None) -> dict:
    """List every Lv ROSTER_LEVEL+ character of each world of the region, once per GMS week.

    Reads the world leaderboard from the top down to the first character below ROSTER_LEVEL (it runs after
    the demographics of the same week, whose count is stored next to the list as a cross-check). A world is
    stored in one go, only once a week, and only if the list is sound: a truncated answer, or a
    leaderboard refreshed by Nexon halfway through, would invent departures the week after. Such a list
    is read again, then left for the next pass. Returns {"stored", "done", "left"}."""
    day = demographics_week(date.fromisoformat(day) if day else datetime.now(timezone.utc).date()).isoformat()
    measured = datetime.now(timezone.utc).date().isoformat()
    done = {r[0] for r in conn.execute("SELECT world_id FROM roster_runs WHERE snapshot_date=? AND region=?",
                                       (day, client.region))}
    worlds = [w for w in REGION_WORLDS.get(client.region, []) if w not in done]
    out = {"stored": 0, "done": len(done), "left": 0}
    for i, w in enumerate(worlds):
        row = conn.execute(f"SELECT ge_{ROSTER_LEVEL} FROM demographics WHERE snapshot_date=? AND region=? "
                           "AND scope='world' AND key=?", (day, client.region, world_name(w))).fetchone()
        if not row or row[0] is None:                   # world not counted yet this week
            out["left"] += 1
            continue
        if deadline is not None and time.monotonic() > deadline:
            out["left"] += len(worlds) - i
            break
        expected = int(row[0])
        rows = _list_world(client, w, expected) or _list_world(client, w, expected)     # one second chance
        if rows is None:
            log.warning("  roster %s: the leaderboard moved or was cut short, left for the next pass", world_name(w))
            out["left"] += 1
            continue
        conn.executemany("INSERT OR REPLACE INTO roster VALUES (?,?,?,?,?,?,?)",
                         [(day, client.region, w, n, r.get("jobName"), int(r["level"]), _total(r)) for n, r in rows.items()])
        conn.execute("INSERT OR REPLACE INTO roster_runs VALUES (?,?,?,?,?,?,?)",
                     (day, client.region, w, ROSTER_LEVEL, expected, len(rows), measured))
        conn.commit()
        out["stored"] += 1
        log.info("  roster %-8s %5s characters Lv %s+ (expected %s)", world_name(w), len(rows), ROSTER_LEVEL, expected)
    return out


def _previous_counts(conn, region: str, day: str) -> dict:
    """Latest counts stored before `day`, per (scope, key): the warm start of this week's search."""
    cols = ", ".join(f"d.ge_{t}" for t in THRESHOLDS)
    # `<=`: a row of the same week (stored before a threshold was added) is the best guess of all
    q = f"""SELECT d.scope, d.key, {cols} FROM demographics d
           JOIN (SELECT scope, key, MAX(snapshot_date) AS sd FROM demographics
                 WHERE region = ? AND snapshot_date <= ? GROUP BY scope, key) p
             ON p.scope = d.scope AND p.key = d.key AND p.sd = d.snapshot_date
           WHERE d.region = ?"""
    return {(r[0], r[1]): {f"ge_{t}": v for t, v in zip(THRESHOLDS, r[2:]) if v is not None}
            for r in conn.execute(q, (region, day, region))}


def collect_demographics(client: NexonClient, conn, day: str | None = None, jobs=None,
                         deadline: float | None = None) -> dict:
    """Weekly snapshot: Lv 260/270/280/285/290/295/300 counts per class and per world of the region.

    Resumable: boards already stored for the week are skipped. Stops cleanly before starting a
    board once `deadline` (time.monotonic() value) has passed, and raises Blocked after
    MAX_CONSECUTIVE_FAILURES refused boards in a row. Every board is committed as soon as it is
    counted, so nothing is lost either way.

    Returns {"stored": boards counted this run, "failed": boards refused, "left": boards not tried
    (out of time), "done": boards of the week already stored before this run}.
    """
    # Always the Thursday of the week, whatever day is given: one snapshot per week, never two
    day = demographics_week(date.fromisoformat(day) if day else datetime.now(timezone.utc).date()).isoformat()
    stored, failures, failed = 0, 0, 0
    targets = [("job", j, dict(id=j, reboot_index=0)) for j in (jobs or FINAL_JOBS)]
    targets += [("world", world_name(w), dict(id=w)) for w in REGION_WORLDS.get(client.region, [])]
    # A board counts as done only if every threshold is filled (rows stored before Lv 285 was added are redone)
    filled = " AND ".join(f"ge_{t} IS NOT NULL" for t in THRESHOLDS)
    done = {(r[0], r[1]) for r in conn.execute(
        f"SELECT scope, key FROM demographics WHERE snapshot_date=? AND region=? AND {filled}",
        (day, client.region))}
    todo = [t for t in targets if (t[0], t[1]) not in done]   # resumable: only fill what is missing
    previous = _previous_counts(conn, client.region, day)
    result = {"stored": 0, "failed": 0, "left": 0, "done": len(targets) - len(todo)}
    for i, (scope, key, params) in enumerate(todo):
        if deadline is not None and time.monotonic() > deadline:
            result.update(stored=stored, failed=failed, left=len(todo) - i)
            log.warning("  time budget used up: %s boards left for the next pass", len(todo) - i)
            return result
        board = _Board(client, scope, **params)
        t0, calls0 = time.monotonic(), client.calls
        try:
            c = threshold_counts(board, previous.get((scope, key)))
            failures = 0
        except NexonError as exc:
            log.warning("  demographics %s: %s", key, exc)
            failures += 1
            failed += 1
            if failures >= MAX_CONSECUTIVE_FAILURES:
                result.update(stored=stored, failed=failed, left=len(todo) - i - 1)
                raise Blocked(f"{failures} boards refused in a row ({client.stats()}): Nexon is "
                              f"rate-limiting this IP. {stored} boards stored this run.") from exc
            continue
        names = ["total", *(f"ge_{t}" for t in THRESHOLDS)]   # named: column order differs in migrated DBs
        # A row already stored this week only gets its missing levels (e.g. a level bracket added
        # mid-week): the levels counted earlier keep their value, or one week would mix two dates
        # and the board would appear to lose characters it had already counted.
        conn.execute(
            f"INSERT INTO demographics (snapshot_date, region, scope, key, {', '.join(names)}) "
            f"VALUES (?, ?, ?, ?, {', '.join('?' * len(names))}) "
            "ON CONFLICT (snapshot_date, region, scope, key) DO UPDATE SET "
            + ", ".join(f"{n} = COALESCE(demographics.{n}, excluded.{n})" for n in names),
            (day, client.region, scope, key, *(c[n] for n in names)),
        )
        _keep_order(conn, day, client.region, scope, key)
        conn.commit()                              # commit per board: nothing is lost if the job is killed
        stored += 1
        log.info("  %-18s total %7s · 260+ %5s · 285+ %5s · 300 %3s · %2s calls, %3.0f s%s",
                 key, c["total"], c["ge_260"], c["ge_285"], c["ge_300"], client.calls - calls0,
                 time.monotonic() - t0, "" if (scope, key) in previous else " (cold start)")
    result.update(stored=stored, failed=failed)
    return result


def tracked_characters(conn) -> list[dict]:
    """Latest job + class rank of every tracked character (input of collect_peers)."""
    q = """SELECT s.character, c.region, s.job, s.rank_job FROM v_latest s
           JOIN characters c ON c.name = s.character"""
    return [dict(r) for r in conn.execute(q)]
