"""Exports: dashboard JSON (GitHub Pages), Excel workbook and CSV files."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from . import analysis, db, health, levels
from .collector import CONFIG, CULVERT_IGNORE, load_config, load_culvert_ignore
from .nexon import world_name, world_scope_label

ROOT = Path(__file__).resolve().parent.parent
DASHBOARD_JSON = ROOT / "docs" / "data" / "dashboard.json"
INSIGHTS_JSON = ROOT / "docs" / "data" / "insights.json"
EXPORT_DIR = ROOT / "data" / "export"


# ---------------------------------------------------------------- loading
def load_frames(db_path=db.DEFAULT_DB, ignore_path=CULVERT_IGNORE) -> dict[str, pd.DataFrame]:
    conn = db.connect(db_path)
    q = lambda sql: pd.read_sql_query(sql, conn)  # noqa: E731
    frames = {
        "characters": q("SELECT * FROM characters ORDER BY name"),
        "progress": q("SELECT * FROM v_progress ORDER BY character, snapshot_date"),
        "weekly": q("SELECT * FROM weekly_manual ORDER BY character, week_start"),
        "level_ups": q("SELECT * FROM v_level_ups ORDER BY character, level"),
        "peers": q("SELECT * FROM class_peers ORDER BY job, name, snapshot_date"),
        "neighbours": q("""SELECT n.* FROM rank_neighbors n
                           JOIN (SELECT character, MAX(snapshot_date) d FROM rank_neighbors GROUP BY character) m
                             ON m.character = n.character AND m.d = n.snapshot_date
                           ORDER BY n.character, n.board, n.rank"""),
    }
    conn.close()
    # Characters of config/culvertignore.txt: no Culvert score in any export
    ignored = load_culvert_ignore(ignore_path)
    w = frames["weekly"]
    frames["weekly"] = w[~w.character.str.lower().isin(ignored)].reset_index(drop=True)
    return frames


# ---------------------------------------------------------------- pace & ETA
def _pace_over(hist: pd.DataFrame, days: int) -> float | None:
    """Average EXP/day between the latest snapshot and the earliest one inside the window."""
    if len(hist) < 2:
        return None
    last = hist.iloc[-1]
    last_d = pd.Timestamp(last.snapshot_date)
    window = hist[pd.to_datetime(hist.snapshot_date) >= last_d - pd.Timedelta(days=days)]
    first = window.iloc[0]
    span = (last_d - pd.Timestamp(first.snapshot_date)).days
    if span <= 0:
        return None
    return (int(last.total_exp) - int(first.total_exp)) / span


def pace_range(hist: pd.DataFrame, days: int = 30, window: int = 7) -> tuple[float | None, float | None]:
    """Slowest and fastest `window`-day pace (EXP/day) among the windows ending in the last `days` days.

    Lifetime EXP is put on a daily calendar (linear between snapshots, so a missed day is shared out),
    then every 7-day stretch gives one pace. With less than 8 days of history the window shrinks to what
    is there. The pair frames the projections: "at your slowest week" / "at your fastest week"."""
    if len(hist) < 2:
        return None, None
    s = pd.Series(hist.total_exp.astype(float).values, index=pd.to_datetime(hist.snapshot_date))
    s = s[~s.index.duplicated(keep="last")].sort_index().asfreq("D").interpolate("time")
    w = max(1, min(window, len(s) - 1))
    r = ((s - s.shift(w)) / w).dropna()
    r = r[r.index > s.index[-1] - pd.Timedelta(days=days)]
    if r.empty:
        return None, None
    return float(max(0.0, r.min())), float(max(0.0, r.max()))


def pace_and_eta(hist: pd.DataFrame) -> tuple[dict, dict]:
    last = hist.iloc[-1]
    p7, p30, pall = _pace_over(hist, 7), _pace_over(hist, 30), _pace_over(hist, 10_000)
    slow, fast = pace_range(hist)
    span = (pd.Timestamp(last.snapshot_date) - pd.Timestamp(hist.iloc[0].snapshot_date)).days
    basis, ref = f"last {min(30, span)} days", p30
    if ref is None and pd.notna(last.exp_week) and last.exp_week:
        # Only one snapshot so far: fall back on Nexon's weekly EXP board.
        ref, basis = float(last.exp_week) / 7, "estimate (Nexon weekly ranking)"
    if slow is not None and ref and ref > 0:      # the range always contains the reference pace
        slow, fast = min(slow, ref), max(fast, ref)
    w = min(7, max(1, span))
    pace = {"per_day_7d": p7, "per_day_30d": p30, "per_day_all": pall,
            "reference": ref, "basis": basis, "slow": slow, "fast": fast,
            "range_basis": (f"slowest and fastest {w}-day pace over the last {min(30, span)} days"
                            if slow is not None else None)}

    def when(left, rate):
        """Date the remaining EXP is reached at `rate` EXP/day (None: never, or beyond 30 years)."""
        if not rate or rate <= 0:
            return None
        d = left / rate
        if d >= 365 * 30:                       # beyond 30 years: no date (and no date overflow)
            return None
        return (date.fromisoformat(last.snapshot_date) + timedelta(days=round(d))).isoformat()

    def eta(target):
        left = levels.exp_remaining(int(last.level), int(last.exp or 0), target)
        if left == 0:
            return {"target": target, "exp_left": 0, "days": 0, "date": None, "reached": True,
                    "date_fast": None, "date_slow": None}
        days = round(left / ref, 1) if ref and ref > 0 else None
        return {"target": target, "exp_left": left, "days": days, "date": when(left, ref), "reached": False,
                "date_fast": when(left, fast), "date_slow": when(left, slow)}

    lvl = int(last.level)
    targets = sorted({min(lvl + 1, 300), *(t for t in (260, 270, 275, 280, 285, 290, 295, 300) if t > lvl)})
    return pace, {"next_level": eta(min(lvl + 1, 300)), "milestones": [eta(t) for t in targets]}


# ---------------------------------------------------------------- dashboard JSON
def _clean(v):
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, float) and v.is_integer() and abs(v) < 2**53:
        return int(v)
    return v


def benchmark(char: dict, hist: pd.DataFrame, peers: pd.DataFrame, max_days: int = 7) -> dict | None:
    """Project 1 — where the character's EXP/day sits among its ~100 class-leaderboard neighbours.

    Compares EXP gained per day over the same window (the last <= 7 days with peer captures).
    """
    p = peers[(peers.job == char["job"]) & (peers.region == char["region"])]
    dates = sorted(p.snapshot_date.unique())
    if len(dates) < 2:
        return {"status": "collecting", "days": len(dates), "since": dates[0] if dates else None}
    end = dates[-1]
    start = next(d for d in dates if (date.fromisoformat(end) - date.fromisoformat(d)).days <= max_days)
    if start == end:
        start = dates[-2]
    span = (date.fromisoformat(end) - date.fromisoformat(start)).days
    a = p[p.snapshot_date == start].set_index("name").total_exp
    b = p[p.snapshot_date == end].set_index("name").total_exp
    both = (b - a).dropna()
    both = both[both.index.str.lower() != char["name"].lower()] / span
    mine_a = hist[hist.snapshot_date == start].total_exp
    mine_b = hist[hist.snapshot_date == end].total_exp
    if both.empty or mine_a.empty or mine_b.empty:
        return {"status": "collecting", "days": len(dates), "since": dates[0]}
    mine = (int(mine_b.iloc[0]) - int(mine_a.iloc[0])) / span
    q = both.quantile([.25, .5, .75, .9])
    return {
        "status": "ok", "start": start, "end": end, "days": span, "n": int(len(both)),
        "yours": mine, "percentile": round(float((both < mine).mean() * 100 + (both == mine).mean() * 50), 1),
        "p25": float(q[.25]), "median": float(q[.5]), "p75": float(q[.75]), "p90": float(q[.9]),
        "active_share": round(float((both > 0).mean() * 100), 1),
        "values": [int(v) for v in sorted(both.tolist())],
    }


def rivals(char: dict, hist: pd.DataFrame, peers: pd.DataFrame, n_above: int = 3, n_below: int = 2,
           max_days: int = 7, trail_days: int = 14) -> dict | None:
    """Closest characters above (to catch) and below (catching up) in the class leaderboard of the
    character's own world (Solis players only for a Solis character).

    From the daily class-peer captures (the region-wide class board around the character, kept to its
    world): EXP gap at the latest capture, each one's EXP/day over the last <= 7 days, and when the gap
    closes at those paces. `trail` = the gap on each capture of the last 14 days (positive = ahead of
    you), to see it shrink or grow."""
    p = peers[(peers.job == char["job"]) & (peers.region == char["region"])]
    world = char.get("world_id")
    if world is not None and not pd.isna(world):
        p = p[p.world_id == int(world)]
    if p.empty:
        return None
    dates = sorted(p.snapshot_date.unique())
    end = dates[-1]
    start = next(d for d in dates if (date.fromisoformat(end) - date.fromisoformat(d)).days <= max_days)
    span = (date.fromisoformat(end) - date.fromisoformat(start)).days
    mine_by_day = hist.set_index("snapshot_date").total_exp.astype("int64").to_dict()
    if end not in mine_by_day:
        return None
    me = mine_by_day[end]
    my_pace = (me - mine_by_day[start]) / span if span and start in mine_by_day else None
    is_me = p.name.str.lower() == char["name"].lower()
    latest = p[(p.snapshot_date == end) & ~is_me]
    by_name = {k: g.set_index("snapshot_date").total_exp.astype("int64").to_dict() for k, g in p[~is_me].groupby("name")}
    trail_from = (date.fromisoformat(end) - timedelta(days=trail_days)).isoformat()

    def row(r, side):
        totals = by_name.get(r["name"], {})
        pace = (totals[end] - totals[start]) / span if span and start in totals else None
        gap = int(r["total_exp"]) - me                             # > 0: ahead of you
        closing = None if pace is None or my_pace is None else (my_pace - pace if side == "above" else pace - my_pace)
        days = abs(gap) / closing if closing and closing > 0 else None
        when = (date.fromisoformat(end) + timedelta(days=round(days))).isoformat() if days is not None and days < 3650 else None
        return {"name": r["name"], "rank": _clean(r["rank_job"]), "level": int(r["level"]),
                "pct": levels.exp_pct(int(r["level"]), int(r["exp"])), "gap": gap, "per_day": pace,
                "closing": closing, "days": None if days is None else round(days, 1), "date": when,
                "trail": [{"d": d, "gap": int(totals[d]) - int(mine_by_day[d])}
                          for d in sorted(totals) if d >= trail_from and d in mine_by_day]}

    # Rank in the world's class ranking: the capture is a contiguous slice of the region board, so the
    # world's players in it are consecutive in the world ranking too. Count from your own world rank.
    my_wrank = hist.set_index("snapshot_date").get("rank_job_world", pd.Series(dtype=float)).get(end)
    order = sorted([*latest.total_exp.astype("int64"), me], reverse=True)
    me_i = order.index(me)
    world_rank = (lambda t: int(my_wrank) + order.index(int(t)) - me_i) if my_wrank is not None and not pd.isna(my_wrank) else None
    above = latest[latest.total_exp > me].sort_values("total_exp").head(n_above)
    below = latest[latest.total_exp <= me].sort_values("total_exp", ascending=False).head(n_below)
    if world_rank:
        above, below = above.copy(), below.copy()
        for df in (above, below):
            df["rank_job"] = [world_rank(t) for t in df.total_exp]
    return {"date": end, "start": start, "days": span, "your_pace": my_pace,
            "world": world_name(int(world)) if world is not None and not pd.isna(world) else None,
            "your_rank": int(my_wrank) if world_rank else
                         (_clean(p[(p.snapshot_date == end) & is_me].rank_job.max()) if is_me.any() else None),
            "above": [row(r, "above") for _, r in above.iterrows()],
            "below": [row(r, "below") for _, r in below.iterrows()]}


COPYRIGHT = "© 2026 Tony WENG — Maple Tracker. All rights reserved. Game data © NEXON."


def _neighbours(nb: pd.DataFrame, name: str, last) -> dict:
    """Latest 2-above / 2-below lists per leaderboard, with the EXP gap to the character."""
    mine = nb[nb.character == name]
    me = int(last.total_exp) if pd.notna(last.total_exp) else None
    out = {}
    for board, rows in mine.groupby("board"):
        out[board] = [{"rank": int(r["rank"]), "name": r["name"], "level": int(r["level"]),
                       "pct": levels.exp_pct(int(r["level"]), int(r["exp"])),
                       "gap": None if me is None else int(r["total_exp"]) - me,
                       "me": str(r["name"]).lower() == name.lower(), "date": r["snapshot_date"]}
                      for _, r in rows.sort_values("rank").iterrows()]
    return out


def _safe_img(url) -> str | None:
    """Avatar URL from Nexon, published only if it is an https address on a Nexon host."""
    url = _clean(url)
    if not isinstance(url, str):
        return None
    host = url.split("/")[2] if url.startswith("https://") and url.count("/") >= 3 else ""
    return url if host == "nexon.net" or host.endswith(".nexon.net") else None


def build_dashboard(db_path=db.DEFAULT_DB, config_path=CONFIG, ignore_path=CULVERT_IGNORE) -> dict:
    f = load_frames(db_path, ignore_path)
    no_culvert = load_culvert_ignore(ignore_path)
    cfg = {c["name"].lower(): c for c in load_config(config_path)} if Path(config_path).exists() else {}
    out = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "copyright": COPYRIGHT,
           # Lifetime EXP needed to reach each level: lets the dashboard recompute goals in the browser
           "exp_to_reach": {str(l): v for l, v in levels.cumulative_at_level().items()},
           "characters": []}

    for _, ch in f["characters"].iterrows():
        hist = f["progress"][f["progress"].character == ch["name"]].reset_index(drop=True)
        if hist.empty:
            continue
        c = cfg.get(ch["name"].lower(), {})
        last = hist.iloc[-1]
        pace, eta = pace_and_eta(hist)
        history = [{
            "d": r.snapshot_date, "lvl": _clean(r.level), "pct": _clean(r.exp_pct),
            "lvl_dec": _clean(round(r.level_decimal, 4)), "total": _clean(r.total_exp),
            "gained": _clean(r.exp_gained), "per_day": _clean(r.exp_per_day),
            "r_overall": _clean(r.rank_overall), "r_world": _clean(r.rank_world),
            "r_job": _clean(r.rank_job), "r_job_world": _clean(getattr(r, "rank_job_world", None)),
            "legion": _clean(r.legion_level), "legion_from": _clean(getattr(r, "legion_from", None)),
            "raid": _clean(r.raid_power), "ach": _clean(r.achievement_score),
            "fame": _clean(r.fame), "exp_week": _clean(r.exp_week),
        } for r in hist.itertuples()]
        weekly = f["weekly"][f["weekly"].character == ch["name"]]
        out["characters"].append({
            "name": ch["name"], "region": ch["region"], "label": c.get("label"),
            "world_name": _clean(ch["world_name"]) or world_name(_clean(ch["world_id"])),
            "job": _clean(ch["job"]), "img_url": _safe_img(ch["img_url"]),
            "world_scope": world_scope_label(ch["region"], _clean(ch["world_id"])),
            "first_seen": _clean(ch["first_seen"]),
            "latest": {k: _clean(v) for k, v in last.items()},
            "pace": {k: _clean(v) for k, v in pace.items()},
            "eta": json.loads(json.dumps(eta, default=_clean)),
            "history": history,
            "culvert_ignored": ch["name"].lower() in no_culvert,
            "weekly": [{k: _clean(v) for k, v in w.items() if k != "character"}
                       for w in weekly.to_dict("records")],
            # The first level seen is when tracking started, not a level-up
            "level_ups": [{"level": int(r.level), "date": r.reached_on}
                          for r in f["level_ups"][f["level_ups"].character == ch["name"]].itertuples()
                          if r.reached_on > hist.iloc[0].snapshot_date],
            "neighbours": _neighbours(f["neighbours"], ch["name"], last),
            "benchmark": json.loads(json.dumps(
                benchmark({"name": ch["name"], "job": ch["job"], "region": ch["region"]}, hist, f["peers"]),
                default=_clean)),
            "rivals": json.loads(json.dumps(
                rivals({"name": ch["name"], "job": ch["job"], "region": ch["region"], "world_id": ch.get("world_id")}, hist, f["peers"]),
                default=_clean)),
        })
    out["health"] = health.build(db_path, [c["name"] for c in cfg.values()] or None, no_culvert)
    # Config order first (main character on the left), then anything else alphabetically
    order = {n: i for i, n in enumerate(cfg)}
    out["characters"].sort(key=lambda c: (order.get(c["name"].lower(), len(order)), c["name"].lower()))
    return out


def _same(path: Path, data: dict) -> bool:
    """Is the published file already this content (its generation time aside)?"""
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    new = json.loads(json.dumps(data, ensure_ascii=False, allow_nan=False))
    return {**old, "generated_at": None} == {**new, "generated_at": None}


def refresh(db_path=db.DEFAULT_DB) -> bool:
    """Rebuild the exports only if they changed without a new snapshot: a character added to the Culvert ignore list,
    a new version of the tracker, a health check that turned. True when something was written."""
    dash = build_dashboard(db_path)
    if not dash["characters"]:                                  # empty or wrong database: never blank the site
        return False
    changed = not _same(DASHBOARD_JSON, dash)
    if changed:
        write_dashboard(db_path=db_path)
        write_excel(db_path)
    data = insights_data(db_path)
    if not _same(INSIGHTS_JSON, data):
        _write_json(INSIGHTS_JSON, data)
        changed = True
    return changed


def _write_json(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    return path


def write_dashboard(path: Path | None = None, **kw) -> Path:
    return _write_json(path or DASHBOARD_JSON, build_dashboard(**kw))


def build_insights(db_path=db.DEFAULT_DB) -> dict:
    """Project 2 — GMS demographics: latest per-class / per-world counts + weekly history.

    A weekly run stopped halfway leaves a partial snapshot (it is resumable); partial dates are
    kept out of the trend, and the latest *complete* snapshot is shown when there is one.
    """
    from .nexon import FINAL_JOBS
    conn = db.connect(db_path)
    dem = pd.read_sql_query("SELECT * FROM demographics ORDER BY snapshot_date", conn)
    tracked = pd.read_sql_query("SELECT DISTINCT job, region FROM characters", conn)
    churn = {region: _churn(conn, region) for region in dem.region.unique()}
    conn.close()
    out = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "regions": {}}
    cols = ["total", "ge_260", "ge_270", "ge_280", "ge_285", "ge_290", "ge_295", "ge_300"]
    for region, d in dem.groupby("region"):
        n_jobs = d[d.scope == "job"].groupby("snapshot_date").key.nunique()
        complete = sorted(n_jobs[n_jobs >= len(FINAL_JOBS)].index)
        last = complete[-1] if complete else d.snapshot_date.max()
        cur = d[d.snapshot_date == last]
        # Previous complete week: the week-on-week change of every count
        before = [x for x in complete if x < last]
        prev = d[d.snapshot_date == before[-1]] if before else d.iloc[0:0]
        prev_of = {(r.scope, r.key): {c: _clean(getattr(r, c)) for c in cols} for r in prev.itertuples()}
        hist = (d[(d.scope == "job") & d.snapshot_date.isin(complete)].groupby("snapshot_date")[cols].sum(min_count=1)   # NULL stays NULL (Lv 285 before Dec 2026)
                .reset_index().rename(columns={"snapshot_date": "d"}))
        out["regions"][region] = {
            "date": last, "complete": bool(complete) and last == complete[-1],
            "prev_date": before[-1] if before else None,
            "jobs": [{"key": r.key, **{c: _clean(getattr(r, c)) for c in cols}, "prev": prev_of.get(("job", r.key))}
                     for r in cur[cur.scope == "job"].itertuples()],
            "worlds": [{"key": r.key, **{c: _clean(getattr(r, c)) for c in cols}, "prev": prev_of.get(("world", r.key))}
                       for r in cur[cur.scope == "world"].itertuples()],
            "history": [{k: _clean(v) for k, v in r.items()} for r in hist.to_dict("records")],
            # Per-class counts of every complete week, aligned on `weeks` (class popularity over time)
            "trend": _class_trend(d, complete, cols),
            "churn": churn.get(region),
            "tracked_jobs": sorted(tracked[tracked.region == region].job.dropna().unique().tolist()),
        }
    return out


RENAME_MAX_GAIN = 50e12     # a "left" and a "joined" character of the same class and world this close = a rename


def _renames(left: pd.DataFrame, joined: pd.DataFrame) -> set[tuple[str, str]]:
    """Pairs (old name, new name) that look like a rename: same class, same world, lifetime EXP the same or
    slightly higher, and no other candidate on either side."""
    pairs = [(a.name, b.name) for a in left.itertuples() for b in joined.itertuples()
             if a.job == b.job and a.world_id == b.world_id and 0 <= b.total_exp - a.total_exp <= RENAME_MAX_GAIN]
    olds = pd.Series([p[0] for p in pairs]).value_counts()
    news = pd.Series([p[1] for p in pairs]).value_counts()
    return {p for p in pairs if olds[p[0]] == 1 and news[p[1]] == 1}


def _churn(conn, region: str) -> dict:
    """Project 4 — characters leaving the Lv 290+ leaderboards, week after week.

    Compares the weekly lists of every Lv 290+ character: a name on one list and missing from the next
    has left the rankings (a level never goes down, so it cannot just drop below 290). Likely renames
    (a departure and an arrival matching each other) are counted apart."""
    from .insights import ROSTER_LEVEL
    from .nexon import REGION_WORLDS
    runs = pd.read_sql_query("SELECT * FROM roster_runs WHERE region=?", conn, params=(region,))
    worlds = set(REGION_WORLDS.get(region, []))
    weeks = sorted(d for d, g in runs.groupby("snapshot_date") if worlds and worlds <= set(g.world_id))
    out = {"min_level": ROSTER_LEVEL, "first": weeks[0] if weeks else None, "weeks": [], "jobs": []}
    if len(weeks) < 2:
        return out
    ros = pd.read_sql_query(f"SELECT * FROM roster WHERE region=? AND snapshot_date IN ({','.join('?' * len(weeks))})",
                            conn, params=(region, *weeks))
    measured = runs.groupby("snapshot_date").measured_on.max()
    for a, b in zip(weeks, weeks[1:]):
        A, B = ros[ros.snapshot_date == a], ros[ros.snapshot_date == b]
        left, joined = A[~A.name.isin(B.name)], B[~B.name.isin(A.name)]
        ren = _renames(left, joined)
        left = left[~left.name.isin({p[0] for p in ren})]
        joined = joined[~joined.name.isin({p[1] for p in ren})]
        days = (date.fromisoformat(measured[b]) - date.fromisoformat(measured[a])).days
        per_world = {world_name(w): {"base": int((A.world_id == w).sum()), "left": int((left.world_id == w).sum()),
                                     "joined": int((joined.world_id == w).sum())} for w in sorted(worlds)}
        out["weeks"].append({"from": a, "to": b, "days": days, "base": len(A), "left": len(left),
                             "joined": len(joined), "renamed": len(ren), "worlds": per_world})
        last_pair = (A, left, joined)
    A, left, joined = last_pair
    jobs = A.groupby("job").size().to_frame("base")
    jobs["left"] = left.groupby("job").size().reindex(jobs.index).fillna(0).astype(int)
    jobs["joined"] = joined.groupby("job").size().reindex(jobs.index).fillna(0).astype(int)
    out["jobs"] = [{"key": k, **{c: int(v) for c, v in r.items()}} for k, r in jobs.sort_values("base", ascending=False).iterrows()]
    return out


def _class_trend(d: pd.DataFrame, weeks: list[str], cols: list[str]) -> dict:
    jobs = d[(d.scope == "job") & d.snapshot_date.isin(weeks)]
    out = {"weeks": list(weeks), "jobs": {}}
    for key, g in jobs.groupby("key"):
        g = g.set_index("snapshot_date").reindex(weeks)
        out["jobs"][key] = {c: [_clean(v) for v in g[c].tolist()] for c in cols}
    return out


def insights_data(db_path=db.DEFAULT_DB, config_path=CONFIG) -> dict:
    tracked = [c["name"] for c in load_config(config_path)] if Path(config_path).exists() else None
    data = build_insights(db_path)
    data["analysis"] = analysis.build(load_frames(db_path), tracked)
    return data


def write_insights(path: Path | None = None, **kw) -> Path:
    return _write_json(path or INSIGHTS_JSON, insights_data(**kw))


# ---------------------------------------------------------------- Excel + CSV
def write_excel(db_path=db.DEFAULT_DB, out_dir: Path | None = None) -> Path:
    out_dir = out_dir or EXPORT_DIR
    from openpyxl.chart import LineChart, Reference
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    f = load_frames(db_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "maplestory_tracker.xlsx"

    prog = f["progress"]
    latest = prog.sort_values("snapshot_date").groupby("character").tail(1)
    summary = latest[["character", "snapshot_date", "level", "exp_pct", "job", "world_id",
                      "rank_overall", "rank_world", "rank_job", "rank_job_world", "legion_level",
                      "raid_power", "achievement_score", "exp_week"]].copy()
    summary.insert(6, "world", summary.world_id.map(world_name))
    summary = summary.drop(columns="world_id")
    summary.columns = ["Character", "Last snapshot", "Level", "EXP %", "Class", "World",
                       "Overall rank", "World rank", "Class rank", "Class rank in world", "Legion level",
                       "Raid power", "Achievement score", "EXP this week (Nexon)"]

    hist = prog[["character", "snapshot_date", "level", "exp_pct", "level_decimal", "total_exp",
                 "exp_gained", "exp_per_day", "rank_overall", "rank_world", "rank_job", "rank_job_world",
                 "exp_week", "legion_level", "raid_power", "achievement_score", "fame"]].copy()
    hist.columns = ["Character", "Date", "Level", "EXP %", "Decimal level", "Total EXP",
                    "EXP gained", "EXP / day", "Overall rank", "World rank", "Class rank",
                    "Class rank in world", "EXP this week (Nexon)", "Legion level", "Raid power", "Achievement score", "Fame"]

    weekly = f["weekly"].drop(columns="updated_at").rename(columns={
        "character": "Character", "week_start": "Week (from Thursday)", "culvert": "Culvert",
        "note": "Note"})
    first = prog.groupby("character").snapshot_date.min()
    ups = f["level_ups"][f["level_ups"].reached_on > f["level_ups"].character.map(first)]
    ups = ups.rename(columns={"character": "Character", "level": "Level",
                                         "reached_on": "Reached on"})
    table = pd.DataFrame({"Level": list(levels.exp_to_next()),
                          "EXP to next level": list(levels.exp_to_next().values()),
                          "Cumulative EXP at level": [levels.cumulative_at_level()[l]
                                                      for l in levels.exp_to_next()]})

    sheets = {"Summary": summary, "History": hist, "Weekly (Culvert)": weekly,
              "Level-ups": ups, "EXP table": table}
    big_int = {"Total EXP", "EXP gained", "EXP / day", "EXP this week (Nexon)", "Raid power",
               "EXP to next level", "Cumulative EXP at level", "Culvert"}

    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        props = xw.book.properties
        props.creator = props.lastModifiedBy = "Tony WENG — Maple Tracker"
        props.title, props.description = "Maple Tracker export", COPYRIGHT
        for title, df in sheets.items():
            df.to_excel(xw, sheet_name=title, index=False)
            ws = xw.sheets[title]
            ws.freeze_panes = "B2"
            for cell in ws[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="FF6B35")
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            for i, col in enumerate(df.columns, 1):
                letter = get_column_letter(i)
                ws.column_dimensions[letter].width = max(12, min(24, len(str(col)) + 4))
                fmt = "#,##0" if col in big_int else ("0.00" if col == "EXP %" else
                                                      "0.000" if col == "Decimal level" else None)
                if fmt:
                    for cell in ws[letter][1:]:
                        cell.number_format = fmt
            ws.auto_filter.ref = ws.dimensions

        # Native Excel chart: level progression of every character
        if not hist.empty:
            pivot = hist.pivot_table(index="Date", columns="Character", values="Decimal level")
            pivot.reset_index().to_excel(xw, sheet_name="Chart", index=False)
            ws = xw.sheets["Chart"]
            chart = LineChart()
            chart.title, chart.y_axis.title, chart.x_axis.title = "Level progression", "Level", "Date"
            chart.height, chart.width = 10, 24
            n = len(pivot) + 1
            chart.add_data(Reference(ws, min_col=2, max_col=1 + pivot.shape[1], min_row=1, max_row=n),
                           titles_from_data=True)
            chart.set_categories(Reference(ws, min_col=1, min_row=2, max_row=n))
            ws.add_chart(chart, "E2")

    conn = db.connect(db_path)
    demographics = pd.read_sql_query("SELECT * FROM demographics ORDER BY snapshot_date, scope, key", conn)
    conn.close()
    for name, df in {"snapshots": prog, "weekly": f["weekly"], "class_peers": f["peers"],
                     "demographics": demographics}.items():
        df.to_csv(out_dir / f"{name}.csv", index=False)
    return path
