# Maple Tracker — © 2026 Tony WENG. All rights reserved. Unauthorized copying or reuse is prohibited (see LICENSE).
"""Analysis projects shown in the Analysis tab.

forecast  How far can a level forecast be trusted? Replays past days: at each one, several methods forecast the EXP of the
          next days from what was known then, and the forecasts are compared with what really happened.
profiles  Who plays how often? Sorts the class neighbours into rhythms by their share of active days.

Both read the daily class captures (~100 players around each tracked character): these are players close to your
characters in the rankings, not a sample of the whole game. Published figures are aggregates: no player is named.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import levels

MIN_PAST = 7                         # days a forecast can look back on, at least
MAX_PAST = 30
HORIZONS = (1, 3, 7, 14, 30)
MAX_ORIGINS = 60
METHODS = {
    "last": "Last day",
    "avg3": "Average of 3 days",
    "avg7": "Average of 7 days",
    "avg30": "Average of 30 days",
    "med7": "Median of 7 days",
    "week": "Same days last week",
}
CURRENT = "avg30"                    # the one behind the dashboard's ETAs
RHYTHMS = [                          # (id, label, share of active days from)
    ("inactive", "Inactive", 0.0),
    ("occasional", "Occasional", 1e-9),
    ("regular", "Regular", 0.3),
    ("daily", "Daily", 0.8),
]
PROFILE_DAYS = 28


# ---------------------------------------------------------------- daily gains
def daily_gains(df: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """One row per player, one column per day: EXP gained that day. A missed day is shared out between the captures
    around it; days before the first capture or after the last one stay empty."""
    if df.empty:
        return pd.DataFrame()
    wide = df.pivot_table(index=keys, columns="snapshot_date", values="total_exp", aggfunc="last").astype(float)
    wide.columns = pd.to_datetime(wide.columns)
    wide = wide.reindex(columns=pd.date_range(wide.columns.min(), wide.columns.max(), freq="D"))
    wide = wide.interpolate(axis=1, limit_area="inside")
    return wide.diff(axis=1).iloc[:, 1:].clip(lower=0)


def predict(method: str, past: np.ndarray, h: int) -> np.ndarray:
    """EXP forecast over the next `h` days, one value per row of `past` (days in columns, at least 7)."""
    if method == "last":
        return past[:, -1] * h
    if method == "med7":
        return np.median(past[:, -7:], axis=1) * h
    if method == "week":                                      # the last 7 days, repeated
        return past[:, -7:][:, [i % 7 for i in range(h)]].sum(axis=1)
    return past[:, -{"avg3": 3, "avg7": 7, "avg30": MAX_PAST}[method]:].mean(axis=1) * h


def in_range(past: np.ndarray, real: np.ndarray, h: int) -> np.ndarray | None:
    """Did the real EXP fall between the slowest and the fastest 7-day pace of the past, as the ETA range announces?
    (None: under 10 days of past, the range is still a single pace)."""
    if past.shape[1] < 10:
        return None
    total = np.cumsum(np.pad(past, ((0, 0), (1, 0))), axis=1)
    pace = (total[:, 7:] - total[:, :-7]) / 7
    return (real >= pace.min(axis=1) * h) & (real <= pace.max(axis=1) * h)


def rhythm_of(share) -> np.ndarray:
    """Index in RHYTHMS for each share of active days."""
    return np.searchsorted([r[2] for r in RHYTHMS], np.asarray(share, float), side="right") - 1


def _replay(g: np.ndarray, h: int) -> dict[str, np.ndarray] | None:
    """Every forecast that can be checked at horizon h: real EXP, forecasts, player row, and rhythm known at that time."""
    n = g.shape[1]
    out: dict[str, list] = {k: [] for k in ("row", "real", "rhythm", "origin", "hit", *METHODS)}
    for t in list(range(MIN_PAST, n - h + 1))[-MAX_ORIGINS:]:
        window = g[:, max(0, t - MAX_PAST):t + h]
        rows = np.flatnonzero(~np.isnan(window).any(axis=1))
        if not len(rows):
            continue
        past, real = window[rows, :-h], window[rows, -h:].sum(axis=1)
        out["row"].append(rows)
        out["real"].append(real)
        out["rhythm"].append(rhythm_of((past > 0).mean(axis=1)))
        hit = in_range(past, real, h) if h >= 7 else None      # the range is about weeks, not days
        out["hit"].append(np.full(len(rows), np.nan) if hit is None else np.where((past > 0).any(axis=1), hit, np.nan))
        out["origin"].append(np.full(len(rows), t))
        for m in METHODS:
            out[m].append(predict(m, past, h))
    return {k: np.concatenate(v) for k, v in out.items()} if out["row"] else None


def _errors(r: dict, m: str, by, n: int) -> np.ndarray:
    """Per player: total error / total really earned (NaN when nothing was earned)."""
    real = np.bincount(by, r["real"], n)
    miss = np.bincount(by, np.abs(r[m] - r["real"]), n)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(real > 0, miss / real, np.nan)


def forecast(gains: pd.DataFrame, mine: pd.DataFrame) -> dict:
    g = gains.to_numpy() if len(gains) else np.empty((0, 0))
    days = g.shape[1]
    out = {"methods": METHODS, "current": CURRENT, "min_past": MIN_PAST, "days": days, "players": 0, "horizons": [], "mine": {}}
    for h in HORIZONS:
        r = _replay(g, h) if days else None
        if r is None:
            continue
        err = {m: _errors(r, m, r["row"], len(g)) for m in METHODS}
        ok = ~np.isnan(err[CURRENT])
        if ok.sum() < 20:
            continue
        played = r["real"] > 0
        typical = {m: float(np.median(err[m][ok])) for m in METHODS}
        # Error by rhythm, as known when each forecast was made
        groups = []
        for i, (rid, label, _) in enumerate(RHYTHMS):
            k = r["rhythm"] == i
            sub = {key: v[k] for key, v in r.items()}
            e = _errors(sub, CURRENT, sub["row"], len(g)) if k.any() else np.array([])
            e = e[~np.isnan(e)]
            if rid != "inactive" and len(e) >= 10:
                groups.append({"id": rid, "label": label, "players": len(e), "error": round(float(np.median(e)), 4)})
        out["horizons"].append({
            "h": h, "origins": int(len(np.unique(r["origin"]))), "players": int(ok.sum()), "forecasts": int(len(r["real"])),
            "error": {m: round(v, 4) for m, v in typical.items()},
            "bias": {m: round(float(r[m].sum() / r["real"].sum() - 1), 4) for m in METHODS},
            "close": {m: round(float((np.abs(r[m] - r["real"]) <= .25 * r["real"])[played].mean()), 4) for m in METHODS},
            # The current method keeps the title unless another one is clearly better (2 %)
            "best": CURRENT if typical[CURRENT] <= 1.02 * min(typical.values()) else min(typical, key=typical.get),
            "range": None if np.isnan(r["hit"]).all() else round(float(np.nanmean(r["hit"])), 4), "rhythms": groups,
        })
        out["players"] = max(out["players"], int(ok.sum()))

    for name, row in mine.iterrows():
        row, res = row.dropna(), {}
        for h in HORIZONS:
            r = _replay(row.to_numpy()[None, :], h) if len(row) else None
            if r is None or not r["real"].sum():
                continue
            ends = [row.index[t + h - 1].strftime("%Y-%m-%d") for t in r["origin"]]
            res[str(h)] = {"error": {m: round(float(_errors(r, m, r["row"], 1)[0]), 4) for m in METHODS},
                           "days": ends, "real": [round(v) for v in r["real"]],
                           "forecast": {m: [round(v) for v in r[m]] for m in METHODS}}
        if res:
            out["mine"][name] = res
    return out


# ---------------------------------------------------------------- player profiles
def _describe(g: pd.DataFrame) -> pd.DataFrame:
    """Share of active days, EXP per day and weight of the best day of each row."""
    total = g.sum(axis=1)
    return pd.DataFrame({"share": (g > 0).sum(axis=1) / g.notna().sum(axis=1), "per_day": total / g.notna().sum(axis=1),
                         "top": (g.max(axis=1) / total).where(total > 0)}, index=g.index)


def profiles(gains: pd.DataFrame, mine: pd.DataFrame, latest: pd.DataFrame, my_info: dict[str, dict]) -> dict | None:
    """`latest`: level and world of each (job, name) at the last capture; `my_info`: the same for your characters."""
    if gains.empty or gains.shape[1] < MIN_PAST:
        return None
    g = gains.iloc[:, -PROFILE_DAYS:]
    g = g[g.notna().mean(axis=1) >= .8]                         # tracked most of the period
    g = g[g.index.isin(latest.index)]                           # and still there
    if len(g) < 20:
        return None
    me = {n.lower() for n in mine.index}
    g = g[[str(n).lower() not in me for n in g.index.get_level_values("name")]]
    p = _describe(g).join(latest)
    p = p.reset_index()
    p["rhythm"] = rhythm_of(p["share"])
    need = levels.exp_to_next()
    p["levels_day"] = [x / need[int(lv)] if int(lv) in need else np.nan for x, lv in zip(p.per_day, p.level)]
    ids = range(len(RHYTHMS))
    count = lambda s: [int((s == i).sum()) for i in ids]        # noqa: E731
    med = lambda s: None if s.dropna().empty else float(s.median())   # noqa: E731

    groups = []
    for i, (rid, label, start) in enumerate(RHYTHMS):
        k = p[p.rhythm == i]
        groups.append({"id": rid, "label": label, "from": start, "players": len(k),
                       "per_day": med(k.per_day), "levels_day": med(k.levels_day), "top": med(k.top),
                       "exp_share": round(float(k.per_day.sum() / p.per_day.sum()), 4) if p.per_day.sum() else 0})
    # Concentration: share of the EXP earned by the top 10 % of players
    top10 = p.per_day.sort_values(ascending=False).head(max(1, round(len(p) / 10))).sum() / p.per_day.sum() if p.per_day.sum() else 0
    ga = g[p.rhythm.to_numpy() > 0]
    rate = lambda x: round(float((x > 0).to_numpy().sum() / x.notna().to_numpy().sum()), 4)     # noqa: E731
    weekday = [{"day": d, "days": int((g.columns.day_of_week == d).sum()), "active": rate(ga.loc[:, ga.columns.day_of_week == d])}
               for d in (3, 4, 5, 6, 0, 1, 2) if (g.columns.day_of_week == d).any()] if len(ga) else []

    you = []
    d = _describe(mine.reindex(columns=g.columns)) if len(mine) else pd.DataFrame()
    for name, r in d.dropna(subset=["share"]).iterrows():
        info = my_info[name]
        same = p[p.job == info["job"]]
        you.append({"name": name, "job": info["job"], "rhythm": int(rhythm_of([r["share"]])[0]), "share": round(float(r["share"]), 4),
                    "per_day": round(float(r.per_day)), "top": None if pd.isna(r.top) else round(float(r.top), 4),
                    "more_active_than": round(float((same["share"] < r["share"]).mean()), 4) if len(same) else None,
                    "same_rhythm": int((same.rhythm == rhythm_of([r["share"]])[0]).sum()), "peers": len(same)})
    return {
        "from": g.columns[0].strftime("%Y-%m-%d"), "to": g.columns[-1].strftime("%Y-%m-%d"), "days": g.shape[1],
        "players": len(p), "groups": groups, "top10": round(float(top10), 4), "weekday": weekday, "you": you,
        "by_job": [{"name": j, "counts": count(k.rhythm), "level": [int(k.level.min()), int(k.level.max())]}
                   for j, k in p.groupby("job")],
        "by_world": [{"name": w, "counts": count(k.rhythm)} for w, k in p.groupby("world")],
        # Number of players per number of active days (shares are read on the period's length)
        "histogram": np.bincount(np.rint(p["share"] * g.shape[1]).astype(int), minlength=g.shape[1] + 1).tolist(),
    }


# ---------------------------------------------------------------- entry point
def build(frames: dict[str, pd.DataFrame], tracked: list[str] | None = None) -> dict:
    from .nexon import world_name
    peers, prog = frames["peers"], frames["progress"]
    if tracked is not None:
        prog = prog[prog.character.str.lower().isin({t.lower() for t in tracked})]
    mine = daily_gains(prog.rename(columns={"character": "name"}), ["name"]) if len(prog) else pd.DataFrame()
    if len(prog):                                               # config order
        order = {n.lower(): i for i, n in enumerate(tracked or [])}
        mine = mine.loc[sorted(mine.index, key=lambda n: (order.get(n.lower(), 99), n))]
    if peers.empty:
        return {"forecast": forecast(pd.DataFrame(), mine), "profiles": None}
    # A character tracked here is not its own neighbour
    names = {n.lower() for n in mine.index}
    peers = peers[~peers.name.str.lower().isin(names)]
    gains = daily_gains(peers, ["region", "job", "name"])
    last = peers[peers.snapshot_date == peers.snapshot_date.max()].set_index(["region", "job", "name"])
    latest = pd.DataFrame({"level": last.level, "world": [world_name(w) or "?" for w in last.world_id]}, index=last.index)
    info = {n: {"job": j} for n, j in prog.groupby("character").job.last().items()} if len(prog) else {}
    return {"forecast": forecast(gains, mine), "profiles": profiles(gains, mine, latest, info)}
